"""Pure functions for the Indicator Studio. Inputs are closed 5-minute bars of one
session; outputs are plain lists and dicts for the browser. Research only."""
from __future__ import annotations

import math
from statistics import median
from typing import Any, Sequence

from ..p04_features import indicators as ind
from ..p04_features.structure import analyse, fractal_swings

Num = float | None
STUDY_VERSION = "studies-1.0.0"


def _r(xs: Sequence[Num], d: int = 3) -> list[Num]:
    return [None if v is None else round(v, d) for v in xs]


# ---- Ichimoku -----------------------------------------------------------------
def _mid(h, l, i: int, n: int) -> Num:
    if i < n - 1:
        return None
    return (max(h[i - n + 1: i + 1]) + min(l[i - n + 1: i + 1])) / 2


def ichimoku(h, l, c, conv: int = 9, base: int = 26, span_b: int = 52, shift: int = 26) -> dict[str, list[Num]]:
    """Classic Ichimoku Kinko Hyo. Spans A and B are plotted `shift` bars ahead, so
    they are returned with len(c) + shift points; chikou is the close shifted back."""
    n = len(c)
    tenkan = [_mid(h, l, i, conv) for i in range(n)]
    kijun = [_mid(h, l, i, base) for i in range(n)]
    a_raw = [None if tenkan[i] is None or kijun[i] is None else (tenkan[i] + kijun[i]) / 2 for i in range(n)]
    b_raw = [_mid(h, l, i, span_b) for i in range(n)]
    span_a: list[Num] = [None] * (n + shift)
    span_b_out: list[Num] = [None] * (n + shift)
    for i in range(n):
        span_a[i + shift] = a_raw[i]
        span_b_out[i + shift] = b_raw[i]
    chikou: list[Num] = [None] * n
    for i in range(shift, n):
        chikou[i - shift] = c[i]
    return {"tenkan": tenkan, "kijun": kijun, "span_a": span_a, "span_b": span_b_out, "chikou": chikou}


# ---- Candlestick patterns --------------------------------------------------------
def candle_patterns(o, h, l, c) -> list[dict[str, Any]]:
    """Textbook single, double and triple candle patterns. The prior-trend test is the
    slope of the five closes before the pattern. Shape rules only: not signals."""
    out: list[dict[str, Any]] = []
    n = len(c)

    def body(i): return abs(c[i] - o[i])
    def rng(i): return max(h[i] - l[i], 1e-9)
    def up(i): return c[i] > o[i]
    def dn(i): return c[i] < o[i]
    def upper(i): return h[i] - max(o[i], c[i])
    def lower(i): return min(o[i], c[i]) - l[i]

    def trend(i):
        if i < 5:
            return 0
        d = c[i - 1] - c[i - 5]
        return 1 if d > 0 else -1 if d < 0 else 0

    def add(i, name, bias, desc):
        out.append({"i": i, "name": name, "bias": bias, "desc": desc})

    avg_body = [None] * n
    for i in range(n):
        w = [body(j) for j in range(max(0, i - 10), i)]
        avg_body[i] = (sum(w) / len(w)) if w else None

    for i in range(n):
        b, r, t = body(i), rng(i), trend(i)
        if b <= 0.1 * r:
            add(i, "Doji", "neutral", "Open and close almost equal: indecision.")
        elif lower(i) >= 2 * b and upper(i) <= 0.3 * b:
            if t < 0:
                add(i, "Hammer", "bullish", "Long lower shadow after a decline.")
            elif t > 0:
                add(i, "Hanging man", "bearish", "Long lower shadow after a rise.")
        elif upper(i) >= 2 * b and lower(i) <= 0.3 * b:
            if t > 0:
                add(i, "Shooting star", "bearish", "Long upper shadow after a rise.")
            elif t < 0:
                add(i, "Inverted hammer", "bullish", "Long upper shadow after a decline.")
        elif b >= 0.9 * r and avg_body[i] and b >= 1.5 * avg_body[i]:
            add(i, "Bullish marubozu" if up(i) else "Bearish marubozu", "bullish" if up(i) else "bearish",
                "Large body with almost no shadows.")
        if i >= 1:
            p = i - 1
            if dn(p) and up(i) and o[i] <= c[p] and c[i] >= o[p] and b > body(p):
                add(i, "Bullish engulfing", "bullish", "Up body covers the previous down body.")
            elif up(p) and dn(i) and o[i] >= c[p] and c[i] <= o[p] and b > body(p):
                add(i, "Bearish engulfing", "bearish", "Down body covers the previous up body.")
            elif dn(p) and up(i) and body(p) > 0 and max(o[i], c[i]) < max(o[p], c[p]) and min(o[i], c[i]) > min(o[p], c[p]) and b < 0.5 * body(p):
                add(i, "Bullish harami", "bullish", "Small up body inside the previous down body.")
            elif up(p) and dn(i) and body(p) > 0 and max(o[i], c[i]) < max(o[p], c[p]) and min(o[i], c[i]) > min(o[p], c[p]) and b < 0.5 * body(p):
                add(i, "Bearish harami", "bearish", "Small down body inside the previous up body.")
        if i >= 2:
            a, m = i - 2, i - 1
            small_mid = body(m) <= 0.3 * max(body(a), 1e-9)
            if dn(a) and small_mid and up(i) and c[i] > (o[a] + c[a]) / 2:
                add(i, "Morning star", "bullish", "Down candle, small candle, then an up close past the first body's midpoint.")
            elif up(a) and small_mid and dn(i) and c[i] < (o[a] + c[a]) / 2:
                add(i, "Evening star", "bearish", "Up candle, small candle, then a down close past the first body's midpoint.")
            elif all(up(j) for j in (a, m, i)) and c[a] < c[m] < c[i] and all(body(j) >= 0.6 * rng(j) for j in (a, m, i)):
                add(i, "Three white soldiers", "bullish", "Three strong up candles with higher closes.")
            elif all(dn(j) for j in (a, m, i)) and c[a] > c[m] > c[i] and all(body(j) >= 0.6 * rng(j) for j in (a, m, i)):
                add(i, "Three black crows", "bearish", "Three strong down candles with lower closes.")
    return out


