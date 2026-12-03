"""Data-quality suite for a recorded session (spec section 3.2 rules, run offline on stored data).

``run_dq(session_dir)`` streams every stored file once and returns a report with one
entry per check: PASS, WARN or FAIL, the measured value and the threshold it was
compared with. The session verdict is FAIL if any check fails, DEGRADED if any warns,
otherwise PASS. A session counts toward the M1 gate ("5 recorded sessions") when its
verdict is not FAIL and the feed covered enough of market hours.
"""

from __future__ import annotations

import json
import math
import tomllib
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime
from pathlib import Path
from typing import Any

from .instruments import Instrument, load_universe
from .packets import IST
from .store import iso_ms, iter_jsonl

DEFAULT_RULES = Path(__file__).resolve().parents[2] / "config" / "dq_rules.toml"

MANDATORY = {
    "ticker": ("ltp", "exchange_ms"),
    "quote": ("ltp", "exchange_ms", "volume"),
    "full": ("ltp", "exchange_ms", "volume", "oi", "bid", "ask"),
    "oi": ("oi",),
    "prev_close": ("prev_close",),
}
PRICED = ("ticker", "quote", "full")


@dataclass
class Check:
    id: str
    name: str
    status: str
    value: Any
    threshold: Any
    detail: str = ""


@dataclass
class _Inst:
    last_key: tuple | None = None
    last_ltp: float | None = None
    last_rx: int | None = None
    rets: deque = field(default_factory=lambda: deque(maxlen=100))
    pending: tuple[float, float] | None = None   # (price before jump, jump return)


def load_rules(path: Path | None = None) -> dict:
    with open(path or DEFAULT_RULES, "rb") as f:
        return tomllib.load(f)


def _t(s: str) -> dtime:
    return dtime.fromisoformat(s)


def _status(value: float, fail_above: float | None = None, warn_above: float | None = None) -> str:
    if fail_above is not None and value > fail_above:
        return "FAIL"
    if warn_above is not None and value > warn_above:
        return "WARN"
    return "PASS"


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(q * (len(v) - 1) + 0.5))]


