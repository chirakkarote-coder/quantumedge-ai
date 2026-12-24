"""Read models for the QEA-UI-001 workstation pages.

Every number here is derived from data the platform already holds. Anything
that would need a source we do not have is returned as None with an explicit
state of UNAVAILABLE, never as zero. Display only: nothing here feeds a
trading decision.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

from ..common.enums import Regime
from ..p07_strategy.catalogue import CATALOGUE, PROHIBITED

ENTRY_OK = {"ENTRY_VALID", "APPROVED", "REDUCED", "AUTHORISED_FOR_PAPER"}


def _sum_or_none(vals: list[Any]) -> float | None:
    xs = [v for v in vals if v is not None]
    return float(sum(xs)) if xs else None


def _years_to_expiry(expiry: str, at_ms: int) -> float | None:
    from datetime import datetime, timedelta, timezone
    try:
        ist = timezone(timedelta(hours=5, minutes=30))
        exp = datetime.fromisoformat(expiry[:10]).replace(hour=15, minute=30, tzinfo=ist)
        t = (exp.timestamp() * 1000 - at_ms) / (365 * 86400 * 1000)
        return max(t, 1 / (365 * 24 * 12))
    except ValueError:
        return None


def _ist(ms: int) -> str:
    from datetime import datetime, timedelta, timezone
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y %H:%M:%S IST")


def options_analytics(chain: Any, now_ms: int) -> dict[str, Any]:
    """Per-strike analytics for one option chain snapshot (spec 4.1 to 4.8)."""
    rows = sorted(chain.rows, key=lambda r: (r.strike, r.kind))
    strikes = sorted({r.strike for r in rows})
    by = {(r.strike, r.kind): r for r in rows}
    spot = chain.spot
    out_rows = []
    for k in strikes:
        rec: dict[str, Any] = {"strike": k}
        for kind in ("CE", "PE"):
            r = by.get((k, kind))
            p = kind.lower()
            if r is None:
                continue
            mid = (r.bid + r.ask) / 2 if r.bid and r.ask else None
            rec.update({f"{p}_oi": r.oi, f"{p}_volume": r.volume, f"{p}_iv": r.iv, f"{p}_ltp": r.ltp,
                        f"{p}_bid": r.bid, f"{p}_ask": r.ask, f"{p}_bid_qty": r.bid_qty, f"{p}_ask_qty": r.ask_qty,
                        f"{p}_delta": r.delta, f"{p}_gamma": r.gamma, f"{p}_theta": r.theta, f"{p}_vega": r.vega,
                        f"{p}_spread_pct": round((r.ask - r.bid) / mid * 100, 3) if mid else None})
        out_rows.append(rec)

    ce = [r for r in rows if r.kind == "CE"]
    pe = [r for r in rows if r.kind == "PE"]
    oi_ce, oi_pe = _sum_or_none([r.oi for r in ce]), _sum_or_none([r.oi for r in pe])
    vol_ce, vol_pe = _sum_or_none([r.volume for r in ce]), _sum_or_none([r.volume for r in pe])

    # Max pain: the settlement price that minimises the total intrinsic value
    # paid to option holders, using open interest as the weight.
    pain = []
    if oi_ce is not None or oi_pe is not None:
        for s in strikes:
            v = sum((r.oi or 0) * max(0.0, s - r.strike) for r in ce) + sum((r.oi or 0) * max(0.0, r.strike - s) for r in pe)
            pain.append({"strike": s, "value": v})
    max_pain = min(pain, key=lambda x: x["value"])["strike"] if pain else None

    atm = min(strikes, key=lambda k: abs(k - spot)) if spot and strikes else None
    step = min((b - a for a, b in zip(strikes, strikes[1:])), default=None)
    def iv(k: float | None, kind: str) -> float | None:
        r = by.get((k, kind)) if k is not None else None
        return r.iv if r else None
    atm_ivs = [v for v in (iv(atm, "CE"), iv(atm, "PE")) if v is not None]
    atm_iv = sum(atm_ivs) / len(atm_ivs) if atm_ivs else None
    skew = None
    if atm is not None and step:
        p_iv, c_iv = iv(atm - 2 * step, "PE"), iv(atm + 2 * step, "CE")
        skew = round(p_iv - c_iv, 3) if p_iv is not None and c_iv is not None else None
    atm_ce, atm_pe = by.get((atm, "CE")), by.get((atm, "PE"))
    straddle = (atm_ce.ltp + atm_pe.ltp) if atm_ce and atm_pe and atm_ce.ltp and atm_pe.ltp else None
    spreads = [x for x in (r.get("ce_spread_pct") for r in out_rows) if x is not None] + \
              [x for x in (r.get("pe_spread_pct") for r in out_rows) if x is not None]

    # OI-derived exposure estimates (display only, ESTIMATED; Master UI Spec v2.1 section 10E). Open interest does
    # not say who is long or short, so the headline is GROSS (sign-free); the NET figure is shown only as a
    # sensitivity under a stated assumption (dealers short calls, long puts) and its mirror.
    exposures: dict[str, Any] = {}
    T = _years_to_expiry(chain.expiry, chain.captured_ms)
    gsrc = ("MODELLED Black-76 (history day: DhanHQ gives no historical Greeks)"
            if getattr(chain, "greeks_source", "DHANHQ") == "MODELLED" else "DhanHQ option chain")
    if spot:
        def _vanna(r: Any) -> float | None:
            if not r.iv or not T or r.strike <= 0:
                return None
            import math
            sig = r.iv / 100 if r.iv > 1 else r.iv
            d1 = (math.log(spot / r.strike) + 0.5 * sig * sig * T) / (sig * math.sqrt(T))
            d2 = d1 - sig * math.sqrt(T)
            return -math.exp(-0.5 * d1 * d1) / math.sqrt(2 * math.pi) * d2 / sig / 100     # per 1 IV point

        def _agg(f: Callable[[Any], float | None], scale: float) -> dict[str, Any] | None:
            c = [(f(r), r.oi) for r in ce if r.oi]
            p = [(f(r), r.oi) for r in pe if r.oi]
            c = [(v, o) for v, o in c if v is not None]
            p = [(v, o) for v, o in p if v is not None]
            if not c and not p:
                return None
            cs, ps = sum(v * o for v, o in c) * scale, sum(v * o for v, o in p) * scale
            n_ok, n_all = len(c) + len(p), sum(1 for r in rows if r.oi)
            return {"call": round(cs, 1), "put": round(ps, 1), "coverage": f"{n_ok} of {n_all} contracts with OI"}
        g = _agg(lambda r: r.gamma, spot * spot * 0.01)
        d = _agg(lambda r: r.delta, spot)
        v = _agg(_vanna, spot)
        if g:
            exposures["gex"] = {**g, "gross": round(abs(g["call"]) + abs(g["put"]), 1), "net": round(g["put"] - g["call"], 1),
                                "formula": "Σ gamma × OI × spot² × 1%  (delta-notional change for a 1% index move)",
                                "greek_source": gsrc + " gamma"}
        if d:
            exposures["dex"] = {**d, "gross": round(abs(d["call"]) + abs(d["put"]), 1), "net": round(-(d["call"] + d["put"]), 1),
                                "formula": "Σ delta × OI × spot  (delta notional of open interest)",
                                "greek_source": gsrc + " delta"}
        if v:
            exposures["vex"] = {**v, "gross": round(abs(v["call"]) + abs(v["put"]), 1), "net": round(v["put"] - v["call"], 1),
                                "formula": "Σ vanna × OI × spot, vanna = −φ(d1)·d2/σ per 1 IV point (Black-Scholes, r = 0)",
                                "greek_source": "vanna computed by this app from DhanHQ IV, strike, spot and expiry"}
        if exposures:
            exposures.update(
                multiplier="none applied: OI as DhanHQ reports it",
                assumption="Gross is sign-free. Net assumes dealers are short every call and long every put "
                           "(the mirror assumption flips the sign). Open interest does not show who holds which side, "
                           "so this is not dealer positioning.",
                source=f"DhanHQ option chain, expiry {chain.expiry}, captured {_ist(chain.captured_ms)}",
                note="ESTIMATED. Contextual only: never used by the regime, strategy, risk or supervisory engines.")

    def avail(field: str) -> bool:
        return any(getattr(r, field) is not None for r in rows)

    return {
        "underlying": chain.underlying, "expiry": chain.expiry, "spot": spot, "age_ms": now_ms - chain.captured_ms,
        "provenance": chain.provenance.value, "greeks_source": getattr(chain, "greeks_source", "DHANHQ"),
        "atm": atm, "strike_step": step, "rows": out_rows,
        "totals": {"oi_ce": oi_ce, "oi_pe": oi_pe, "volume_ce": vol_ce, "volume_pe": vol_pe},
        "pcr_oi": round(oi_pe / oi_ce, 3) if oi_ce and oi_pe is not None else None,
        "pcr_volume": round(vol_pe / vol_ce, 3) if vol_ce and vol_pe is not None else None,
        "max_pain": max_pain, "pain_curve": pain,
        "atm_iv": round(atm_iv, 3) if atm_iv is not None else None, "skew_2step": skew,
        "atm_straddle": round(straddle, 2) if straddle else None,
        "expected_move_straddle": round(straddle * 0.85, 1) if straddle else None,
        "median_spread_pct": round(sorted(spreads)[len(spreads) // 2], 3) if spreads else None,
        "exposures": exposures, "captured_ms": chain.captured_ms,
        "fields_available": {f: avail(f) for f in ("oi", "volume", "iv", "delta", "gamma", "theta", "vega", "bid_qty")},
        "unavailable": ["OI change vs previous day (needs previous-day OI snapshot)",
                        "IV history and term structure (needs stored IV by expiry)"],
    }


def activity(p: Any, u: str | None = None) -> dict[str, Any]:
    """Daily activity counters (spec 1.9), counted from the session's records; `u` limits them to one index."""
    sel = [s for s in p.selections if u is None or s.get("underlying") == u]
    corr = {s.get("correlation_id") for s in sel}
    decs = [d for d in p.decisions if u is None or d.get("underlying") == u or d.get("correlation_id") in corr]
    trades = [t for t in p.trades.values() if u is None or (t.record or {}).get("underlying") == u
              or getattr(t.candidate, "underlying", None) == u]
    nts = [s for s in p.no_trades if u is None or s.get("underlying") == u]
    reasons: dict[str, int] = {}
    for s in nts:
        for r in s.get("no_trade_reasons") or []:
            reasons[r] = reasons.get(r, 0) + 1
    return {
        "underlying": u,
        "signals_generated": len(sel),
        "strategies_evaluated": sum(s.get("n_candidates", 0) for s in sel),
        "opportunities_selected": sum(1 for s in sel if s.get("decision") == "SELECTED"),
        "trades_entered": sum(1 for t in trades if t.position is not None),
        "trades_exited": sum(1 for t in trades if t.status == "CLOSED"),
        "trades_rejected": sum(1 for d in decs if d.get("outcome") not in ENTRY_OK),
        "no_trade_decisions": len(nts),
        "no_trade_reasons": dict(sorted(reasons.items(), key=lambda kv: -kv[1])[:10]),
        "by_type": {t: sum(1 for d in decs if d.get("type") == t) for t in ("SUPERVISOR", "ENTRY", "RISK")},
    }


