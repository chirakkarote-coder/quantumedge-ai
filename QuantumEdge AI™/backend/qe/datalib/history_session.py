"""Turn DhanHQ historical data into a replayable day for backtesting (research only).

For one past trading day and one underlying it fetches:
  - the index's 1-minute candles      POST /v2/charts/intraday     (IDX_I, INDEX)
  - expired option minute data         POST /v2/charts/rollingoption (ATM-n..ATM+n, CALL and PUT)
and writes a session folder in the recorder's format (universe.json, observations.jsonl,
chain_snapshots.jsonl, manifest.json), so the normal replay and backtest run on it unchanged.

What is real and what is modelled (stated in the manifest and on every run):
  - index and option prices are DhanHQ's 1-minute OHLC (REAL exchange prints, one per minute);
  - the bid/ask is MODELLED around the option's close with a fixed spread by moneyness, and the
    quantities on each side are modelled too, so option quotes carry provenance ESTIMATED;
  - inside a minute the index path is O -> L/H -> H/L -> C (an assumption, not a recording);
  - expiry dates follow NSE's rules (weekly NIFTY, monthly BANK NIFTY; Tuesday from September 2025,
    Thursday before), shifted to the previous trading day for a holiday;
  - lot sizes come from today's instrument master when present, which may differ from the lot
    size in force on that day;
  - futures (for volume and OI, the participation evidence) only when that day's near-month
    contract is still listed in the instrument master (roughly the last two to three months);
    older days have no futures, so participation is missing and the strategy gate blocks trades.
"""
from __future__ import annotations

import calendar as cal
import json
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc
from .history import BASE, PACE_S, _ist, trim_block  # noqa: F401
from .market_hours import IST, is_trading_day

INDEX_SID = {"NIFTY": "13", "BANKNIFTY": "25"}
MAX_JOB_DAYS = 250          # trading days per job (~1 year); 45 requests a day and index keeps a 2-index year under 23,000
EXPIRY = {"NIFTY": ("WEEK", 10), "BANKNIFTY": ("MONTH", 10)}     # expiry flag, strikes each side of ATM
DEFAULT_LOT = {"NIFTY": 65, "BANKNIFTY": 30}
TICK = 0.05
QTY_LOTS = 20                                      # modelled size on each side of the book
BUILDER = 2          # 2: bars outside the day's 09:15–15:29 session are dropped (DhanHQ toDate is inclusive)
RULE_CHANGE = date(2025, 9, 1)                     # NSE moved index expiries from Thursday to Tuesday


def expiry_weekday(d: date) -> int:
    return 1 if d >= RULE_CHANGE else 3            # Tuesday / Thursday


def _prev_trading(d: date) -> date:
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def weekly_expiry(d: date) -> date:
    wd = expiry_weekday(d)
    e = d + timedelta(days=(wd - d.weekday()) % 7)
    e2 = _prev_trading(e)
    if e2 < d:                                     # holiday pulled the expiry before today: next week's
        e2 = _prev_trading(e + timedelta(days=7))
    return e2


def monthly_expiry(d: date) -> date:
    def last_wd(y: int, m: int) -> date:
        last = date(y, m, cal.monthrange(y, m)[1])
        wd = expiry_weekday(last)
        return _prev_trading(last - timedelta(days=(last.weekday() - wd) % 7))
    e = last_wd(d.year, d.month)
    if e < d:
        y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
        e = last_wd(y, m)
    return e


def expiry_for(u: str, d: date) -> date:
    return weekly_expiry(d) if EXPIRY[u][0] == "WEEK" else monthly_expiry(d)


def spread_pct(offset: int) -> float:
    a = abs(offset)
    return 0.3 if a <= 2 else 0.6 if a <= 5 else 1.0


def _tick(x: float) -> float:
    return round(round(x / TICK) * TICK, 2)


