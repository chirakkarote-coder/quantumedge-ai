"""Indicator registry: pure functions with fixed formula versions (spec 3.4).

Every function returns a list aligned to the input, with None while warming
up. Missing outputs stay None and never become zero.
"""
from __future__ import annotations

import math
from typing import Sequence

Num = float | None
FORMULA_VERSIONS = {
    "ema": "1.0", "sma": "1.0", "rsi": "1.0-wilder", "macd": "1.0", "roc": "1.0",
    "atr": "1.0-wilder", "adx": "1.0-wilder", "bollinger": "1.0", "vwap": "1.0",
    "supertrend": "1.0", "chop": "1.0", "efficiency_ratio": "1.0", "obv": "1.0",
}


def sma(x: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(x)
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(x: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(x)
    if len(x) < n:
        return out
    k = 2 / (n + 1)
    e = sum(x[:n]) / n
    out[n - 1] = e
    for i in range(n, len(x)):
        e = x[i] * k + e * (1 - k)
        out[i] = e
    return out


def _wilder(x: Sequence[float], n: int) -> list[Num]:
    out: list[Num] = [None] * len(x)
    if len(x) < n:
        return out
    a = sum(x[:n]) / n
    out[n - 1] = a
    for i in range(n, len(x)):
        a = (a * (n - 1) + x[i]) / n
        out[i] = a
    return out


def rsi(close: Sequence[float], n: int = 14) -> list[Num]:
    out: list[Num] = [None] * len(close)
    if len(close) <= n:
        return out
    gains = [max(0.0, close[i] - close[i - 1]) for i in range(1, len(close))]
    losses = [max(0.0, close[i - 1] - close[i]) for i in range(1, len(close))]
    ag, al = _wilder(gains, n), _wilder(losses, n)
    for i in range(len(gains)):
        if ag[i] is None:
            continue
        out[i + 1] = 100.0 if al[i] == 0 else 100 - 100 / (1 + ag[i] / al[i])
    return out


def macd(close: Sequence[float], fast=12, slow=26, signal=9):
    ef, es = ema(close, fast), ema(close, slow)
    line = [None if a is None or b is None else a - b for a, b in zip(ef, es)]
    start = next((i for i, v in enumerate(line) if v is not None), None)
    sig: list[Num] = [None] * len(close)
    if start is not None:
        s = ema([v for v in line[start:]], signal)  # type: ignore[arg-type]
        sig[start:] = s
    hist = [None if a is None or b is None else a - b for a, b in zip(line, sig)]
    return line, sig, hist


def roc(close: Sequence[float], n: int = 10) -> list[Num]:
    return [None if i < n else (close[i] / close[i - n] - 1) * 100 for i in range(len(close))]


def true_range(high, low, close) -> list[float]:
    tr = []
    for i in range(len(close)):
        if i == 0:
            tr.append(high[i] - low[i])
        else:
            tr.append(max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])))
    return tr


def atr(high, low, close, n: int = 14) -> list[Num]:
    return _wilder(true_range(high, low, close), n)


def adx(high, low, close, n: int = 14):
    L = len(close)
    plus_dm, minus_dm = [0.0], [0.0]
    for i in range(1, L):
        up, dn = high[i] - high[i - 1], low[i - 1] - low[i]
        plus_dm.append(up if up > dn and up > 0 else 0.0)
        minus_dm.append(dn if dn > up and dn > 0 else 0.0)
    tr = _wilder(true_range(high, low, close), n)
    pdm, mdm = _wilder(plus_dm, n), _wilder(minus_dm, n)
    di_p: list[Num] = [None] * L
    di_m: list[Num] = [None] * L
    dx: list[float] = []
    dx_idx: list[int] = []
    for i in range(L):
        if tr[i] and pdm[i] is not None and mdm[i] is not None:
            di_p[i] = 100 * pdm[i] / tr[i]
            di_m[i] = 100 * mdm[i] / tr[i]
            s = di_p[i] + di_m[i]
            dx.append(0.0 if s == 0 else 100 * abs(di_p[i] - di_m[i]) / s)
            dx_idx.append(i)
    adx_out: list[Num] = [None] * L
    sm = _wilder(dx, n)
    for j, i in enumerate(dx_idx):
        adx_out[i] = sm[j]
    return adx_out, di_p, di_m


def bollinger(close: Sequence[float], n: int = 20, k: float = 2.0):
    mid = sma(close, n)
    up: list[Num] = [None] * len(close)
    lo: list[Num] = [None] * len(close)
    bw: list[Num] = [None] * len(close)
    for i in range(n - 1, len(close)):
        w = close[i - n + 1: i + 1]
        m = mid[i]
        sd = math.sqrt(sum((v - m) ** 2 for v in w) / n)
        up[i], lo[i] = m + k * sd, m - k * sd
        bw[i] = (up[i] - lo[i]) / m if m else None
    return mid, up, lo, bw


def vwap(high, low, close, volume) -> list[Num]:
    out: list[Num] = []
    pv = vv = 0.0
    for h, l, c, v in zip(high, low, close, volume):
        if v is None:
            out.append(out[-1] if out else None)
            continue
        pv += (h + l + c) / 3 * v
        vv += v
        out.append(pv / vv if vv > 0 else None)
    return out


def supertrend(high, low, close, n: int = 10, mult: float = 3.0) -> list[int | None]:
    a = atr(high, low, close, n)
    out: list[int | None] = [None] * len(close)
    fu = fl = None
    trend = 1
    for i in range(len(close)):
        if a[i] is None:
            continue
        hl2 = (high[i] + low[i]) / 2
        bu, bl = hl2 + mult * a[i], hl2 - mult * a[i]
        fu = bu if fu is None or bu < fu or close[i - 1] > fu else fu
        fl = bl if fl is None or bl > fl or close[i - 1] < fl else fl
        if close[i] > fu:
            trend = 1
        elif close[i] < fl:
            trend = -1
        out[i] = trend
    return out


def chop(high, low, close, n: int = 14) -> list[Num]:
    tr = true_range(high, low, close)
    out: list[Num] = [None] * len(close)
    for i in range(n - 1, len(close)):
        rng = max(high[i - n + 1: i + 1]) - min(low[i - n + 1: i + 1])
        s = sum(tr[i - n + 1: i + 1])
        out[i] = 100 * math.log10(s / rng) / math.log10(n) if rng > 0 else None
    return out


def efficiency_ratio(close: Sequence[float], n: int = 10) -> list[Num]:
    out: list[Num] = [None] * len(close)
    for i in range(n, len(close)):
        noise = sum(abs(close[j] - close[j - 1]) for j in range(i - n + 1, i + 1))
        out[i] = abs(close[i] - close[i - n]) / noise if noise > 0 else 0.0
    return out


def obv(close: Sequence[float], volume: Sequence[float]) -> list[float]:
    out = [0.0]
    for i in range(1, len(close)):
        d = close[i] - close[i - 1]
        out.append(out[-1] + (volume[i] if d > 0 else -volume[i] if d < 0 else 0))
    return out


def percentile_rank(values: Sequence[float], v: float) -> float | None:
    vals = [x for x in values if x is not None]
    if not vals:
        return None
    return 100.0 * sum(1 for x in vals if x <= v) / len(vals)