def run_dq(session_dir: Path, rules: dict | None = None) -> dict:
    R = rules or load_rules()
    sd = Path(session_dir)
    manifest = json.loads((sd / "manifest.json").read_text()) if (sd / "manifest.json").exists() else {}
    universe: dict[str, Instrument] = {}
    if (sd / "universe.json").exists():
        universe = {i.instrument_id: i for i in load_universe(sd / "universe.json")}

    sess = R["session"]
    t_open, t_close, t_pre = _t(sess["market_open"]), _t(sess["market_close"]), _t(sess["pre_open_start"])

    n = Counter()
    phases = Counter()
    incomplete = Counter()
    invalid = Counter()
    degraded = Counter()
    ages = {"IDX": [], "FUT": []}
    opt_ages: list[float] = []
    stale = Counter()
    seen_ids: set[str] = set()
    state: dict[str, _Inst] = defaultdict(_Inst)
    spot: dict[str, float] = {}
    feed_gaps: list[tuple[int, int]] = []
    idx_gap_ms = Counter()
    trading_date: date | None = date.fromisoformat(manifest["trading_date"]) if manifest.get("trading_date") else None
    first_rx = last_rx = prev_rx = None
    # A simulated session sets its tick interval; real sessions use the configured thresholds.
    sim_period = float(manifest.get("expected_period_s") or 0)
    silence_ms = max(R["continuity"]["feed_silence_s"], 2 * sim_period) * 1000
    idx_gap_limit_ms = 2 * max(R["continuity"]["expected_period_s_index"], sim_period) * 1000
    win = R["outliers"]["window"]
    sigma_k = R["outliers"]["sigma"]
    examples: dict[str, list] = defaultdict(list)

    def ex(kind: str, rec: dict, note: str = "") -> None:
        if len(examples[kind]) < 5:
            examples[kind].append({"seq": rec.get("seq"), "instrument_id": rec.get("instrument_id"),
                                   "at": iso_ms(rec.get("exchange_ms") or rec.get("receive_ms")), "note": note})

    def phase_of(ms: int) -> str:
        t = datetime.fromtimestamp(ms / 1000, IST).time()
        if t_open <= t <= t_close:
            return "OPEN"
        if t_pre <= t < t_open:
            return "PRE_OPEN"
        return "CLOSED"

    for rec in iter_jsonl(sd / "observations.jsonl"):
        n["total"] += 1
        pk = rec.get("packet")
        rx = rec["receive_ms"]
        if trading_date is None:
            trading_date = datetime.fromtimestamp(rx / 1000, IST).date()
        phase = phase_of(rec.get("exchange_ms") or rx)
        phases[phase] += 1

        # Continuity across the whole feed, judged on receive time during market hours.
        if prev_rx is not None and phase_of(rx) == "OPEN" and rx - prev_rx > silence_ms:
            feed_gaps.append((prev_rx, rx))
        prev_rx = rx
        first_rx = rx if first_rx is None else first_rx
        last_rx = rx

        iid = rec.get("instrument_id")
        inst = universe.get(iid) if iid else None
        if inst is None:
            n["unknown"] += 1
            ex("unknown_instrument", rec, f"{rec.get('segment')}:{rec.get('security_id')}")
            continue
        seen_ids.add(iid)

        missing = [f for f in MANDATORY.get(pk, ()) if rec.get(f) is None]
        if inst.kind == "IDX" and pk == "full":
            missing = [f for f in missing if f not in ("oi", "bid", "ask", "volume")]
        if missing:
            incomplete[pk] += 1
            ex("incomplete", rec, ",".join(missing))

        if pk not in PRICED or rec.get("ltp") is None:
            continue
        n["priced"] += 1
        st = state[iid]
        ltp = rec["ltp"]

        # Duplicates: identical consecutive payload for the same instrument and packet type.
        key = (pk, rec.get("exchange_ms"), ltp, rec.get("volume"), rec.get("oi"), rec.get("bid"), rec.get("ask"),
               rec.get("bid_qty"), rec.get("ask_qty"))
        if key == st.last_key:
            n["duplicate"] += 1
            continue
        st.last_key = key

        # Accuracy.
        if ltp <= 0:
            invalid["non_positive_price"] += 1
            ex("invalid", rec, "ltp<=0")
            continue
        tick = inst.tick_size if inst.kind != "IDX" else None
        if tick and abs(ltp / tick - round(ltp / tick)) > 1e-4:
            invalid["off_tick_grid"] += 1
            ex("invalid", rec, f"ltp {ltp} not on {tick} grid")
        bid, ask = rec.get("bid"), rec.get("ask")
        if bid and ask and bid > 0 and ask > 0 and bid > ask:
            invalid["crossed_quote"] += 1
            ex("crossed_quote", rec, f"bid {bid} > ask {ask}")

        # Freshness.
        if rec.get("exchange_ms") and phase == "OPEN":
            age = rec["process_ms"] - rec["exchange_ms"]
            if inst.kind in ages:
                ages[inst.kind].append(age)
                lim = R["freshness"]["index_max_age_ms" if inst.kind == "IDX" else "future_max_age_ms"]
                if age > lim:
                    stale[inst.kind] += 1
            elif len(opt_ages) < 200_000:
                opt_ages.append(age)

        # Consistency against the latest spot.
        s = spot.get(inst.underlying)
        if inst.kind == "IDX":
            spot[inst.underlying] = ltp
            if phase == "OPEN" and st.last_rx is not None:
                gap = rx - st.last_rx
                if gap > idx_gap_limit_ms:
                    idx_gap_ms[iid] += gap
        elif s:
            if inst.kind == "FUT":
                basis = (ltp - s) / s * 100
                if abs(basis) > R["consistency"]["max_basis_pct"]:
                    degraded["basis_out_of_range"] += 1
                    ex("degraded", rec, f"basis {basis:.2f}%")
            elif inst.strike is not None:
                intrinsic = max(0.0, s - inst.strike) if inst.kind == "CE" else max(0.0, inst.strike - s)
                if ltp < intrinsic - (inst.tick_size or 0.05) - 0.005 * s:
                    degraded["below_intrinsic"] += 1
                    ex("degraded", rec, f"ltp {ltp} < intrinsic {intrinsic:.2f}")
        st.last_rx = rx

        # Outliers: one-tick return above k x rolling tick volatility, quarantined unless the next tick confirms.
        if st.last_ltp and st.last_ltp > 0:
            r = math.log(ltp / st.last_ltp)
            if st.pending is not None:
                before, jump = st.pending
                back = math.log(ltp / before)
                if abs(back) < abs(jump) / 2:   # reverted towards the old level: the jump was bad
                    n["quarantined"] += 1
                    ex("outlier", rec, f"reverted after {jump:+.4f}")
                st.pending = None
            elif len(st.rets) >= 20:
                mu = sum(st.rets) / len(st.rets)
                sd_ = math.sqrt(sum((x - mu) ** 2 for x in st.rets) / (len(st.rets) - 1))
                if sd_ > 0 and abs(r) > sigma_k * sd_:
                    st.pending = (st.last_ltp, r)
            if st.rets.maxlen != win:
                st.rets = deque(st.rets, maxlen=win)
            st.rets.append(r)
        st.last_ltp = ltp

    checks: list[Check] = []
    total = max(n["total"], 1)
    priced = max(n["priced"], 1)

    # --- coverage and session validity
    cov = 0.0
    if trading_date and first_rx is not None:
        w0 = int(datetime.combine(trading_date, t_open, IST).timestamp() * 1000)
        w1 = int(datetime.combine(trading_date, t_close, IST).timestamp() * 1000)
        a, b = max(first_rx, w0), min(last_rx, w1)
        covered = max(0, b - a) - sum(max(0, min(g1, w1) - max(g0, w0)) for g0, g1 in feed_gaps)
        cov = covered / (w1 - w0)
    full_session = cov >= sess["min_market_coverage"]
    checks.append(Check("DQ-SES", "Market-hours coverage", "PASS" if full_session else "WARN", round(cov, 4),
                        sess["min_market_coverage"],
                        f"phases: {dict(phases)}; first {iso_ms(first_rx)}, last {iso_ms(last_rx)}"))

    expected = set(universe)
    missing_ids = sorted(expected - seen_ids)
    checks.append(Check("DQ-COV", "Instruments that produced data", "PASS" if not missing_ids else "WARN",
                        f"{len(seen_ids)}/{len(expected)}", "all",
                        ("never seen: " + ", ".join(missing_ids[:10]) + (" ..." if len(missing_ids) > 10 else ""))
                        if missing_ids else ""))

    rate = sum(incomplete.values()) / total
    checks.append(Check("DQ-CMP", "Completeness", _status(rate, R["completeness"]["max_incomplete_rate"]),
                        round(rate, 6), R["completeness"]["max_incomplete_rate"], json.dumps(dict(incomplete))))

    # --- freshness
    fr = R["freshness"]
    all_ages = ages["IDX"] + ages["FUT"]
    med = _pct(all_ages, 0.5)
    if med is not None and abs(med) > fr["clock_offset_alarm_ms"]:
        checks.append(Check("DQ-CLK", "Exchange vs local clock", "FAIL", med, f"|median| <= {fr['clock_offset_alarm_ms']}",
                            "median age is hours off: check QE_LTT_IST_WALLCLOCK and the host clock (NTP)"))
    else:
        checks.append(Check("DQ-CLK", "Exchange vs local clock", "PASS" if med is not None else "WARN", med,
                            f"|median| <= {fr['clock_offset_alarm_ms']}",
                            "" if med is not None else "no timestamped index/futures data in market hours"))
    for kind, key, lim in (("IDX", "max_stale_rate_index", "index_max_age_ms"),
                           ("FUT", "max_stale_rate_future", "future_max_age_ms")):
        cnt = len(ages[kind])
        r_ = stale[kind] / cnt if cnt else 0.0
        checks.append(Check(f"DQ-FRS-{kind}", f"Freshness {kind} (age > {fr[lim]} ms)", _status(r_, fr[key]),
                            round(r_, 6), fr[key],
                            f"p50 {_pct(ages[kind], .5)} ms, p95 {_pct(ages[kind], .95)} ms, p99 {_pct(ages[kind], .99)} ms, n={cnt}"))
    checks.append(Check("DQ-FRS-OPT", "Option last-trade age (information only)", "PASS", _pct(opt_ages, .5), "n/a",
                        f"p50 {_pct(opt_ages, .5)} ms, p95 {_pct(opt_ages, .95)} ms. LTT is the last trade, not the last quote."))

    # --- accuracy
    inv = invalid["non_positive_price"] + invalid["off_tick_grid"]
    r_ = inv / priced
    checks.append(Check("DQ-ACC", "Accuracy (price > 0, on tick grid)", _status(r_, R["accuracy"]["max_invalid_rate"]),
                        round(r_, 6), R["accuracy"]["max_invalid_rate"], json.dumps(dict(invalid))))
    checks.append(Check("DQ-XQ", "Crossed quotes (bid > ask)",
                        _status(invalid["crossed_quote"], R["accuracy"]["max_crossed_quotes"]),
                        invalid["crossed_quote"], R["accuracy"]["max_crossed_quotes"]))

    r_ = sum(degraded.values()) / priced
    checks.append(Check("DQ-CON", "Consistency (basis, intrinsic value)",
                        _status(r_, None, R["consistency"]["max_degraded_rate"]), round(r_, 6),
                        R["consistency"]["max_degraded_rate"], json.dumps(dict(degraded))))

    # --- continuity
    gap_s = [round((b - a) / 1000, 1) for a, b in feed_gaps]
    checks.append(Check("DQ-GAP", f"Feed gaps over {R['continuity']['feed_silence_s']} s in market hours",
                        _status(len(feed_gaps), R["continuity"]["max_feed_gaps"]), len(feed_gaps),
                        R["continuity"]["max_feed_gaps"],
                        "; ".join(f"{iso_ms(a)} for {s}s" for (a, _), s in list(zip(feed_gaps, gap_s))[:10])))
    worst = max(idx_gap_ms.values(), default=0) / 1000
    checks.append(Check("DQ-GAP-IDX", "Index update gaps (total seconds, worst index)",
                        _status(worst, None, R["continuity"]["max_index_gap_s_total"]), round(worst, 1),
                        R["continuity"]["max_index_gap_s_total"],
                        json.dumps({k: round(v / 1000, 1) for k, v in idx_gap_ms.items()})))

    r_ = n["duplicate"] / priced
    checks.append(Check("DQ-DUP", "Duplicates (dropped and counted)",
                        _status(r_, None, R["duplicates"]["max_duplicate_rate"]), round(r_, 6),
                        R["duplicates"]["max_duplicate_rate"], f"{n['duplicate']} records"))

    r_ = n["unknown"] / total
    checks.append(Check("DQ-INS", "Instrument validity (matches subscribed master)",
                        _status(r_, R["instrument"]["max_unknown_rate"]), round(r_, 6),
                        R["instrument"]["max_unknown_rate"], f"{n['unknown']} records"))

    r_ = n["quarantined"] / priced
    checks.append(Check("DQ-OUT", f"Outliers (> {sigma_k} sigma, not confirmed)",
                        _status(r_, None, R["outliers"]["max_quarantine_rate"]), round(r_, 6),
                        R["outliers"]["max_quarantine_rate"], f"{n['quarantined']} quarantined"))

    # --- source reliability from the event log
    ev = Counter()
    for e in iter_jsonl(sd / "events.jsonl"):
        ev[(e.get("feed", "-"), e["event"])] += 1
    reconnects = max(0, ev[("feed", "connected")] - 1)
    src = R["source"]
    s_status = "FAIL" if reconnects > src["max_reconnects_fail"] else (
        "WARN" if reconnects > src["max_reconnects_warn"] or ev[("-", "rate_limited")] > src["max_rate_limited_warn"] else "PASS")
    fatal = manifest.get("fatal_reason")
    if fatal:
        s_status = "FAIL"
    checks.append(Check("DQ-SRC", "Source reliability", s_status,
                        {"reconnects": reconnects, "depth_reconnects": max(0, ev[("depth20", "connected")] - 1),
                         "rate_limited": ev[("-", "rate_limited")],
                         "server_disconnects": ev[("feed", "server_disconnect")] + ev[("depth20", "server_disconnect")]},
                        f"reconnects <= {src['max_reconnects_warn']} (warn) / {src['max_reconnects_fail']} (fail)",
                        f"fatal: {fatal}" if fatal else ""))
    state_label = "VALID" if s_status == "PASS" else ("DEGRADED" if s_status == "WARN" else "RECOVERING")

    checks.extend(_chain_checks(sd, R, sim_period))
    checks.extend(_depth_checks(sd, R))

    statuses = [c.status for c in checks]
    verdict = "FAIL" if "FAIL" in statuses else ("DEGRADED" if "WARN" in statuses else "PASS")
    return {
        "session": sd.name,
        "trading_date": trading_date.isoformat() if trading_date else None,
        "rule_version": R["rule_version"],
        "generated": datetime.now(IST).isoformat(timespec="seconds"),
        "verdict": verdict,
        "source_state": state_label,
        "counts_toward_m1": verdict != "FAIL" and full_session,
        "market_coverage": round(cov, 4),
        "records": dict(n),
        "checks": [c.__dict__ for c in checks],
        "examples": examples,
    }