def catalogue() -> dict[str, Any]:
    def rname(c: int) -> str:
        try:
            return f"REG{c:02d} {Regime(c).label}"
        except ValueError:
            return f"REG{c:02d}"
    items = [{"strategy_id": s.sid, "name": s.name, "structure": s.structure,
              "direction": {1: "Bullish", -1: "Bearish", 0: "Neutral"}[s.direction], "status": s.status,
              "hold_min": s.hold_min, "needs_pullback": s.needs_pullback,
              "eligible_regimes": [rname(c) for c in s.eligible_regimes] if s.sid != "S00" else ["All regimes"]}
             for s in CATALOGUE.values()]
    return {"strategies": items, "prohibited": list(PROHIBITED),
            "note": "ENABLED strategies trade on paper; CONFIRMATION ones need a confirming bar; PHASE2 ones are defined but not yet traded."}


def execution_analytics(p: Any) -> dict[str, Any]:
    """Fill quality against the quote at fill time (spec 6.5)."""
    fills = p.ledger.fills
    rows = []
    for f in fills:
        q = f.get("quote") or {}
        bid, ask = q.get("bid"), q.get("ask")
        mid = (bid + ask) / 2 if bid and ask else None
        sign = 1 if f["side"] == "BUY" else -1
        slip = round(sign * (f["price"] - mid), 3) if mid else None
        rows.append({"fill_id": f["fill_id"], "t": f["fill_ms"], "purpose": f["purpose"], "side": f["side"],
                     "qty": f["qty"], "price": f["price"], "mid": round(mid, 3) if mid else None,
                     "slippage_pts": slip, "slippage_inr": round(slip * f["qty"], 2) if slip is not None else None,
                     "fast_market": f.get("fast_market_slippage")})
    orders = [o for t in p.trades.values() for o in (t.entry_order, t.exit_order) if o is not None]
    lat = []
    for o in orders:
        fs = [f for f in fills if f["order_id"] == o.order_id]
        if fs:
            lat.append(min(f["fill_ms"] for f in fs) - o.created_ms)
    slips = [r["slippage_pts"] for r in rows if r["slippage_pts"] is not None]
    return {"fills": rows[::-1][:100], "orders": len(orders),
            "filled_orders": sum(1 for o in orders if o.status == "FILLED"),
            "fill_rate": round(sum(1 for o in orders if o.status == "FILLED") / len(orders), 3) if orders else None,
            "avg_latency_ms": round(sum(lat) / len(lat)) if lat else None,
            "avg_slippage_pts": round(sum(slips) / len(slips), 3) if slips else None,
            "total_slippage_inr": round(sum(r["slippage_inr"] for r in rows if r["slippage_inr"] is not None), 2) if slips else None,
            "fill_model_version": p.fills.version,
            "note": "Slippage = fill price minus the quote mid at fill time (positive means worse than mid)."}