# ---- Swings, Fibonacci, Gann, Elliott ----------------------------------------------
def zigzag(swings) -> list[dict[str, Any]]:
    """Alternating highs and lows: consecutive swings of one kind keep the extreme."""
    out: list[dict[str, Any]] = []
    for s in swings:
        if out and out[-1]["kind"] == s.kind:
            if (s.kind == "H" and s.price > out[-1]["price"]) or (s.kind == "L" and s.price < out[-1]["price"]):
                out[-1] = {"i": s.idx, "price": s.price, "kind": s.kind}
            continue
        out.append({"i": s.idx, "price": s.price, "kind": s.kind})
    return out


FIB_RETRACE = [0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0]
FIB_EXT = [1.272, 1.618, 2.0]


def fibonacci(piv: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Retracement and extension levels of the last completed swing leg."""
    if len(piv) < 2:
        return None
    a, b = piv[-2], piv[-1]
    leg = b["price"] - a["price"]
    direction = "up" if leg > 0 else "down"
    levels = [{"ratio": r, "kind": "retracement", "price": round(b["price"] - leg * r, 2)} for r in FIB_RETRACE]
    levels += [{"ratio": r, "kind": "extension", "price": round(a["price"] + leg * r, 2)} for r in FIB_EXT]
    return {"from": a, "to": b, "direction": direction, "levels": levels,
            "method": "Last completed swing leg (fractal swings, 2 bars each side, at least 0.5 ATR apart)."}


GANN_ANGLES = [(1, 4), (1, 3), (1, 2), (1, 1), (2, 1), (3, 1), (4, 1)]


def gann(piv: list[dict[str, Any]], h, l, c) -> dict[str, Any] | None:
    """Gann fan from the last swing pivot, and Square of 9 levels around the last close.
    The price-per-bar scale is the median true range of the session (an assumption:
    Gann gave no rule for intraday index charts)."""
    if not piv or len(c) < 3:
        return None
    tr = ind.true_range(h, l, c)
    scale = median(tr[1:]) if len(tr) > 1 else None
    if not scale:
        return None
    p = piv[-1]
    sign = 1 if p["kind"] == "L" else -1
    n = len(c)
    fan = []
    for pr, tm in GANN_ANGLES:
        rate = scale * pr / tm
        fan.append({"label": f"{pr}x{tm}", "points": [{"i": i, "price": round(p["price"] + sign * rate * (i - p["i"]), 2)}
                                                       for i in range(p["i"], n)]})
    root = math.sqrt(c[-1])
    sq9 = [{"deg": 45 * k, "price": round((root + 0.25 * k) ** 2, 2)} for k in range(-2, 3) if k != 0]
    return {"pivot": p, "scale_per_bar": round(scale, 2), "fan": fan, "square_of_9": sq9,
            "method": "Fan from the last swing pivot; 1x1 = one median true range per 5-minute bar. "
                      "Square of 9: (sqrt(last close) ± 0.25 per 45°)². Subjective and not validated."}


def elliott(piv: list[dict[str, Any]]) -> dict[str, Any]:
    """Checks the three hard impulse rules on the last five-wave zigzag, else looks for an
    A-B-C correction. A candidate count is not a forecast."""
    base = {"status": "NO VALID COUNT", "pattern": None, "waves": [], "rules": [],
            "method": "Zigzag of fractal swings. Impulse rules: wave 2 never retraces past the start of wave 1; "
                      "wave 3 is never the shortest of 1, 3 and 5; wave 4 does not overlap wave 1. "
                      "Counts are subjective and are re-drawn as new swings form."}
    if len(piv) >= 6:
        w = piv[-6:]
        up = w[0]["kind"] == "L"
        s = 1 if up else -1
        p = [x["price"] for x in w]
        l1, l3, l5 = abs(p[1] - p[0]), abs(p[3] - p[2]), abs(p[5] - p[4])
        rules = [
            {"rule": "Wave 2 stays beyond the start of wave 1", "pass": s * (p[2] - p[0]) > 0},
            {"rule": "Wave 3 is not the shortest of waves 1, 3 and 5", "pass": l3 >= min(l1, l5)},
            {"rule": "Wave 4 does not overlap wave 1", "pass": s * (p[4] - p[1]) > 0},
        ]
        if all(r["pass"] for r in rules):
            return {**base, "status": "CANDIDATE (rules met, unconfirmed)", "pattern": f"{'Up' if up else 'Down'} impulse 1-2-3-4-5",
                    "waves": [{"label": lab, **x} for lab, x in zip(["0", "1", "2", "3", "4", "5"], w)], "rules": rules}
        base["rules"] = rules
    if len(piv) >= 4:
        w = piv[-4:]
        p = [x["price"] for x in w]
        a, b = p[1] - p[0], p[2] - p[1]
        if a and b and (a > 0) != (b > 0) and abs(b) < abs(a) and (p[3] - p[2]) * a > 0:
            rules = [{"rule": "B retraces less than all of A", "pass": True},
                     {"rule": "C moves in the direction of A", "pass": True}]
            return {**base, "status": "CANDIDATE (rules met, unconfirmed)", "pattern": "A-B-C correction",
                    "waves": [{"label": lab, **x} for lab, x in zip(["0", "A", "B", "C"], w)], "rules": base["rules"] + rules}
    return base


# ---- Everything for one underlying -----------------------------------------------
def build(bars, fut_bars: dict[int, Any], tf: int) -> dict[str, Any]:
    t = [b.start_ms for b in bars]
    if not t:
        return {"t": [], "decision_use": False}
    o, h, l, c = [b.open for b in bars], [b.high for b in bars], [b.low for b in bars], [b.close for b in bars]
    vol = [(fut_bars[x].volume or 0) if x in fut_bars else 0 for x in t]
    foi = [fut_bars[x].oi if x in fut_bars else None for x in t]
    fcl = [fut_bars[x].close if x in fut_bars else None for x in t]
    atr_v = ind.atr(h, l, c)
    macd_l, macd_s, macd_h = ind.macd(c)
    adx_v, dip, dim = ind.adx(h, l, c)
    bb_mid, bb_up, bb_lo, bw = ind.bollinger(c)
    ema20, ema50 = ind.ema(c, 20), ind.ema(c, 50)
    vw = ind.vwap(h, l, c, vol) if any(vol) else [None] * len(t)
    avg_vol = [None if i < 3 or not any(vol[:i]) else vol[i] / (sum(vol[:i]) / i) for i in range(len(t))]
    orh, orl = (max(h[:3]), min(l[:3])) if len(t) >= 3 else (None, None)
    st = analyse(h, l, c, atr_v, vw[-1], orh, orl)
    piv = zigzag(fractal_swings(h, l, atr_v))
    ich = ichimoku(h, l, c)
    step = tf * 60_000
    t_ext = t + [t[-1] + step * k for k in range(1, 27)]
    series = {
        # trend
        "ema20": ema20, "ema50": ema50, "sma20": bb_mid, "vwap": vw, "supertrend_dir": ind.supertrend(h, l, c),
        "adx": adx_v, "di_plus": dip, "di_minus": dim,
        # momentum
        "rsi": ind.rsi(c), "macd": macd_l, "macd_signal": macd_s, "macd_hist": macd_h, "roc": ind.roc(c),
        # volatility
        "atr": atr_v, "atr_pct": [None if a is None else 100 * a / c[i] for i, a in enumerate(atr_v)],
        "bb_up": bb_up, "bb_mid": bb_mid, "bb_lo": bb_lo, "bandwidth": bw, "chop": ind.chop(h, l, c),
        "er": ind.efficiency_ratio(c),
        # participation
        "volume": vol, "obv": ind.obv(c, vol) if any(vol) else [None] * len(t), "rvol": avg_vol, "fut_oi": foi,
        "basis": [None if f is None else f - c[i] for i, f in enumerate(fcl)],
    }
    out = {
        "t": t, "t_ext": t_ext, "tf": tf, "open": o, "high": h, "low": l, "close": c,
        "series": {k: _r(v) for k, v in series.items()},
        "ichimoku": {k: _r(v) for k, v in ich.items()},
        "structure": {"swings": piv, "zones": [{**z, "price": round(z["price"], 2)} for z in st.zones],
                      "orh": orh, "orl": orl, "trend": st.trend, "sequence": st.sequence, "event": st.event},
        "patterns": candle_patterns(o, h, l, c),
        "fibonacci": fibonacci(piv), "gann": gann(piv, h, l, c), "elliott": elliott(piv),
        "version": STUDY_VERSION, "decision_use": False,
        "rule": "RESEARCH ONLY: never used by the regime, strategy, risk or supervisor services.",
    }
    from .commentary import build_commentary
    out["commentary"] = build_commentary(out)
    return out
