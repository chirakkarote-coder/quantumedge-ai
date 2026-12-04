"""NSE market status for the top panel: OPEN, PRE-OPEN or CLOSED, with the next open time.

Normal session 09:15 to 15:30 IST, pre-open 09:00 to 09:15, Monday to Friday, minus the
trading holidays in config/nse_holidays.yaml (from NSE's circular). For a year with no
holiday list loaded, only weekends are known and the status says so.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

IST = timezone(timedelta(hours=5, minutes=30))
PRE_OPEN, OPEN, CLOSE = time(9, 0), time(9, 15), time(15, 30)
HOLIDAY_FILE = Path(__file__).resolve().parents[2] / "config" / "nse_holidays.yaml"


@lru_cache(maxsize=4)
def _calendar(path: str, mtime: float) -> tuple[dict[str, str], set[int], dict[str, str]]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        data = {}
    hol = {str(k): str(v) for k, v in (data.get("holidays") or {}).items()}
    years = {int(k[:4]) for k in hol}
    return hol, years, {str(k): str(v) for k, v in (data.get("muhurat") or {}).items()}


def calendar(path: Path = HOLIDAY_FILE) -> tuple[dict[str, str], set[int], dict[str, str]]:
    try:
        m = path.stat().st_mtime
    except OSError:
        m = 0.0
    return _calendar(str(path), m)


def is_trading_day(d: date, path: Path = HOLIDAY_FILE) -> bool:
    hol, _, _ = calendar(path)
    return d.weekday() < 5 and d.isoformat() not in hol


def market_open(now: datetime | None = None, path: Path = HOLIDAY_FILE) -> bool:
    n = (now or datetime.now(IST)).astimezone(IST)
    return is_trading_day(n.date(), path) and OPEN <= n.time() < CLOSE


def next_open(now: datetime, path: Path = HOLIDAY_FILE) -> datetime:
    n = now.astimezone(IST)
    d = n.date() if n.time() < OPEN else n.date() + timedelta(days=1)
    for _ in range(30):
        if is_trading_day(d, path):
            return datetime.combine(d, OPEN, IST)
        d += timedelta(days=1)
    return datetime.combine(d, OPEN, IST)


def status(now: datetime | None = None, path: Path = HOLIDAY_FILE) -> dict[str, Any]:
    n = (now or datetime.now(IST)).astimezone(IST)
    hol, years, muhurat = calendar(path)
    day = n.date().isoformat()
    nxt = next_open(n, path)
    out: dict[str, Any] = {"now": n.isoformat(timespec="seconds"), "session": "09:15 to 15:30 IST",
                           "calendar_known": n.year in years, "holiday": None, "muhurat": muhurat.get(day)}
    if n.weekday() >= 5:
        out.update(state="CLOSED", reason="Weekend")
    elif day in hol:
        out.update(state="CLOSED", reason=f"NSE holiday: {hol[day]}", holiday=hol[day])
    elif n.time() < PRE_OPEN:
        out.update(state="CLOSED", reason="Before pre-open (09:00)")
    elif n.time() < OPEN:
        out.update(state="PRE-OPEN", reason="Pre-open order collection, 09:00 to 09:15")
    elif n.time() < CLOSE:
        out.update(state="OPEN", reason="Normal market", closes_at=datetime.combine(n.date(), CLOSE, IST).isoformat())
    else:
        out.update(state="CLOSED", reason="After the close (15:30)")
    if out["state"] != "OPEN":
        out["next_open"] = nxt.isoformat()
    if not out["calendar_known"]:
        out["note"] = f"No NSE holiday list for {n.year} is loaded (config/nse_holidays.yaml); only weekends are known."
    return out
