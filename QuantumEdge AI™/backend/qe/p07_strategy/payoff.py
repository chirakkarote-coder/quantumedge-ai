"""Payoff profile of an option structure (for display and explanation).

Two curves over a range of underlying prices:
  * at expiry: sum over legs of side x (intrinsic - entry price) x qty, minus costs;
  * now: the same with each leg re-priced by Black-76 at its own IV and the
    time left to expiry (labelled MODEL, not an executable price).
Entry prices are executable: BUY legs at the ask, SELL legs at the bid.
Paper trading only; this is a picture of the decision, not an order.
"""
from __future__ import annotations

from datetime import datetime, time
from typing import Any

from ..common.clock import IST, ms_to_ist
from ..p04_features import black76

EXPIRY_CLOSE = time(15, 30)
MIN_YEARS = 1 / (365 * 24 * 60)          # one minute


def years_to_expiry(expiry: str, now_ms: int) -> float:
    exp = datetime.combine(datetime.fromisoformat(expiry).date(), EXPIRY_CLOSE, tzinfo=IST)
    secs = (exp - ms_to_ist(now_ms)).total_seconds()
    return max(secs / (365 * 24 * 3600), MIN_YEARS)


def payoff_profile(legs: list[dict[str, Any]], qty: int, spot: float, now_ms: int,
                   costs: float = 0.0, width_pct: float = 3.0, n: int = 121,
                   marks: dict[str, float] | None = None, basis: float = 0.0) -> dict[str, Any]:
    """legs: side (BUY/SELL), kind (CE/PE), strike, expiry, entry, iv (percent), mid.

    basis = futures - index; options are priced off the forward. Each leg's model
    price is shifted so that at the current spot it equals the leg's mid quote.
    """
    if not legs or not spot or qty <= 0:
        return {}
    lo, hi = spot * (1 - width_pct / 100), spot * (1 + width_pct / 100)
    strikes = [float(l["strike"]) for l in legs]
    lo, hi = min(lo, min(strikes) * 0.995), max(hi, max(strikes) * 1.005)
    xs = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    T = years_to_expiry(legs[0]["expiry"], now_ms)
    offset = {}
    for i, l in enumerate(legs):
        if l.get("iv") and l.get("mid"):
            offset[i] = l["mid"] - black76.price(spot + basis, l["strike"], T, l["iv"] / 100, l["kind"])

    def value(S: float, at_expiry: bool) -> float | None:
        tot = 0.0
        for i, l in enumerate(legs):
            sign = 1 if l["side"] == "BUY" else -1
            if at_expiry:
                px = max(0.0, S - l["strike"]) if l["kind"] == "CE" else max(0.0, l["strike"] - S)
            else:
                if i not in offset:
                    return None
                px = max(0.0, black76.price(S + basis, l["strike"], T, l["iv"] / 100, l["kind"]) + offset[i])
            tot += sign * (px - l["entry"])
        return tot * qty - costs

    pts = []
    for S in xs:
        e, nw = value(S, True), value(S, False)
        pts.append({"S": round(S, 2), "expiry": round(e, 2),
                    "now": None if nw is None else round(nw, 2)})
    be = []
    for a, b in zip(pts, pts[1:]):
        if (a["expiry"] < 0) != (b["expiry"] < 0) and b["expiry"] != a["expiry"]:
            be.append(round(a["S"] + (b["S"] - a["S"]) * (-a["expiry"]) / (b["expiry"] - a["expiry"]), 2))
    ex = [p["expiry"] for p in pts]
    net_entry = sum((1 if l["side"] == "BUY" else -1) * l["entry"] for l in legs)
    longs_only = all(l["side"] == "BUY" for l in legs)
    return {
        "points": pts, "spot": spot, "breakevens": be,
        "max_profit_in_range": max(ex), "max_loss_in_range": min(ex),
        "max_loss": round(-(net_entry * qty + costs), 2) if net_entry > 0 else None,
        "max_profit": None if longs_only else round(max(ex), 2),
        "qty": qty, "costs": round(costs, 2), "years_to_expiry": T,
        "minutes_to_expiry": round(T * 365 * 24 * 60, 1),
        "net_premium_per_unit": round(net_entry, 2),
        "now_curve_label": "MODEL: Black-76 at leg IV, calibrated to the current mid",
        "basis": round(basis, 2),
        "marks": marks or {},
    }
