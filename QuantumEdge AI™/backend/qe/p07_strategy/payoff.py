"""Payoff profile of an option structure (for display and explanation).

Two curves over a range of underlying prices:
  * at expiry: sum over legs of side x (intrinsic - entry price) x qty, minus costs;
  * now: the same with each leg re-priced by Black-76 at its own IV and the
    time left to expiry (labelled MODEL, not an executable price).
Entry prices are executable: BUY legs at the ask, SELL legs at the bid.
Paper trading only; this is a picture of the decision, not an order.
"""
from __future__ import annotations

import math
from datetime import datetime, time
from typing import Any

from ..common.clock import IST, ms_to_ist
from ..p04_features import black76
from ..p04_features.black76 import _ncdf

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

    # Per-leg constants hoisted out of the 121-point loop (this runs for every candidate at every decision).
    # The arithmetic is the same as before, step for step, so every number is identical.
    sqT = math.sqrt(T)
    spec = []
    for i, l in enumerate(legs):
        sig = l["iv"] / 100 if i in offset else None
        v = sig * sqT if sig is not None else None
        spec.append((1 if l["side"] == "BUY" else -1, l["strike"], l["kind"] == "CE", l["entry"], sig, v, offset.get(i)))
    all_model = len(offset) == len(legs)

    def price_now(F: float, K: float, sig: float, v: float, ce: bool) -> float:
        # black76.price(F, K, T, sig, kind) with r = 0 (discount factor exp(-0 * T) = 1.0)
        if T <= 0 or sig <= 0:
            return max(0.0, F - K) if ce else max(0.0, K - F)
        d1 = (math.log(F / K) + 0.5 * v * v) / v
        d2 = d1 - v
        if ce:
            return 1.0 * (F * _ncdf(d1) - K * _ncdf(d2))
        return 1.0 * (K * _ncdf(-d2) - F * _ncdf(-d1))

    pts = []
    for S in xs:
        e = 0.0
        for sign, K, ce, entry, _s, _v, _o in spec:
            px = max(0.0, S - K) if ce else max(0.0, K - S)
            e += sign * (px - entry)
        e = e * qty - costs
        nw: float | None = None
        if all_model:
            tot = 0.0
            F = S + basis
            for sign, K, ce, entry, sig, v, off in spec:
                px = max(0.0, price_now(F, K, sig, v, ce) + off)
                tot += sign * (px - entry)
            nw = tot * qty - costs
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