def _chain_checks(sd: Path, R: dict, sim_period: float = 0.0) -> list[Check]:
    by_pair: dict[tuple, list[int]] = defaultdict(list)
    bad = rows = crossed = 0
    for snap in iter_jsonl(sd / "chain_snapshots.jsonl"):
        by_pair[(snap["underlying"], snap["expiry"])].append(snap["captured_ms"])
        resp = snap.get("response") or {}
        data = resp.get("data") or {}
        if resp.get("status") not in (None, "success") or not data.get("oc"):
            bad += 1
            continue
        for strike, legs in data["oc"].items():
            for side in ("ce", "pe"):
                leg = (legs or {}).get(side)
                if not leg:
                    continue
                rows += 1
                b, a = leg.get("top_bid_price") or 0, leg.get("top_ask_price") or 0
                if b > 0 and a > 0 and b > a:
                    crossed += 1
    if not by_pair:
        return [Check("DQ-CHN", "Option chain snapshots", "WARN", 0, ">0", "no snapshots recorded")]
    target = max(R["chain"]["target_snapshot_age_s"], 2 * sim_period) * 1000
    late = total = 0
    worst = 0
    for ts in by_pair.values():
        ts.sort()
        for a, b in zip(ts, ts[1:]):
            total += 1
            worst = max(worst, b - a)
            late += (b - a) > target
    share = late / total if total else 0.0
    n_snap = sum(len(v) for v in by_pair.values())
    return [
        Check("DQ-CHN", f"Option chain cadence (gap > {target / 1000:.0f} s)",
              _status(share, None, R["chain"]["max_late_share"]), round(share, 4), R["chain"]["max_late_share"],
              f"{n_snap} snapshots over {len(by_pair)} underlying/expiry pairs; worst gap {worst / 1000:.1f} s; "
              f"{bad} empty or failed"),
        Check("DQ-CHN-XQ", "Option chain crossed top-of-book", _status(crossed, R["accuracy"]["max_crossed_quotes"]),
              crossed, R["accuracy"]["max_crossed_quotes"], f"{rows} contract rows checked"),
    ]