def system(p: Any | None, run_info: dict, bus: Any, store: Any) -> dict[str, Any]:
    """Component health for System Health (spec 15.1)."""
    def c(name: str, state: str, detail: str) -> dict[str, str]:
        return {"component": name, "state": state, "detail": detail}
    comps = [c("Application", "OK", f"run state {run_info.get('state')}"),
             c("API", "OK", "serving"),
             # 9 Dec 2026: the app stores everything it keeps as files; PostgreSQL is an optional extra copy of the raw
             # event stream. Not having it is the normal set-up on this PC, so it is NOT USED, not UNAVAILABLE.
             c("Database (optional)", "OK" if store.conn is not None else "NOT USED",
               "PostgreSQL connected: raw events are also copied to the database" if store.conn is not None else
               "Not needed: trades, orders, fills, journal and recorded data are saved as files"),
             c("Event infrastructure", "OK", "Redis Streams" if bus.redis is not None else "in-memory bus (normal on one PC; Redis not needed)")]
    if p is None:
        comps.append(c("Market data", "UNAVAILABLE", "no session running"))
        return {"components": comps}
    h = p.cvmd.health(p.now_ms) if p.now_ms else {}
    md = [h.get(u, {}).get("result") for u in p.underlyings]
    comps += [
        c("Market data", "OK" if md and all(x == "PASS" for x in md) else "DEGRADED" if any(md) else "UNAVAILABLE",
          ", ".join(f"{u} {h.get(u, {}).get('result', '—')}" for u in p.underlyings)),
        c("AI engine (regime, ORACLE)", "OK" if p.latest_regime else "WAITING",
          f"{len(p.latest_regime)} underlyings classified; ORACLE UNCALIBRATED"),
        c("Strategy engine", "OK" if all(v == "ACTIVE" for v in p.engine_status.values()) else "DEGRADED",
          ", ".join(f"{k} {v}" for k, v in p.engine_status.items())),
        c("Risk engine", "HALTED" if p.risk.daily_halted() else "OK", p.risk.book.to_dict().get("halted_reason") or "limits in force"),
        c("Supervisor", "OK" if p.lock.engaged else "BLOCKED", "live lock engaged" if p.lock.engaged else "live lock check failed"),
        c("Paper execution", "OK", f"{len(p.ledger.fills)} paper fills, model {p.fills.version}"),
    ]
    return {"components": comps, "platform": p.state.to_dict(), "engine_status": p.engine_status}


