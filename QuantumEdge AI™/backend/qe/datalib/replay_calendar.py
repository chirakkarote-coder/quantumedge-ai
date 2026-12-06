"""Replay calendar: for any month, which days can be replayed and from what data.

Statuses, best first:
  RECORDED      a closed DhanHQ recording of the day (ticks, chain, real bid/ask, depth, OI, IV).
  OPTIONS       a DhanHQ history day on disk for at least one index (index + futures + ATM±10 option
                1-minute candles; bid/ask MODELLED, Greeks MODELLED from IV).
  INDEX         only the 1-minute index history is on disk (index prices; no options, so no trades).
  FETCHABLE     a past trading day inside DhanHQ's 5-year history window: the Replay page can fetch it.
  TOO_OLD       a trading day older than DhanHQ's 5 years of minute data.
  WEEKEND / HOLIDAY / TODAY / FUTURE   nothing to replay.

Fidelity shown on every replayed day: RECORDED, or HISTORICAL-RECONSTRUCTED for everything rebuilt from
DhanHQ history. Nothing here fetches or invents data; it only reads what is on disk and the NSE calendar.
"""
from __future__ import annotations

import calendar as cal
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import index_day
from .market_hours import calendar as nse_calendar

LOOKBACK_DAYS = 5 * 365          # DhanHQ: "last 5 years" of minute data (intraday and expired options)
MIN_INDEX_BARS = 300             # a near-complete day (375 one-minute bars in 09:15–15:30)

FIDELITY_RECORDED = "RECORDED"
FIDELITY_HIST = "HISTORICAL-RECONSTRUCTED"

SOURCES = [
    {"source": "DhanHQ live recording (run.bat option 2 / auto-recorder)", "fidelity": FIDELITY_RECORDED,
     "how_far_back": "Only days you recorded",
     "has": "Ticks, option chain, real bid/ask and depth, OI, IV, DhanHQ Greeks, futures",
     "missing": "Nothing for the recorded hours (gaps at the start or end are filled from the index history)"},
    {"source": "DhanHQ historical: index 1-minute candles (/v2/charts/intraday)", "fidelity": FIDELITY_HIST,
     "how_far_back": "5 years", "has": "NIFTY and BANK NIFTY open, high, low, close per minute",
     "missing": "Ticks inside the minute (path assumed O, low/high, high/low, C)"},
    {"source": "DhanHQ historical: expired options (/v2/charts/rollingoption)", "fidelity": FIDELITY_HIST,
     "how_far_back": "5 years", "has": "ATM ±10 strikes, calls and puts: OHLC, volume, OI, IV, spot (NIFTY weekly, BANK NIFTY monthly)",
     "missing": "Bid/ask and depth (MODELLED spread), Greeks (MODELLED from IV, Black-76)"},
    {"source": "DhanHQ historical: futures 1-minute (/v2/charts/intraday)", "fidelity": FIDELITY_HIST,
     "how_far_back": "Only contracts still listed (about 2 to 3 months)", "has": "Volume and OI",
     "missing": "Expired futures intraday is not offered by DhanHQ: older days have no participation data, so the strategy gate blocks trades"},
]


def fidelity_of(day_source: str | None) -> str:
    return FIDELITY_RECORDED if day_source == "RECORDED" else FIDELITY_HIST


def day_status(data_dir: Path, d: date, today: date, recorded: dict[str, str],
               hist: dict[str, dict[str, Path]] | None = None, bars: dict[str, dict[str, int]] | None = None) -> dict[str, Any]:
    hol, years, muhurat = nse_calendar()
    hist = index_day.hist_days(data_dir) if hist is None else hist
    if bars is None:
        bars = {u: index_day._day_counts(index_day.rolling_path(data_dir, u)) for u in index_day.UNDERLYINGS}
    k = d.isoformat()
    out: dict[str, Any] = {"day": k, "weekday": d.strftime("%a"), "holiday_list_known": d.year in years}
    if d.weekday() >= 5:
        out["status"] = "WEEKEND"
    elif k in hol:
        out.update(status="HOLIDAY", holiday=hol[k])
    elif d > today:
        out["status"] = "FUTURE"
    elif d == today and k not in recorded:
        out["status"] = "TODAY"
    elif k in recorded:
        out.update(status="RECORDED", session=recorded[k])
    elif hist.get(k):
        out.update(status="OPTIONS", options=sorted(hist[k]))
    elif any(bars[u].get(k, 0) >= MIN_INDEX_BARS for u in bars):
        out["status"] = "INDEX"
    elif d < today - timedelta(days=LOOKBACK_DAYS):
        out["status"] = "TOO_OLD"
    else:
        out["status"] = "FETCHABLE"
    if out["status"] in ("RECORDED", "OPTIONS", "INDEX", "FETCHABLE"):
        out["index_bars"] = {u: bars[u].get(k, 0) for u in bars}
        out["options"] = sorted(hist.get(k, {}))
        out["fidelity"] = FIDELITY_RECORDED if out["status"] == "RECORDED" else FIDELITY_HIST
    if k in muhurat:
        out["muhurat"] = muhurat[k]
    return out


def month(data_dir: Path, ym: str, today: date, recorded: dict[str, str]) -> dict[str, Any]:
    y, m = (int(x) for x in ym.split("-")[:2])
    if not 1 <= m <= 12:
        raise ValueError("month must be YYYY-MM")
    hist = index_day.hist_days(data_dir)
    bars = {u: index_day._day_counts(index_day.rolling_path(data_dir, u)) for u in index_day.UNDERLYINGS}
    days = [day_status(data_dir, date(y, m, i), today, recorded, hist, bars) for i in range(1, cal.monthrange(y, m)[1] + 1)]
    _, years, _ = nse_calendar()
    return {"month": f"{y:04d}-{m:02d}", "days": days, "holiday_list_known": y in years,
            "earliest": (today - timedelta(days=LOOKBACK_DAYS)).isoformat(),
            "counts": {s: sum(1 for x in days if x["status"] == s) for s in
                       ("RECORDED", "OPTIONS", "INDEX", "FETCHABLE", "HOLIDAY", "WEEKEND", "TOO_OLD")}}