def _depth_checks(sd: Path, R: dict) -> list[Check]:
    n = unsorted = crossed = 0
    # Bid and ask ladders arrive as separate packets, so only compare sides received together.
    best: dict[str, dict[str, tuple[float, int]]] = defaultdict(dict)
    for d in iter_jsonl(sd / "depth20.jsonl"):
        n += 1
        prices = [p for p, q, _ in d["levels"] if p > 0 and q > 0]
        if d["side"] == "BID":
            ok = all(a >= b for a, b in zip(prices, prices[1:]))
        else:
            ok = all(a <= b for a, b in zip(prices, prices[1:]))
        unsorted += not ok
        key = d.get("instrument_id") or d["security_id"]
        if prices:
            best[key][d["side"]] = (prices[0], d["receive_ms"])
            bb, ba = best[key].get("BID"), best[key].get("ASK")
            if bb and ba and abs(bb[1] - ba[1]) <= 50 and bb[0] > ba[0]:
                crossed += 1
    if n == 0:
        return [Check("DQ-DEP", "20-level depth", "WARN", 0, ">0", "no depth recorded")]
    return [
        Check("DQ-DEP", "20-level depth ladder ordering", _status(unsorted / n, R["depth"]["max_unsorted_rate"]),
              round(unsorted / n, 6), R["depth"]["max_unsorted_rate"], f"{n} sides over {len(best)} instruments"),
        Check("DQ-DEP-XB", "20-level depth crossed book", _status(crossed / n, R["depth"]["max_crossed_book_rate"]),
              round(crossed / n, 6), R["depth"]["max_crossed_book_rate"], f"{crossed} updates"),
    ]