def release(app_root: Path, version: str, cfg: Any) -> dict[str, Any]:
    info: dict[str, Any] = {}
    bi = app_root / "BUILD_INFO.json"
    if bi.exists():
        try:
            info = json.loads(bi.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
    if not info.get("commit"):
        try:
            info["commit"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=app_root, capture_output=True,
                                            text=True, timeout=3).stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            info["commit"] = None
    return {"application_version": version, "commit": info.get("commit"), "built": info.get("built"),
            "branch": info.get("branch"), "config_version": cfg["config_version"], "config_hash": cfg.hash,
            "frontend_built": (app_root / "frontend" / "dist" / "index.html").exists(),
            "release_approval": "Draft pull request; not merged", "deployment": "Local (run.bat)"}


def portfolio(p: Any) -> dict[str, Any]:
    """Portfolio summary (spec 1.5) from the risk book and open paper positions."""
    book = p.risk.book.to_dict()
    open_t = [t for t in p.trades.values() if t.status in ("ORDERED", "OPEN", "EXITING") and t.position is not None]
    reserved = sum((t.position.entry_value or 0) * (t.position.legs[0]["qty"] if t.position.legs else 0) for t in open_t)
    exposure = sum((t.position.last_value or t.position.entry_value or 0) * (t.position.legs[0]["qty"] if t.position.legs else 0)
                   for t in open_t)
    unreal = p.pnl_series[-1]["unrealised"] if p.pnl_series else None
    lim = p.risk.limits
    loss = max(0.0, -(book["realised_today"] + book.get("carried_today", 0.0)))
    return {"capital": book["capital"], "capital_reserved": round(reserved, 2),
            "cash_available": round(book["capital"] - reserved, 2), "open_exposure": round(exposure, 2),
            "open_risk": book.get("open_risk"), "realised_today": book["realised_today"], "unrealised": unreal,
            "daily_loss_used": round(loss / lim["daily"], 4) if lim.get("daily") else None,
            "premium_at_risk_used": round(reserved / lim["premium_at_risk"], 4) if lim.get("premium_at_risk") else None,
            "margin_estimate": None,
            "margin_note": "Not applicable: the paper universe is long options and debit spreads, which need premium only.",
            "limits": {k: round(v, 2) for k, v in lim.items()}}


def transition_matrix(history: list[dict]) -> dict[str, Any]:
    """Counts of regime code changes between consecutive evaluations."""
    codes = [h.get("code") for h in history if h.get("code")]
    m: dict[str, dict[str, int]] = {}
    for a, b in zip(codes, codes[1:]):
        m.setdefault(f"REG{a:02d}", {}).setdefault(f"REG{b:02d}", 0)
        m[f"REG{a:02d}"][f"REG{b:02d}"] += 1
    labels = sorted({f"REG{c:02d}" for c in codes})
    return {"labels": labels, "counts": m, "evaluations": len(codes)}


MIN_TRANSITIONS = 10    # below this many evaluations from the current regime, say it is too early to judge


def _rlabel(code: Any) -> str:
    from ..common.enums import Regime
    try:
        return f"REG{int(code):02d} {Regime(int(code)).label}"
    except (TypeError, ValueError):
        return "Unclassified"


def transition_commentary(history: list[dict], state: dict | None, step_min: int = 5) -> dict[str, Any]:
    """Plain-words reading of the transition matrix for the current regime (interpretation, not a signal)."""
    codes = [h.get("code") for h in history if h.get("code")]
    if not codes:
        return {"lines": ["No regime evaluations yet in this session, so there is nothing to interpret."], "judged": False}
    cur = codes[-1]
    run = 0
    for c in reversed(codes):
        if c != cur:
            break
        run += 1
    row: dict[int, int] = {}
    for a, b in zip(codes, codes[1:]):
        if a == cur:
            row[b] = row.get(b, 0) + 1
    n = sum(row.values())
    stay = row.get(cur, 0)
    lines = [f"Current regime: {_rlabel(cur)}, unchanged for the last {run} evaluation{'s' if run != 1 else ''} "
             f"(about {run * step_min} minutes)."]
    if n == 0:
        lines.append("This regime has not been followed by another evaluation yet, so there is no transition data for it.")
    else:
        lines.append(f"Persistence: of {n} evaluation{'s' if n != 1 else ''} that started in this regime, {stay} stayed in it "
                     f"({stay / n:.0%}). " + ("It has been sticky so far." if stay / n >= 0.7 else
                                             "It has changed often so far." if stay / n < 0.4 else "It has been moderately stable."))
        moves = sorted(((c, k) for c, k in row.items() if c != cur), key=lambda x: -x[1])[:3]
        if moves:
            lines.append("When it changed, it went to " + "; ".join(f"{_rlabel(c)} {k} time{'s' if k != 1 else ''} ({k / n:.0%})"
                                                                   for c, k in moves) + ".")
        else:
            lines.append("It has not changed into any other regime yet.")
    judged = n >= MIN_TRANSITIONS
    if not judged:
        lines.append(f"Too few transitions to judge: {n} from this regime (at least {MIN_TRANSITIONS} needed). "
                     "Read the numbers above as a description of today, not as odds.")
    inv = (state or {}).get("invalidation") or {}
    if inv.get("level") is not None:
        lines.append(f"What would invalidate it: a {inv.get('rule')} at {inv['level']:,.2f}.")
    else:
        lines.append("What would invalidate it: no support or resistance level is set for this regime right now; "
                     "a different classification at the next 5-minute evaluation would end it.")
    return {"lines": lines, "judged": judged, "current": cur, "run": run, "from_current": n, "stayed": stay,
            "decision_use": False, "note": "Interpretation of observed counts in this session only; not a forecast or a signal."}


def intermarket(p: Any, tf: int = 5) -> dict[str, Any]:
    """NIFTY vs BANK NIFTY: % change from the first bar and correlation of bar returns."""
    series = {}
    for u in p.underlyings:
        s = p.candles.get(f"NSE_IDX_{u}", tf)
        series[u] = {b.start_ms: b.close for b in (s.closed if s else [])}
    if len(series) < 2:
        return {"available": False}
    a, b = list(series)[:2]
    ts = sorted(set(series[a]) & set(series[b]))
    out: dict[str, Any] = {"pair": [a, b], "n_bars": len(ts), "rel": [], "correlation": None}
    if len(ts) < 3:
        return out
    a0, b0 = series[a][ts[0]], series[b][ts[0]]
    out["rel"] = [{"t": t, a: round((series[a][t] / a0 - 1) * 100, 3), b: round((series[b][t] / b0 - 1) * 100, 3)} for t in ts]
    ra = [series[a][y] / series[a][x] - 1 for x, y in zip(ts, ts[1:])]
    rb = [series[b][y] / series[b][x] - 1 for x, y in zip(ts, ts[1:])]
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va, vb = sum((x - ma) ** 2 for x in ra), sum((y - mb) ** 2 for y in rb)
    out["correlation"] = round(cov / (va * vb) ** 0.5, 3) if va and vb else None
    out["relative_strength"] = round(out["rel"][-1][b] - out["rel"][-1][a], 3)
    return out


# ---- Other Indian indices (DhanHQ, display only) -------------------------------
EXTRA_INDEX_NAMES = {   # name -> label; same names as tools/extra_indices.py
    "INDIAVIX": "India VIX", "FINNIFTY": "NIFTY Financial Services", "MIDCPNIFTY": "NIFTY Midcap Select",
    "SENSEX": "BSE SENSEX", "NIFTYIT": "NIFTY IT", "NIFTYAUTO": "NIFTY Auto", "NIFTYFMCG": "NIFTY FMCG",
    "NIFTYPHARMA": "NIFTY Pharma", "NIFTYMETAL": "NIFTY Metal", "NIFTYREALTY": "NIFTY Realty",
    "NIFTYENERGY": "NIFTY Energy", "NIFTYPSUBANK": "NIFTY PSU Bank", "NIFTYPVTBANK": "NIFTY Private Bank",
    "NIFTYMEDIA": "NIFTY Media",
}
_SECTORS = {"NIFTYIT", "NIFTYAUTO", "NIFTYFMCG", "NIFTYPHARMA", "NIFTYMETAL", "NIFTYREALTY", "NIFTYENERGY",
            "NIFTYPSUBANK", "NIFTYPVTBANK", "NIFTYMEDIA"}


def extra_indices(p) -> dict[str, Any]:
    """Latest DhanHQ quote for each extra index in this session. Display only: these
    indices never start a decision cycle. Missing ones are reported as UNAVAILABLE."""
    now = p.now_ms
    by_name = {i.underlying: i for i in p.universe.values() if i.kind == "IDX" and i.underlying not in p.underlyings}
    rows = []
    for name, label in EXTRA_INDEX_NAMES.items():
        inst = by_name.get(name)
        o = p.cvmd.latest.get(inst.instrument_id) if inst else None
        first = None
        if inst is not None:
            s = p.candles.series.get((inst.instrument_id, 1))
            if s is not None:
                bar = s.closed[0] if s.closed else s.current
                first = bar.open if bar is not None else None
        row = {"name": name, "label": label, "group": "Sector" if name in _SECTORS else "Index",
               "source": "DhanHQ market feed", "decision_use": False}
        if o is None:
            row.update(status="UNAVAILABLE", reason=("Not subscribed in this session" if inst is None
                                                     else "Subscribed, no valid tick yet"))
        else:
            row.update(status="OK", instrument_id=inst.instrument_id, ltp=o.ltp, exchange_ms=o.exchange_ms,
                       receive_ms=o.receive_ms, age_ms=now - o.quote_ms, provenance=o.provenance.value,
                       quality=o.quality.value, session_first=first,
                       change_pct=(round((o.ltp / first - 1) * 100, 2) if first and o.ltp else None))
        rows.append(row)
    return {"now_ms": now, "rows": rows,
            "note": "DhanHQ real-time index quotes, display only. Change is measured from the first tick of this session."}
