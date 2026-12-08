"""Keep a rolling store of DhanHQ 1-minute history current (default: the last month).

On app start and again after each market close (checked every 10 minutes), for each index:
  1. Index 1-minute candles: fetch only the dates missing from
     <data>/csv/history/rolling/<U>_1min.csv (90-day requests) and append them, deduplicated.
  2. Backtest days: start a history-days job for the window; days already built are skipped,
     so after the first run it only fetches the newest day.
Nothing is deleted when the window moves on: older rows and days stay for analysis.
Settings live in <data>/history_auto.json; the person can switch it off or change the window.
"""
from __future__ import annotations

import csv
import json
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc
from .history import BASE, MAX_INTRADAY_DAYS, PACE_S, CANDLE_COLS, candle_rows, chunks, in_session, trim_block
from .history_session import INDEX_SID
from .market_hours import IST, is_trading_day

INDEX_MIN_DAYS = 400       # calendar days of 1-minute index history kept by default (about 270 trading days)
DEFAULTS = {"enabled": True, "days": 30, "underlyings": ["NIFTY", "BANKNIFTY"], "backtest_days": True,
            "index_days": None}     # index 1-minute window; None = same as "days" (backtest days, ~45 requests each)
AFTER_CLOSE = (15, 45)
FULL_DAY_BARS = 360          # a day with fewer in-session bars is treated as incomplete and fetched again
CHECK_S = 600


