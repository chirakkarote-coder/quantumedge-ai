"""Daily ATM implied volatility per index, kept for IV Rank and IV Percentile (display only).

One row per trading day and index in data/iv_history/<INDEX>.csv: the last REAL option chain seen that day
(nearest expiry), ATM IV = average of the ATM call and put IV as DhanHQ reports it. Rows come from chains the
app processes, from recorded DhanHQ sessions (scanned once at start) and from DhanHQ option chain fetches.
Synthetic chains are never stored.

IV Rank    = 100 x (current − min) / (max − min) over the lookback.
IV Pctile  = share of stored days whose ATM IV is below the current value.
Lookback   = the last 252 stored days (about 52 weeks) when available, otherwise every stored day; the number
             of days used is always shown. Below MIN_DAYS it is NOT COMPUTED. India VIX is never substituted.
Tenor      = nearest expiry each day; days to expiry differ between rows (disclosed, not normalised).
"""
from __future__ import annotations

import csv
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))
MIN_DAYS = 20
LOOKBACK = 252
COLS = ["date", "atm_iv", "expiry", "days_to_expiry", "captured_ist", "source"]


class IvHistory:
    def __init__(self, data_dir: Path) -> None:
        self.dir = Path(data_dir) / "iv_history"
        self.lock = threading.Lock()
        self.rows: dict[str, dict[str, dict]] = {}

    def _load(self, u: str) -> dict[str, dict]:
        if u not in self.rows:
            out: dict[str, dict] = {}
            p = self.dir / f"{u}.csv"
            try:
                with open(p, newline="", encoding="utf-8") as f:
                    for r in csv.DictReader(f):
                        try:
                            r["atm_iv"] = float(r["atm_iv"])
                            out[r["date"]] = r
                        except (KeyError, ValueError):
                            continue
            except OSError:
                pass
            self.rows[u] = out
        return self.rows[u]

    def record(self, u: str, ts_ms: int, atm_iv: float | None, expiry: str, source: str) -> None:
        if not atm_iv or atm_iv <= 0:
            return
        d = datetime.fromtimestamp(ts_ms / 1000, IST)
        try:
            dte = (datetime.fromisoformat(expiry[:10]).date() - d.date()).days
        except ValueError:
            dte = ""
        row = {"date": d.date().isoformat(), "atm_iv": round(float(atm_iv), 3), "expiry": expiry, "days_to_expiry": dte,
               "captured_ist": d.strftime("%Y-%m-%d %H:%M:%S"), "source": source}
        with self.lock:
            rows = self._load(u)
            cur = rows.get(row["date"])
            if cur and cur.get("captured_ist", "") > row["captured_ist"]:
                return
            rows[row["date"]] = row
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = self.dir / f"{u}.csv.tmp"
                with open(tmp, "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=COLS)
                    w.writeheader()
                    for k in sorted(rows):
                        w.writerow({c: rows[k].get(c, "") for c in COLS})
                tmp.replace(self.dir / f"{u}.csv")
            except OSError:
                pass

    def rank(self, u: str, current: float | None) -> dict[str, Any]:
        with self.lock:
            rows = sorted(self._load(u).values(), key=lambda r: r["date"])
        hist = rows[-LOOKBACK:]
        n = len(hist)
        base = {"days": n, "min_days": MIN_DAYS, "lookback": f"last {n} stored trading days" + (" (52 weeks)" if n >= LOOKBACK else ""),
                "first": hist[0]["date"] if hist else None, "last": hist[-1]["date"] if hist else None,
                "method": "ATM IV (average of ATM call and put IV), nearest expiry each day; tenor not normalised"}
        if current is None:
            return {**base, "status": "NOT COMPUTED", "why": "No current ATM IV"}
        if n < MIN_DAYS:
            return {**base, "status": "NOT COMPUTED",
                    "why": f"Historical IV series required: {n} of {MIN_DAYS} days stored so far"}
        ivs = [r["atm_iv"] for r in hist]
        lo, hi = min(ivs), max(ivs)
        rank = 100 * (current - lo) / (hi - lo) if hi > lo else None
        pct = 100 * sum(1 for v in ivs if v < current) / n
        return {**base, "status": "DERIVED", "iv_rank": None if rank is None else round(max(0, min(100, rank)), 1),
                "iv_percentile": round(pct, 1), "min": lo, "max": hi, "current": current}