def render_markdown(rep: dict) -> str:
    icon = {"PASS": "PASS", "WARN": "WARN", "FAIL": "FAIL"}
    lines = [
        f"# DQ report: {rep['session']}",
        "",
        f"- Trading date: {rep['trading_date']}",
        f"- Verdict: **{rep['verdict']}** (source state {rep['source_state']})",
        f"- Market-hours coverage: {rep['market_coverage']:.1%}",
        f"- Counts toward M1 recorded sessions: {'yes' if rep['counts_toward_m1'] else 'no'}",
        f"- Rules: {rep['rule_version']}, generated {rep['generated']}",
        f"- Records: {rep['records']}",
        "",
        "| Check | Result | Value | Threshold | Detail |",
        "| --- | --- | --- | --- | --- |",
    ]
    for c in rep["checks"]:
        detail = str(c["detail"]).replace("|", "/")
        lines.append(f"| {c['id']} {c['name']} | {icon[c['status']]} | {c['value']} | {c['threshold']} | {detail} |")
    if rep["examples"]:
        lines += ["", "## Examples", ""]
        for k, v in rep["examples"].items():
            lines.append(f"- **{k}**: " + "; ".join(f"{e['instrument_id']} at {e['at']} ({e['note']})" for e in v))
    return "\n".join(lines) + "\n"


def write_report(session_dir: Path, rules: dict | None = None) -> dict:
    rep = run_dq(session_dir, rules)
    (Path(session_dir) / "dq_report.json").write_text(json.dumps(rep, indent=1, default=str))
    (Path(session_dir) / "dq_report.md").write_text(render_markdown(rep))
    return rep