class HistoryKeeper:
    def __init__(self, data_dir: Path, env_path: Path, start_days: Callable[[list[str], str, str], Any],
                 post: Callable[..., tuple[int, bytes]] = dc._default_post, sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(IST),
                 on_update: Callable[[], Any] | None = None) -> None:
        self.data_dir, self.env_path, self.start_days = Path(data_dir), Path(env_path), start_days
        self.on_update = on_update          # called after each run that reached DhanHQ (the app moves to the new day)
        self.post, self.sleep, self.now = post, sleep, now
        self.state: dict[str, Any] = {"last_run": None, "last_result": None, "running": False, "notes": []}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- settings
    @property
    def path(self) -> Path:
        return self.data_dir / "history_auto.json"

    def settings(self) -> dict[str, Any]:
        try:
            s = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        return {**DEFAULTS, **{k: v for k, v in s.items() if k in DEFAULTS}}

    def save(self, **kw: Any) -> dict[str, Any]:
        s = self.settings()
        if "enabled" in kw:
            s["enabled"] = bool(kw["enabled"])
        if "days" in kw:
            s["days"] = max(1, min(int(kw["days"]), 1825))
        if "index_days" in kw:
            # ORACLE walk-forward needs long index history; index bars cost ~1 request per 90 days, option days ~45 per day.
            s["index_days"] = None if kw["index_days"] in (None, 0) else max(1, min(int(kw["index_days"]), 1825))
        if "backtest_days" in kw:
            s["backtest_days"] = bool(kw["backtest_days"])
        if "underlyings" in kw:
            us = [u.upper() for u in kw["underlyings"] if u.upper() in INDEX_SID]
            s["underlyings"] = us or DEFAULTS["underlyings"]
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(s, indent=1), encoding="utf-8")
        return s

    def csv_path(self, u: str) -> Path:
        return self.data_dir / "csv" / "history" / "rolling" / f"{u}_1min.csv"

    def status(self) -> dict[str, Any]:
        files = []
        for u in self.settings()["underlyings"]:
            p = self.csv_path(u)
            first, last, n = self._span(p)
            files.append({"underlying": u, "path": p.relative_to(self.data_dir / "csv").as_posix() if p.exists() else None, "rows": n,
                          "first": first, "last": last})
        return {**self.settings(), **self.state, "files": files,
                "rule": "Runs when the app starts and after each market close (15:45 IST). Fetches only what is missing; "
                        "never deletes older data."}

    # ---------------------------------------------------------------- loop
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="history-keeper")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        self._stop.wait(5)                          # let the app finish starting
        while not self._stop.is_set():
            try:
                if self.due():
                    self.run_once()
            except Exception as e:  # noqa: BLE001  the keeper must never stop the app
                self.state["last_result"] = f"failed: {type(e).__name__}: {e}"
            # Without a token, look again every 30 s so a token saved in the app is used at once.
            self._stop.wait(30 if self.state.get("last_result", "") and "waiting for the DhanHQ token" in self.state["last_result"] else CHECK_S)

    def target_day(self) -> date:
        """The newest day whose session is complete."""
        n = self.now()
        d = n.date()
        if not (is_trading_day(d) and (n.hour, n.minute) >= AFTER_CLOSE):
            d -= timedelta(days=1)
        while not is_trading_day(d):
            d -= timedelta(days=1)
        return d

    def due(self) -> bool:
        s = self.settings()
        if not s["enabled"]:
            return False
        return self.state.get("done_through") != self.target_day().isoformat()

    def run_once(self, force: bool = False) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "note": "Already updating."}
        try:
            s = self.settings()
            v = dc.read_env(self.env_path)
            if not v.get("DHAN_CLIENT_ID") or not v.get("DHAN_ACCESS_TOKEN"):
                self.state["last_result"] = "waiting for the DhanHQ token in Administration › DhanHQ"
                return {"ok": False, "note": self.state["last_result"]}
            self.state["running"] = True
            headers = {"Content-Type": "application/json", "Accept": "application/json",
                       "client-id": v["DHAN_CLIENT_ID"], "access-token": v["DHAN_ACCESS_TOKEN"]}
            end = self.target_day()
            start = end - timedelta(days=s["days"] - 1)
            # ORACLE 1M-60M heads need 30+ trading days of 1-minute index history before they forecast (7 Dec 2026:
            # with the 30-calendar-day default they never trained). Index bars are cheap (~1 request per 90 days).
            istart = end - timedelta(days=(s.get("index_days") or max(s["days"], INDEX_MIN_DAYS)) - 1)
            notes = []
            for u in s["underlyings"]:
                notes.append(self._update_csv(u, min(start, istart), end, headers))
            n = self.now()
            deferred = (s["backtest_days"] and not force and is_trading_day(n.date())
                        and (9, 0) <= (n.hour, n.minute) < AFTER_CLOSE)
            if deferred:
                # Building replay days takes ~45 DhanHQ requests per day and index; during market hours that
                # traffic would compete with live data, so it waits for the close (Update now still forces it).
                notes.append("backtest days: waiting for the market close at 15:45 IST (Update now starts them at once)")
            elif s["backtest_days"]:
                try:
                    j = self.start_days(s["underlyings"], start.isoformat(), end.isoformat())
                    todo = j.get("total", 0)
                    notes.append(f"backtest days: {todo} to build, {j.get('skipped_existing', 0)} already built")
                except ValueError as e:
                    notes.append(f"backtest days: {e}")
            bad = [n for n in notes if "DhanHQ HTTP" in n or "could not reach" in n]
            self.state.update(last_run=self.now().isoformat(timespec="seconds"),
                              last_result=("DhanHQ refused or could not be reached: " + " | ".join(bad)) if bad else "ok",
                              notes=notes)
            if not deferred and not bad:
                self.state["done_through"] = end.isoformat()
            if self.on_update:
                try:
                    self.on_update()
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": not bad, "notes": notes}
        finally:
            self.state["running"] = False
            self._lock.release()

    # ---------------------------------------------------------------- rolling CSV
    _SPAN: dict[tuple[str, float], tuple] = {}

    @classmethod
    def _span(cls, p: Path) -> tuple[str | None, str | None, int]:
        if not p.exists():
            return None, None, 0
        key = (str(p), p.stat().st_mtime)
        if key not in cls._SPAN:
            cls._SPAN[key] = cls._span_read(p)
        return cls._SPAN[key]

    @staticmethod
    def _span_read(p: Path) -> tuple[str | None, str | None, int]:
        first = last = None
        n = 0
        with open(p, encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                n += 1
                first = first or r["time_ist"]
                last = r["time_ist"]
        return first, last, n

    def _update_csv(self, u: str, start: date, end: date, headers: dict) -> str:
        p = self.csv_path(u)
        rows: dict[int, list] = {}
        if p.exists():
            with open(p, encoding="utf-8") as fh:
                rd = csv.reader(fh)
                next(rd, None)
                for r in rd:
                    if in_session(int(r[1])):          # also cleans files written before session trimming
                        rows[int(r[1])] = r
        per_day: dict[date, int] = {}
        for t in rows:
            d = datetime.fromtimestamp(t, IST).date()
            per_day[d] = per_day.get(d, 0) + 1
        have_days = {d for d, n in per_day.items() if n >= FULL_DAY_BARS}
        want = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        nodata_p = p.with_name(f"{u}_1min_nodata.json")      # past days DhanHQ returned no bars for (unlisted holidays)
        try:
            nodata = set(json.loads(nodata_p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            nodata = set()
        missing = [d for d in want if is_trading_day(d) and d not in have_days and d.isoformat() not in nodata]
        if not missing:
            return f"{u}: 1-minute file already has every day {start}–{end}"
        added, errs = 0, []
        miss = set(missing)
        asked: list[tuple[date, date]] = []
        for a, b in chunks(missing[0], missing[-1], MAX_INTRADAY_DAYS):
            if not any(a <= d <= b for d in miss):
                continue                                   # nothing missing in this stretch: no request
            self.sleep(PACE_S)
            body = {"securityId": INDEX_SID[u], "exchangeSegment": "IDX_I", "instrument": "INDEX", "interval": "1",
                    "oi": False, "fromDate": a.isoformat(), "toDate": (b + timedelta(days=1)).isoformat()}
            try:
                code, raw = self.post(f"{BASE}/intraday", json.dumps(body).encode(), headers, 30.0)
                j = json.loads(raw or b"{}")
            except Exception as e:  # noqa: BLE001
                errs.append(f"could not reach api.dhan.co ({type(e).__name__})")
                continue
            if code != 200:
                errs.append(f"DhanHQ HTTP {code} {j.get('errorMessage') or ''}".strip())
                continue
            for r in candle_rows(trim_block(j, last_day=b)[0]):
                if r[1] not in rows:
                    added += 1
                rows[r[1]] = r
            asked.append((a, b))
        got = {datetime.fromtimestamp(t, IST).date() for t in rows}
        old = end - timedelta(days=7)
        new_nodata = {d.isoformat() for d in missing if d not in got and d < old and any(a <= d <= b for a, b in asked)}
        if new_nodata - nodata:
            try:
                nodata_p.parent.mkdir(parents=True, exist_ok=True)
                nodata_p.write_text(json.dumps(sorted(nodata | new_nodata)), encoding="utf-8")
            except OSError:
                pass
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(CANDLE_COLS)
            for t in sorted(rows):
                w.writerow(rows[t])
        tmp.replace(p)
        return f"{u}: added {added} 1-minute rows for {len(missing)} missing days" + (f" ({'; '.join(errs)})" if errs else "")
