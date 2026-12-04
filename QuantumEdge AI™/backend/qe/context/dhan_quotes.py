"""DhanHQ market-quote snapshot (REST) for when no live session is running. Display only.

Uses POST /v2/marketfeed/ohlc of the DhanHQ Data API (your plan; up to 1,000
instruments per request, one request per second). Outside market hours the last
price is the last traded price of the previous session. Credentials come from the
local .env and are never returned or logged. Never a decision input.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc

OHLC_URL = "https://api.dhan.co/v2/marketfeed/ohlc"
CACHE_S = 10
IST = timezone(timedelta(hours=5, minutes=30))
BASE = {"NIFTY": ("13", "NIFTY 50"), "BANKNIFTY": ("25", "NIFTY Bank")}


def market_open(now: datetime | None = None) -> bool:
    """NSE normal session, Monday to Friday, minus the NSE holiday list (qe.datalib.market_hours)."""
    from ..datalib.market_hours import market_open as _mo
    return _mo(now)


def _latest_master(data_dir: Path) -> Path | None:
    files = sorted((Path(data_dir) / "master").glob("instruments_*.csv"))
    return files[-1] if files else None


_IDS_CACHE: dict[tuple, tuple[dict[str, str], str]] = {}


def index_ids(data_dir: Path, app_root: Path) -> tuple[dict[str, str], str]:
    """{name: security_id} for NIFTY, BANK NIFTY and the extra indices found in the latest master.
    Cached per master file: the master is tens of MB and this is called on every board refresh."""
    m = _latest_master(data_dir)
    if m is None:
        return {k: v[0] for k, v in BASE.items()}, \
            "No instrument master on disk yet (run.bat option 5 downloads it), so only NIFTY and BANK NIFTY."
    try:
        key = (str(m), m.stat().st_mtime)
    except OSError:
        key = None
    if key is not None and key in _IDS_CACHE:
        ids, note = _IDS_CACHE[key]
        return dict(ids), note
    ids, note = _index_ids_from(m, app_root)
    if key is not None:
        _IDS_CACHE.clear()
        _IDS_CACHE[key] = (dict(ids), note)
    return ids, note


def _index_ids_from(m: Path, app_root: Path) -> tuple[dict[str, str], str]:
    ids = {k: v[0] for k, v in BASE.items()}
    tools = str(Path(app_root) / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    try:
        import extra_indices  # type: ignore
        found, _missing = extra_indices.find_extra_indices(m.read_text(encoding="utf-8", errors="replace"))
    except Exception as e:  # noqa: BLE001
        return ids, f"Could not read {m.name} ({type(e).__name__})."
    for name, (_exch, sid) in found.items():
        ids[name] = sid
    return ids, f"Security IDs from {m.name}."


class DhanQuotes:
    def __init__(self, env_path: Path, data_dir: Path, app_root: Path,
                 post: Callable[..., tuple[int, bytes]] = dc._default_post, clock: Callable[[], float] = time.time):
        self.env_path, self.data_dir, self.app_root = env_path, data_dir, app_root
        self.post, self.clock = post, clock
        self.lock = threading.Lock()
        self.cache: dict[str, Any] | None = None
        self.cache_t = 0.0

    def snapshot(self, force: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.cache is not None and not force and self.clock() - self.cache_t < CACHE_S:
                return self.cache
            self.cache = self._fetch()
            self.cache_t = self.clock()
            return self.cache

    def _fetch(self) -> dict[str, Any]:
        out = self._fetch_live()
        if out.get("status") == "OK":
            return out
        from ..datalib import quotes_csv
        snap = quotes_csv.load_last(self.data_dir, "dhan_index_ohlc")
        if not snap or not snap["idx"]:
            return out
        rows = {}
        for name, key in snap["idx"].items():
            q = snap["latest"].get(key) or {}
            last, ref = q.get("ltp"), q.get("prev_close")
            rows[name] = {"last": last, "open": q.get("open"), "high": q.get("high"), "low": q.get("low"), "ref_close": ref,
                          "change_pct": round((last / ref - 1) * 100, 2) if last and ref else None}
        when = datetime.fromtimestamp(snap["fetched_ms"] / 1000, IST).strftime("%d %b %Y %H:%M")
        return {**out, "status": "SAVED", "rows": rows, "saved_ms": snap["fetched_ms"],
                "message": f"Last saved DhanHQ prices from {when} IST (data/csv/quotes/{snap['file']}). "
                           f"A fresh fetch failed: {out.get('message', '')}",
                "change_note": "Change is against the 'close' DhanHQ reported in the OHLC block at that time."}

    def _fetch_live(self) -> dict[str, Any]:
        now_ms = int(self.clock() * 1000)
        base = {"fetched_ms": now_ms, "market_open": market_open(), "decision_use": False,
                "source": "DhanHQ Data API · market quote (REST)", "rows": {}}
        vals = dc.read_env(self.env_path)
        cid, tok = vals.get("DHAN_CLIENT_ID", ""), vals.get("DHAN_ACCESS_TOKEN", "")
        if not cid or not tok:
            return {**base, "status": "NOT CONFIGURED",
                    "message": "Add the DhanHQ client ID and access token in Administration › DhanHQ to fetch last prices."}
        ids, ids_note = index_ids(self.data_dir, self.app_root)
        body = json.dumps({"IDX_I": [int(x) for x in ids.values()]}).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}
        try:
            code, raw = self.post(OHLC_URL, body, headers, 10.0)
        except Exception as e:  # noqa: BLE001
            return {**base, "status": "NETWORK ERROR", "message": f"Could not reach api.dhan.co ({type(e).__name__})."}
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            j = {}
        if code != 200 or j.get("status") != "success":
            hint = {401: "Token rejected or expired. Generate a new one on web.dhan.co.",
                    403: "Not permitted. Check that the Data API subscription is active.",
                    429: "Rate limited by DhanHQ; it will retry in a minute."}.get(code, "DhanHQ refused the request.")
            return {**base, "status": "REJECTED", "http_status": code, "message": hint}
        data = ((j.get("data") or {}).get("IDX_I") or {})
        rows = {}
        for name, sid in ids.items():
            q = data.get(sid) or data.get(str(sid))
            if not q:
                continue
            o = q.get("ohlc") or {}
            last, ref = q.get("last_price"), o.get("close")
            rows[name] = {"last": last, "open": o.get("open"), "high": o.get("high"), "low": o.get("low"), "ref_close": ref,
                          "change_pct": round((last / ref - 1) * 100, 2) if last and ref else None}
        try:
            from ..datalib import quotes_csv
            quotes_csv.save_snapshot(self.data_dir, {f"IDX_I:{ids[n]}": {"ltp": r["last"], "open": r["open"], "high": r["high"],
                                                                          "low": r["low"], "prev_close": r["ref_close"]}
                                                     for n, r in rows.items()},
                                     {}, {n: f"IDX_I:{ids[n]}" for n in rows}, now_ms, name="dhan_index_ohlc")
        except OSError:
            pass
        return {**base, "status": "OK", "rows": rows, "ids_note": ids_note,
                "message": ("Market open: REST snapshot, refreshed every 10 seconds; the live feed is faster."
                            if base["market_open"] else "Market closed: last traded prices from the previous session."),
                "change_note": "Change is against the 'close' DhanHQ reports in the OHLC block."}
