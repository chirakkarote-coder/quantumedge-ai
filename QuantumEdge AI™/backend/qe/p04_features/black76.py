"""Black-76 pricing and Greeks. Recomputed Greeks are labelled DERIVED (spec 3.4)."""
from __future__ import annotations

import math

SQRT2 = math.sqrt(2.0)


def _ncdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / SQRT2))


def _npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def price(F: float, K: float, T: float, sigma: float, kind: str, r: float = 0.0) -> float:
    if T <= 0 or sigma <= 0:
        return max(0.0, F - K) if kind == "CE" else max(0.0, K - F)
    v = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    d2 = d1 - v
    df = math.exp(-r * T)
    if kind == "CE":
        return df * (F * _ncdf(d1) - K * _ncdf(d2))
    return df * (K * _ncdf(-d2) - F * _ncdf(-d1))


def greeks(F: float, K: float, T: float, sigma: float, kind: str) -> dict[str, float]:
    """Delta, gamma, vega (per 1 vol point) and theta (per calendar day)."""
    if T <= 0 or sigma <= 0:
        itm = (F > K) if kind == "CE" else (F < K)
        return {"delta": (1.0 if itm else 0.0) * (1 if kind == "CE" else -1),
                "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    v = sigma * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * v * v) / v
    delta = _ncdf(d1) if kind == "CE" else _ncdf(d1) - 1.0
    gamma = _npdf(d1) / (F * v)
    vega = F * _npdf(d1) * math.sqrt(T) / 100.0
    theta = -(F * _npdf(d1) * sigma) / (2 * math.sqrt(T)) / 365.0
    return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega}


def implied_vol(px: float, F: float, K: float, T: float, kind: str) -> float | None:
    lo, hi = 1e-4, 5.0
    if px <= max(0.0, (F - K) if kind == "CE" else (K - F)) or T <= 0:
        return None
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if price(F, K, T, mid, kind) > px:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)
