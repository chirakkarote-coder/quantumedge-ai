"""Fetch historical data from the DhanHQ Data API into CSV files (display and research only).

Candles: POST /v2/charts/intraday (1, 5, 15, 25, 60 minute; at most 90 days per request;
about 5 years back) and POST /v2/charts/historical (daily). Expired options: POST
/v2/charts/rollingoption (minute data by strike relative to ATM, one day per request).
Responses are parallel arrays (open, high, low, close, volume, timestamp in epoch seconds,
open_interest). Files go to <data>/csv/history/ and <data>/csv/options_history/.
DhanHQ allows 5 data requests per second; jobs pace themselves below that.
"""
from __future__ import annotations

import csv
import io
import json
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc
from .market_hours import IST, is_trading_day

BASE = "https://api.dhan.co/v2/charts"
INTERVALS = ("1", "5", "15", "25", "60", "D")
SEGMENTS = ("IDX_I", "NSE_EQ", "BSE_EQ", "NSE_FNO", "BSE_FNO", "MCX_COMM")
INSTRUMENTS = ("INDEX", "EQUITY", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK", "FUTCOM")
MAX_INTRADAY_DAYS = 90
MAX_ITEMS = 25
MAX_OPTION_DAYS = 31
MAX_STRIKE_OFFSET = 10
PACE_S = 0.25
CANDLE_COLS = ["time_ist", "epoch_s", "open", "high", "low", "close", "volume", "oi"]
OPTION_COLS = ["time_ist", "epoch_s", "strike_ref", "type", "strike", "spot", "open", "high", "low", "close", "volume",
               "oi", "iv"]


SESSION_FIRST_MIN = 9 * 60 + 15      # first 1-minute bar 09:15
SESSION_LAST_MIN = 15 * 60 + 29      # last 1-minute bar 15:29 (bars from 15:30 on are after the close)


def in_session(epoch_s: float, day: date | None = None, last_day: date | None = None) -> bool:
    """True for a bar inside the NSE cash session (09:15–15:29 IST), on `day` (if given) and not after `last_day`.

    Tested on 4 Dec 2026: DhanHQ treats toDate as inclusive (a one-day request with toDate = next day returns
    both days), recent rollingoption responses run to 15:39, and some 2021 index minutes run 07:06–19:08.
    """
    dt = datetime.fromtimestamp(epoch_s, IST)
    if (day is not None and dt.date() != day) or (last_day is not None and dt.date() > last_day):
        return False
    m = dt.hour * 60 + dt.minute
    return SESSION_FIRST_MIN <= m <= SESSION_LAST_MIN


def trim_block(blk: dict[str, Any] | None, day: date | None = None, last_day: date | None = None) -> tuple[dict[str, Any], int]:
    """Keep only in-session bars of a DhanHQ parallel-array response; returns (block, bars dropped)."""
    blk = dict(blk or {})
    ts = blk.get("timestamp") or []
    keep = [i for i, t in enumerate(ts) if t is not None and in_session(t, day, last_day)]
    if len(keep) == len(ts):
        return blk, 0
    for k, v in list(blk.items()):
        if isinstance(v, list) and len(v) == len(ts):
            blk[k] = [v[i] for i in keep]
    return blk, len(ts) - len(keep)


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(s)).strip("_")[:40] or "ITEM"


def _ist(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, IST).strftime("%Y-%m-%d %H:%M:%S")


def chunks(d0: date, d1: date, days: int) -> list[tuple[date, date]]:
    out, s = [], d0
    while s <= d1:
        e = min(d1, s + timedelta(days=days - 1))
        out.append((s, e))
        s = e + timedelta(days=1)
    return out


def candle_rows(data: dict[str, Any]) -> list[list[Any]]:
    ts = data.get("timestamp") or []
    col = lambda k: data.get(k) or [None] * len(ts)  # noqa: E731
    o, h, l, c, v, oi = col("open"), col("high"), col("low"), col("close"), col("volume"), col("open_interest")
    return [[_ist(t), int(t), o[i], h[i], l[i], c[i], v[i], oi[i]] for i, t in enumerate(ts)]