def lot_sizes(data_dir: Path) -> tuple[dict[str, int], str]:
    """Current lot sizes from the newest instrument master, else defaults."""
    import csv
    files = sorted((Path(data_dir) / "master").glob("instruments_*.csv"))
    out = dict(DEFAULT_LOT)
    if not files:
        return out, "default lot sizes (no instrument master on disk)"
    found: dict[str, int] = {}
    with open(files[-1], encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            inst = (r.get("SEM_INSTRUMENT_NAME") or r.get("INSTRUMENT") or "").upper()
            und = (r.get("UNDERLYING_SYMBOL") or r.get("SM_SYMBOL_NAME") or "").upper()
            if inst == "OPTIDX" and und in out and und not in found:
                try:
                    found[und] = int(float(r.get("SEM_LOT_UNITS") or r.get("LOT_SIZE") or 0))
                except ValueError:
                    pass
            if len(found) == len(out):
                break
    out.update({k: v for k, v in found.items() if v > 0})
    return out, f"lot sizes from {files[-1].name} (today's; may differ from that day)"


def listed_futures(data_dir: Path) -> dict[str, list[tuple[str, str, int]]]:
    """{underlying: [(expiry, security_id, lot)]} for index futures in the newest instrument master."""
    import csv
    files = sorted((Path(data_dir) / "master").glob("instruments_*.csv"))
    out: dict[str, list[tuple[str, str, int]]] = {u: [] for u in INDEX_SID}
    if not files:
        return out
    with open(files[-1], encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            g = lambda *ks: next((str(r[k]).strip() for k in ks if r.get(k) not in (None, "")), "")  # noqa: E731
            if g("SEM_INSTRUMENT_NAME", "INSTRUMENT").upper() != "FUTIDX":
                continue
            und = g("UNDERLYING_SYMBOL", "SM_SYMBOL_NAME").upper()
            if und in out and g("SEM_EXM_EXCH_ID", "EXCH_ID").upper() == "NSE":
                try:
                    lot = int(float(g("SEM_LOT_UNITS", "LOT_SIZE") or 0))
                except ValueError:
                    lot = 0
                out[und].append((g("SEM_EXPIRY_DATE", "SM_EXPIRY_DATE")[:10], g("SEM_SMST_SECURITY_ID", "SECURITY_ID").split(".")[0], lot))
    for v in out.values():
        v.sort()
    return out


def future_for(listed: list[tuple[str, str, int]], day: date) -> tuple[str, str, int] | None:
    """The near-month contract on that day, if it is still listed (its expiry is on or after today's oldest)."""
    for exp, sid, lot in listed:
        if exp >= day.isoformat():
            return (exp, sid, lot) if (date.fromisoformat(exp) - day).days <= 40 else None
    return None


def build_session(data_dir: Path, u: str, day: date, index: dict, options: dict[tuple[int, str], dict],
                  lots: dict[str, int], lot_note: str, fut: tuple[str, dict] | None = None) -> Path:
    """Write the session folder from already-fetched responses.

    index: the intraday response (open/high/low/close/timestamp arrays).
    options: {(offset, "CE"|"PE"): rollingoption block (open/high/low/close/iv/oi/volume/spot/strike/timestamp)}.
    """
    index, dropped = trim_block(index, day=day)
    options = {k: trim_block(v, day=day)[0] for k, v in options.items()}
    if fut is not None:
        fut = (fut[0], trim_block(fut[1], day=day)[0])
    exp = expiry_for(u, day).isoformat()
    name = f"{day.isoformat()}_HIST_{u}"
    sdir = Path(data_dir) / "sessions" / name
    sdir.mkdir(parents=True, exist_ok=True)
    lot = lots.get(u, DEFAULT_LOT[u])
    insts: dict[str, dict] = {f"NSE_IDX_{u}": {"instrument_id": f"NSE_IDX_{u}", "security_id": INDEX_SID[u], "segment": "IDX_I",
                                                "underlying": u, "kind": "IDX", "lot_size": 1, "tick_size": TICK}}
    obs: list[dict] = []
    seq = 0

    def add(iid: str, ms: int, **kw: Any) -> None:
        nonlocal seq
        seq += 1
        obs.append({"instrument_id": iid, "exchange_ms": ms, "receive_ms": ms, "process_ms": ms, "seq": seq, **kw})

    ts = index.get("timestamp") or []
    for i, t in enumerate(ts):
        o, h, lo, c = (index[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, lo, c):
            continue
        base = int(t) * 1000
        mid = (lo, h) if c >= o else (h, lo)
        for off, px in ((1000, o), (20_000, mid[0]), (40_000, mid[1]), (59_000, c)):
            add(f"NSE_IDX_{u}", base + off, ltp=_tick(px), provenance="REAL")

    fut_note = "No futures: volume and OI measures unavailable."
    if fut is not None:
        fexp, fdata = fut
        fid = f"NSE_FUT_{u}_{fexp}"
        insts[fid] = {"instrument_id": fid, "security_id": f"HISTFUT{u}{fexp}", "segment": "NSE_FNO", "underlying": u,
                      "kind": "FUT", "expiry": fexp, "lot_size": lot, "tick_size": TICK}
        cum = 0
        fts = fdata.get("timestamp") or []
        for i, t in enumerate(fts):
            c = fdata["close"][i]
            if c is None:
                continue
            cum += int(fdata.get("volume", [0] * len(fts))[i] or 0)
            oi = (fdata.get("open_interest") or [None] * len(fts))[i]
            add(fid, int(t) * 1000 + 59_000, ltp=_tick(c), bid=_tick(c - TICK), ask=_tick(c + TICK),
                bid_qty=QTY_LOTS * lot, ask_qty=QTY_LOTS * lot, volume=cum, oi=oi, provenance="ESTIMATED")
        fut_note = f"Futures {fexp}: DhanHQ 1-minute candles (volume, OI); bid/ask modelled one tick each side."

    chain_at: dict[int, dict] = {}
    for (off, kind), blk in options.items():
        bts = blk.get("timestamp") or []
        g = lambda k: blk.get(k) or [None] * len(bts)  # noqa: E731
        for i, t in enumerate(bts):
            strike, close = g("strike")[i], g("close")[i]
            if strike is None or close is None or close <= 0:
                continue
            strike = float(strike)
            iid = f"NSE_OPT_{u}_{exp}_{int(strike) if strike.is_integer() else strike}_{kind}"
            if iid not in insts:
                insts[iid] = {"instrument_id": iid, "security_id": f"HIST{u}{exp}{strike:g}{kind}", "segment": "NSE_FNO",
                              "underlying": u, "kind": kind, "expiry": exp, "strike": strike, "lot_size": lot,
                              "tick_size": TICK}
            half = max(TICK, close * spread_pct(off) / 200)
            bid, ask = max(TICK, _tick(close - half)), _tick(close + half)
            if ask <= bid:
                ask = round(bid + TICK, 2)
            ms = int(t) * 1000 + 59_500
            add(iid, ms, ltp=_tick(close), bid=bid, ask=ask, bid_qty=QTY_LOTS * lot, ask_qty=QTY_LOTS * lot,
                volume=g("volume")[i], oi=g("oi")[i], provenance="ESTIMATED")
            snap = chain_at.setdefault(ms, {"spot": g("spot")[i], "oc": {}})
            side = snap["oc"].setdefault(f"{strike:.6f}", {})
            side[kind.lower()] = {"last_price": _tick(close), "top_bid_price": bid, "top_ask_price": ask,
                                  "top_bid_quantity": QTY_LOTS * lot, "top_ask_quantity": QTY_LOTS * lot,
                                  "oi": g("oi")[i], "volume": g("volume")[i], "implied_volatility": g("iv")[i]}

    obs.sort(key=lambda r: (r["receive_ms"], r["seq"]))
    (sdir / "universe.json").write_text(json.dumps({"instruments": list(insts.values())}), encoding="utf-8")
    with open(sdir / "observations.jsonl", "w", encoding="utf-8") as fh:
        for r in obs:
            fh.write(json.dumps(r) + "\n")
    with open(sdir / "chain_snapshots.jsonl", "w", encoding="utf-8") as fh:
        for ms in sorted(chain_at):
            s = chain_at[ms]
            fh.write(json.dumps({"snapshot_id": f"{name}-{ms}", "underlying": u, "expiry": exp, "captured_ms": ms,
                                 "provenance": "ESTIMATED", "response": {"data": {"last_price": s["spot"], "oc": s["oc"]}}}) + "\n")
    manifest = {"trading_date": day.isoformat(), "simulated": False, "closed": True, "source": "DHANHQ_HISTORY",
                "modelled_spreads": True, "underlyings": [u], "expiry": exp, "builder": BUILDER,
                "index_bars_dropped_outside_session": dropped,
                "counts": {"observations": len(obs), "chain_snapshots": len(chain_at), "instruments": len(insts)},
                "created": datetime.now(IST).isoformat(timespec="seconds"),
                "notes": ["Index and option prices: DhanHQ 1-minute candles (one print per minute).",
                          "Option bid/ask and sizes: MODELLED around the close (0.3% / 0.6% / 1.0% spread by distance from ATM).",
                          "Index path inside each minute assumed O, low/high, high/low, C.",
                          f"Expiry {exp} from NSE rules; {lot_note}.", fut_note]}
    (sdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return sdir


def _builder(sdir: Path) -> int:
    """Builder version of a history day (0 for days built before session trimming, which are rebuilt)."""
    try:
        return int(json.loads((sdir / "manifest.json").read_text(encoding="utf-8")).get("builder", 0))
    except (OSError, ValueError, TypeError):
        return 0


class HistorySessions:
    """Background jobs that fetch DhanHQ history and build replayable days."""

    def __init__(self, env_path: Path, data_dir: Path, post: Callable[..., tuple[int, bytes]] = dc._default_post,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.env_path, self.data_dir, self.post, self.sleep = env_path, Path(data_dir), post, sleep
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        v = dc.read_env(self.env_path)
        if not v.get("DHAN_CLIENT_ID") or not v.get("DHAN_ACCESS_TOKEN"):
            raise ValueError("No DhanHQ client ID and access token in .env. Add them in Administration › DhanHQ.")
        return {"access-token": v["DHAN_ACCESS_TOKEN"], "client-id": v["DHAN_CLIENT_ID"],
                "Content-Type": "application/json", "Accept": "application/json"}

    @staticmethod
    def requests_per_day() -> int:
        return 1 + 2 * (2 * EXPIRY["NIFTY"][1] + 1) + 1          # index + calls/puts ATM±10 + futures

    def start(self, underlyings: list[str], f: str, t: str, skip_existing: bool = True) -> dict[str, Any]:
        headers = self._headers()
        us = [x.upper() for x in underlyings if x.upper() in INDEX_SID]
        if not us:
            raise ValueError("Pick NIFTY, BANKNIFTY or both.")
        d0, d1 = date.fromisoformat(f), date.fromisoformat(t)
        today = datetime.now(IST).date()
        if d1 < d0 or d1 >= today:
            raise ValueError("Pick past trading days (the end date must be before today).")
        days = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
        days = [d for d in days if is_trading_day(d)]
        if d0 < today - timedelta(days=5 * 366):
            raise ValueError("DhanHQ keeps about 5 years of minute data; pick a later start date.")
        if not days or len(days) > MAX_JOB_DAYS:
            raise ValueError(f"Between 1 and {MAX_JOB_DAYS} trading days per job (you picked {len(days)}). "
                             f"For longer spans run several jobs; each uses about {self.requests_per_day()} DhanHQ requests "
                             f"per day and index, and the Data API allows 100,000 a day.")
        have = {p.name for p in (self.data_dir / "sessions").glob("*_HIST_*") if _builder(p) >= BUILDER} if skip_existing else set()
        todo = [(d, u) for d in days for u in us if f"{d.isoformat()}_HIST_{u}" not in have]
        est_s = len(todo) * self.requests_per_day() * (PACE_S + 0.15)
        job = {"id": uuid.uuid4().hex[:10], "state": "RUNNING", "started": time.time(), "done": 0,
               "total": len(todo), "skipped_existing": len(days) * len(us) - len(todo), "sessions": [], "errors": [],
               "requests_est": len(todo) * self.requests_per_day(), "eta_min": round(est_s / 60, 1),
               "spec": {"underlyings": us, "from": f, "to": t, "trading_days": len(days)}, "_stop": False}
        with self.lock:
            self.jobs[job["id"]] = job
        threading.Thread(target=self._run, args=(job, headers, todo), daemon=True, name=f"histsess-{job['id']}").start()
        return self.public(job)

    def _call(self, path: str, body: dict, headers: dict, retry: bool = False) -> tuple[dict | None, str | None, bool]:
        self.sleep(PACE_S)
        try:
            code, raw = self.post(f"{BASE}/{path}", json.dumps(body).encode(), headers, 30.0)
        except Exception as e:  # noqa: BLE001
            return None, f"Could not reach api.dhan.co ({type(e).__name__})", False
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            j = {}
        if code in (401, 403):
            return None, "DhanHQ rejected the token or the Data API subscription", True
        if code == 429:
            if not retry:
                self.sleep(2.0)
                return self._call(path, body, headers, retry=True)
            return None, "Rate limited by DhanHQ", False
        if code != 200:
            return None, f"DhanHQ: {j.get('errorMessage') or j.get('remarks') or f'HTTP {code}'}", False
        return j, None, False

    def _run(self, job: dict, headers: dict, todo: list[tuple[date, str]]) -> None:
        lots, lot_note = lot_sizes(self.data_dir)
        futs = listed_futures(self.data_dir)
        try:
            for d, u in todo:
                if job["_stop"]:
                    raise StopIteration
                nxt = (d + timedelta(days=1)).isoformat()
                idx, err, fatal = self._call("intraday", {"securityId": INDEX_SID[u], "exchangeSegment": "IDX_I",
                                                          "instrument": "INDEX", "interval": "1", "oi": False,
                                                          "fromDate": d.isoformat(), "toDate": nxt}, headers)
                if err:
                    job["errors"].append(f"{d} {u} index: {err}")
                    if fatal:
                        raise RuntimeError(err)
                    job["done"] += 1
                    continue
                if not (idx or {}).get("timestamp"):
                    job["errors"].append(f"{d} {u}: no index candles (holiday?)")
                    job["done"] += 1
                    continue
                flag, n = EXPIRY[u]
                opts: dict[tuple[int, str], dict] = {}
                for off in range(-n, n + 1):
                    ref = "ATM" if off == 0 else f"ATM{'+' if off > 0 else '-'}{abs(off)}"
                    for side, kind in (("CALL", "CE"), ("PUT", "PE")):
                        if job["_stop"]:
                            raise StopIteration
                        data, err, fatal = self._call("rollingoption", {
                            "exchangeSegment": "NSE_FNO", "interval": "1", "securityId": INDEX_SID[u], "instrument": "OPTIDX",
                            "expiryFlag": flag, "expiryCode": 1, "strike": ref, "drvOptionType": side,
                            "requiredData": ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"],
                            "fromDate": d.isoformat(), "toDate": nxt}, headers)
                        if err:
                            job["errors"].append(f"{d} {u} {ref} {side}: {err}")
                            if fatal:
                                raise RuntimeError(err)
                            continue
                        blk = ((data or {}).get("data") or {}).get(kind.lower()) or {}
                        if blk.get("timestamp"):
                            opts[(off, kind)] = blk
                fut = None
                fx = future_for(futs.get(u, []), d)
                if fx is not None:
                    fd, err, _ = self._call("intraday", {"securityId": fx[1], "exchangeSegment": "NSE_FNO", "instrument": "FUTIDX",
                                                         "interval": "1", "oi": True, "fromDate": d.isoformat(), "toDate": nxt}, headers)
                    if fd and fd.get("timestamp"):
                        fut = (fx[0], fd)
                    elif err:
                        job["errors"].append(f"{d} {u} futures: {err}")
                if fut is None:
                    job["errors"].append(f"{d} {u}: no futures data for that day (contract no longer listed), so participation is missing")
                if not opts:
                    job["errors"].append(f"{d} {u}: DhanHQ returned no option data")
                else:
                    sdir = build_session(self.data_dir, u, d, idx, opts, lots, lot_note, fut)
                    job["sessions"].append(sdir.name)
                job["done"] += 1
        except StopIteration:
            pass
        except Exception as e:  # noqa: BLE001
            job.update(state="FAILED", error=str(e))
        if job["state"] == "RUNNING":
            job["state"] = "STOPPED" if job["_stop"] else "FINISHED"
        job["finished"] = time.time()

    def stop(self, jid: str) -> None:
        j = self.jobs.get(jid)
        if j:
            j["_stop"] = True

    def public(self, job: dict) -> dict[str, Any]:
        return {k: v for k, v in job.items() if not k.startswith("_")}

    def list(self) -> list[dict[str, Any]]:
        return [self.public(j) for j in sorted(self.jobs.values(), key=lambda j: -j["started"])]
