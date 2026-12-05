"""Cross-asset correlation of daily returns, NIFTY 50 vs global instruments (display only).

Both sides come from Yahoo's daily chart endpoint (approved context source, 4 Dec 2026).
Returns are log returns of daily closes, each dated in its own exchange's local calendar.

  same day : NIFTY return on date d paired with the other's return on the same date d.
  lead     : NIFTY return on date d paired with the other's return on its last trading
             day BEFORE d. Because US markets close after India, "lead" is the question
             "did yesterday's US move line up with today's NIFTY move?".

Pearson correlation over the last CORR_DAYS pairs; below MIN_PAIRS it is NOT COMPUTED.
A correlation describes co-movement over the window, not cause, and it changes over time.
"""
from __future__ import annotations

import json
import math
import urllib.parse
from datetime import datetime, timezone
from typing import Any

MIN_PAIRS = 30


def daily_url(symbol: str) -> str:
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=6mo&interval=1d"


def parse_daily(raw: bytes) -> dict[str, float]:
    """{local date: close} from Yahoo's daily chart JSON (dates in the exchange's own time zone)."""
    j = json.loads(raw)
    res = ((j.get("chart") or {}).get("result") or [None])[0]
    if not res:
        raise ValueError("no result")
    off = int((res.get("meta") or {}).get("gmtoffset") or 0)
    ts = res.get("timestamp") or []
    closes = (((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or [])
    out: dict[str, float] = {}
    for t, c in zip(ts, closes):
        if c is None or c <= 0:
            continue
        out[datetime.fromtimestamp(int(t) + off, timezone.utc).date().isoformat()] = float(c)
    return out


def returns(closes: dict[str, float]) -> dict[str, float]:
    ds = sorted(closes)
    return {d: math.log(closes[d] / closes[p]) for p, d in zip(ds, ds[1:])}


def pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def bucket(r: float | None) -> str:
    if r is None:
        return "NOT COMPUTED"
    return ("Strong positive" if r >= 0.6 else "Positive" if r >= 0.3 else "Neutral" if r > -0.3
            else "Negative" if r > -0.6 else "Strong negative")


def pair(base: dict[str, float], other: dict[str, float], days: int, lead: bool) -> dict[str, Any]:
    od = sorted(other)
    xs: list[float] = []
    ys: list[float] = []
    dates: list[str] = []
    import bisect
    for d in sorted(base):
        if lead:
            i = bisect.bisect_left(od, d) - 1
            if i < 0:
                continue
            k = od[i]
        else:
            if d not in other:
                continue
            k = d
        xs.append(base[d])
        ys.append(other[k])
        dates.append(d)
    xs, ys, dates = xs[-days:], ys[-days:], dates[-days:]
    r = pearson(xs, ys) if len(xs) >= MIN_PAIRS else None
    return {"r": None if r is None else round(r, 2), "pairs": len(xs), "bucket": bucket(r),
            "from": dates[0] if dates else None, "to": dates[-1] if dates else None}