class HistoryJobs:
    def __init__(self, env_path: Path, data_dir: Path, post: Callable[..., tuple[int, bytes]] = dc._default_post,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.env_path, self.data_dir, self.post, self.sleep = env_path, Path(data_dir), post, sleep
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ validation
    def _headers(self) -> dict[str, str]:
        v = dc.read_env(self.env_path)
        cid, tok = v.get("DHAN_CLIENT_ID", ""), v.get("DHAN_ACCESS_TOKEN", "")
        if not cid or not tok:
            raise ValueError("Add the DhanHQ client ID and access token in Administration › DhanHQ first.")
        return {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}

    @staticmethod
    def _dates(f: str, t: str) -> tuple[date, date]:
        try:
            d0, d1 = date.fromisoformat(f), date.fromisoformat(t)
        except (TypeError, ValueError):
            raise ValueError("Dates must be YYYY-MM-DD.") from None
        if d1 < d0:
            raise ValueError("The end date is before the start date.")
        if d1 > datetime.now(IST).date():
            raise ValueError("The end date is in the future.")
        if d0 < datetime.now(IST).date() - timedelta(days=5 * 366):
            raise ValueError("DhanHQ keeps about 5 years of intraday data.")
        return d0, d1

    def start_candles(self, items: list[dict], interval: str, f: str, t: str, oi: bool = False) -> dict[str, Any]:
        headers = self._headers()
        if interval not in INTERVALS:
            raise ValueError(f"Interval must be one of {', '.join(INTERVALS)} (D = daily).")
        d0, d1 = self._dates(f, t)
        if not 1 <= len(items) <= MAX_ITEMS:
            raise ValueError(f"Pick between 1 and {MAX_ITEMS} instruments.")
        clean = []
        for it in items:
            seg, ins, sid = str(it.get("segment", "")), str(it.get("instrument", "")), str(it.get("security_id", ""))
            if seg not in SEGMENTS or ins not in INSTRUMENTS or not sid.isdigit():
                raise ValueError(f"'{it.get('name', sid)}': segment, instrument or security ID is not valid.")
            clean.append({"name": _safe(it.get("name") or sid), "segment": seg, "instrument": ins, "security_id": sid})
        parts = [(d0, d1)] if interval == "D" else chunks(d0, d1, MAX_INTRADAY_DAYS)
        job = self._new("CANDLES", len(clean) * len(parts), {"items": clean, "interval": interval, "from": f, "to": t})
        threading.Thread(target=self._run_candles, args=(job, headers, clean, interval, parts, oi), daemon=True,
                         name=f"history-{job['id']}").start()
        return self.public(job)

    def start_options(self, underlying: str, security_id: str, instrument: str, expiry_flag: str, expiry_code: int,
                      strikes: int, sides: list[str], interval: str, f: str, t: str) -> dict[str, Any]:
        headers = self._headers()
        if interval not in INTERVALS[:-1]:
            raise ValueError("Interval must be 1, 5, 15, 25 or 60 minutes.")
        if expiry_flag not in ("WEEK", "MONTH") or expiry_code not in (1, 2, 3) or instrument not in ("OPTIDX", "OPTSTK"):
            raise ValueError("Expiry must be WEEK or MONTH with code 1 (near), 2 (next) or 3 (far).")
        lim = MAX_STRIKE_OFFSET if instrument == "OPTIDX" else 3
        if not 0 <= strikes <= lim:
            raise ValueError(f"Strikes around ATM: 0 to {lim} for this instrument.")
        sides = [s for s in ("CALL", "PUT") if s in sides]
        if not sides or not str(security_id).isdigit():
            raise ValueError("Pick CALL, PUT or both, and a valid underlying.")
        d0, d1 = self._dates(f, t)
        days = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
        days = [d for d in days if is_trading_day(d)]
        if len(days) > MAX_OPTION_DAYS:
            raise ValueError(f"At most {MAX_OPTION_DAYS} trading days per fetch (one request per day, strike and side).")
        if not days:
            raise ValueError("No trading days in that range.")
        refs = ["ATM"] + [f"ATM{'+' if k > 0 else '-'}{abs(k)}" for k in range(-strikes, strikes + 1) if k]
        refs.sort(key=lambda r: 0 if r == "ATM" else int(r[3:]))
        spec = {"underlying": _safe(underlying), "security_id": str(security_id), "instrument": instrument,
                "expiry_flag": expiry_flag, "expiry_code": expiry_code, "interval": interval, "from": f, "to": t,
                "refs": refs, "sides": sides}
        job = self._new("OPTIONS", len(days) * len(refs) * len(sides), spec)
        threading.Thread(target=self._run_options, args=(job, headers, spec, days), daemon=True,
                         name=f"history-{job['id']}").start()
        return self.public(job)

    # ------------------------------------------------------------------ jobs
    def _new(self, kind: str, total: int, spec: dict) -> dict[str, Any]:
        job = {"id": uuid.uuid4().hex[:10], "kind": kind, "state": "RUNNING", "started": time.time(), "done": 0,
               "total": total, "rows": 0, "files": [], "errors": [], "spec": spec, "_stop": False,
               "notes": {}}   # bars dropped as outside 09:15–15:29 or after the requested end date
        with self.lock:
            self.jobs[job["id"]] = job
            for old in sorted(self.jobs, key=lambda k: self.jobs[k]["started"])[:-20]:
                self.jobs.pop(old, None)
        return job

    def _call(self, path: str, body: dict, headers: dict) -> tuple[dict | None, str | None, bool]:
        """(data, error, fatal)."""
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
            return None, ("DhanHQ rejected the token (expired?)" if code == 401 else
                          "DhanHQ refused: check that the Data API subscription is active"), True
        if code == 429:
            self.sleep(2.0)
            return None, "Rate limited by DhanHQ", False
        if code != 200:
            msg = j.get("errorMessage") or j.get("remarks") or j.get("errorCode") or f"HTTP {code}"
            return None, f"DhanHQ: {msg}", False
        return j, None, False

    def _run_candles(self, job, headers, items, interval, parts, oi) -> None:
        root = self.data_dir / "csv" / "history"
        root.mkdir(parents=True, exist_ok=True)
        label = "daily" if interval == "D" else f"{interval}min"
        try:
            for it in items:
                rows: list[list[Any]] = []
                for a, b in parts:
                    if job["_stop"]:
                        break
                    body = {"securityId": it["security_id"], "exchangeSegment": it["segment"], "instrument": it["instrument"],
                            "oi": bool(oi), "fromDate": a.isoformat(), "toDate": (b + timedelta(days=1)).isoformat()}
                    if interval == "D":
                        body["expiryCode"] = 0
                    else:
                        body["interval"] = interval
                    data, err, fatal = self._call("historical" if interval == "D" else "intraday", body, headers)
                    job["done"] += 1
                    if err:
                        job["errors"].append(f"{it['name']} {a} to {b}: {err}")
                        if fatal:
                            raise RuntimeError(err)
                        continue
                    if interval == "D":
                        rows += candle_rows(data or {})
                    else:
                        blk, dropped = trim_block(data, last_day=b)
                        if dropped:
                            job["notes"][it["name"]] = job["notes"].get(it["name"], 0) + dropped
                        rows += candle_rows(blk)
                if rows:
                    seen, uniq = set(), []
                    for r in sorted(rows, key=lambda r: r[1]):
                        if r[1] not in seen:
                            seen.add(r[1])
                            uniq.append(r)
                    name = f"{it['name']}_{it['segment']}_{label}_{job['spec']['from']}_to_{job['spec']['to']}.csv"
                    with open(root / name, "w", newline="", encoding="utf-8") as fh:
                        w = csv.writer(fh)
                        w.writerow(CANDLE_COLS)
                        w.writerows([["" if v is None else v for v in r] for r in uniq])
                    job["files"].append(f"history/{name}")
                    job["rows"] += len(uniq)
                elif not job["_stop"]:
                    job["errors"].append(f"{it['name']}: DhanHQ returned no candles for that range.")
            job["state"] = "STOPPED" if job["_stop"] else "FINISHED"
        except Exception as e:  # noqa: BLE001
            job.update(state="FAILED", error=str(e))
        job["finished"] = time.time()

    def _run_options(self, job, headers, spec, days) -> None:
        root = self.data_dir / "csv" / "options_history"
        root.mkdir(parents=True, exist_ok=True)
        rows: list[list[Any]] = []
        try:
            for d in days:
                for ref in spec["refs"]:
                    for side in spec["sides"]:
                        if job["_stop"]:
                            raise StopIteration
                        body = {"exchangeSegment": "NSE_FNO", "interval": spec["interval"], "securityId": spec["security_id"],
                                "instrument": spec["instrument"], "expiryFlag": spec["expiry_flag"],
                                "expiryCode": spec["expiry_code"], "strike": ref, "drvOptionType": side,
                                "requiredData": ["open", "high", "low", "close", "iv", "volume", "strike", "oi", "spot"],
                                "fromDate": d.isoformat(), "toDate": (d + timedelta(days=1)).isoformat()}
                        data, err, fatal = self._call("rollingoption", body, headers)
                        job["done"] += 1
                        if err:
                            job["errors"].append(f"{d} {ref} {side}: {err}")
                            if fatal:
                                raise RuntimeError(err)
                            continue
                        blk = ((data or {}).get("data") or {}).get("ce" if side == "CALL" else "pe") or {}
                        blk, dropped = trim_block(blk, day=d)
                        if dropped:
                            job["notes"][str(d)] = job["notes"].get(str(d), 0) + dropped
                        ts = blk.get("timestamp") or []
                        g = lambda k: blk.get(k) or [None] * len(ts)  # noqa: E731
                        for i, t in enumerate(ts):
                            rows.append([_ist(t), int(t), ref, "CE" if side == "CALL" else "PE", g("strike")[i], g("spot")[i],
                                         g("open")[i], g("high")[i], g("low")[i], g("close")[i], g("volume")[i],
                                         g("oi")[i], g("iv")[i]])
        except StopIteration:
            pass
        except Exception as e:  # noqa: BLE001
            job.update(state="FAILED", error=str(e))
        if rows:
            name = (f"{spec['underlying']}_expired_options_{spec['expiry_flag']}{spec['expiry_code']}_"
                    f"{spec['interval']}min_{spec['from']}_to_{spec['to']}.csv")
            with open(root / name, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(OPTION_COLS)
                w.writerows([["" if v is None else v for v in r] for r in sorted(rows, key=lambda r: (r[1], r[3], r[4] or 0))])
            job["files"].append(f"options_history/{name}")
            job["rows"] = len(rows)
        if job["state"] == "RUNNING":
            job["state"] = "STOPPED" if job["_stop"] else "FINISHED"
            if not rows and not job["_stop"]:
                job["errors"].append("DhanHQ returned no option data for that range.")
        job["finished"] = time.time()

    def stop(self, jid: str) -> None:
        if jid in self.jobs:
            self.jobs[jid]["_stop"] = True

    def public(self, job: dict) -> dict[str, Any]:
        out = {k: v for k, v in job.items() if not k.startswith("_")}
        out["errors"] = job["errors"][-50:]
        return out

    def list(self) -> list[dict[str, Any]]:
        return [self.public(j) for j in sorted(self.jobs.values(), key=lambda j: -j["started"])]


# ---------------------------------------------------------------------- instrument search
_SEG = {("NSE", "EQUITY"): "NSE_EQ", ("BSE", "EQUITY"): "BSE_EQ", ("NSE", "INDEX"): "IDX_I", ("BSE", "INDEX"): "IDX_I",
        ("NSE", "FUTIDX"): "NSE_FNO", ("NSE", "FUTSTK"): "NSE_FNO", ("BSE", "FUTIDX"): "BSE_FNO",
        ("MCX", "FUTCOM"): "MCX_COMM"}


def search_master(master_text: str, q: str, today: date, limit: int = 30) -> list[dict[str, Any]]:
    """Find indices, stocks, index/stock futures (current and later expiries) and MCX futures by symbol."""
    q = q.strip().upper()
    if len(q) < 2:
        return []
    out = []
    rdr = csv.DictReader(io.StringIO(master_text))
    for row in rdr:
        g = lambda *ks: next((row[k].strip() for k in ks if row.get(k) not in (None, "")), "")  # noqa: E731
        exch = g("SEM_EXM_EXCH_ID", "EXCH_ID").upper()
        inst = g("SEM_INSTRUMENT_NAME", "INSTRUMENT").upper()
        seg = _SEG.get((exch, inst))
        if not seg:
            continue
        raw_sym = g("SEM_TRADING_SYMBOL", "SYMBOL_NAME")
        sym = raw_sym.upper()
        und = g("UNDERLYING_SYMBOL").upper()
        if not (sym.startswith(q) or und == q):
            continue
        if inst == "EQUITY" and g("SEM_SERIES", "SERIES").upper() not in ("EQ", ""):
            continue
        exp = g("SEM_EXPIRY_DATE", "SM_EXPIRY_DATE")[:10]
        if exp and exp < today.isoformat():
            continue
        out.append({"name": raw_sym, "segment": seg, "instrument": inst, "security_id": g("SEM_SMST_SECURITY_ID", "SECURITY_ID").split(".")[0],
                    "expiry": exp or None})
    out.sort(key=lambda r: (r["name"].upper() != q, r["instrument"] not in ("INDEX", "EQUITY"), r["expiry"] or "", r["name"]))
    return out[:limit]
