"""Rule-based chart-pattern detection (display only, decision_use=False, UNVALIDATED).

This is not an AI model. Every pattern below is a fixed geometric rule on closed index
bars, written out so the reader can check it:

* Pivots: a bar whose high (low) is the highest (lowest) of the K bars either side.
* Support / resistance: pivots within a tolerance (0.25 x ATR 14, at least 0.05 % of price)
  grouped into one level; a level needs two or more touches.
* Double top / bottom: the last two pivot highs (lows) within the tolerance, at least 5 bars
  apart, with a trough (peak) between them at least 1 ATR deep. Confirmed when a later bar
  closes through that neckline; failed when one closes beyond the peaks.
* Triangles: straight lines fitted to the recent pivot highs and lows. Ascending = flat top,
  rising lows; descending = flat bottom, falling highs; symmetrical = falling highs and rising
  lows. "Flat" means a slope under 0.02 ATR per bar. Lines must converge.
* Flags: a pole of at least 3 ATR in 3-10 bars, then 5-15 bars that stay within half the pole
  and give back no more than half of it. Confirmed when a bar closes beyond the flag.
* Candlesticks: doji, hammer / hanging man, shooting star / inverted hammer, engulfing,
  morning / evening star, judged against the trend of the 5 bars before.

For each candlestick pattern the module also reports what happened over the next 5 bars
today. That is a description of today's sample, not a measured edge.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..common.clock import IST

K = {1: 3, 5: 2, 15: 2}          # pivot half-width by timeframe (minutes)
LOOKBACK = 90                    # bars searched for chart patterns
CANDLE_MAX = 400                 # candlestick patterns kept (a full 1-minute session has 375 bars)
FOLLOW = 5                       # bars used to describe what followed a candlestick pattern
FLAT = 0.02                      # slope (ATR per bar) below which a triangle side is "flat"


def _atr(b: list[dict], n: int = 14) -> float:
    tr = [max(x["h"] - x["l"], abs(x["h"] - p["c"]), abs(x["l"] - p["c"])) for p, x in zip(b, b[1:])]
    if not tr:
        return max((b[-1]["h"] - b[-1]["l"]) if b else 1.0, 1e-6)
    w = tr[-n:]
    return max(sum(w) / len(w), 1e-6)


def _ist(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%H:%M")


def pivots(b: list[dict], k: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    hs, ls = [], []
    for i in range(k, len(b) - k):
        win = b[i - k:i + k + 1]
        if b[i]["h"] >= max(x["h"] for x in win) and b[i]["h"] > max(x["h"] for x in win[:k]):
            hs.append((i, b[i]["h"]))
        if b[i]["l"] <= min(x["l"] for x in win) and b[i]["l"] < min(x["l"] for x in win[:k]):
            ls.append((i, b[i]["l"]))
    return hs, ls


def _fit(pts: list[tuple[int, float]]) -> tuple[float, float]:
    n = len(pts)
    mx = sum(i for i, _ in pts) / n
    my = sum(p for _, p in pts) / n
    den = sum((i - mx) ** 2 for i, _ in pts) or 1e-9
    slope = sum((i - mx) * (p - my) for i, p in pts) / den
    return slope, my - slope * mx


def levels(b: list[dict], hs: list, ls: list, atr: float) -> list[dict[str, Any]]:
    px = b[-1]["c"]
    tol = max(0.25 * atr, px * 0.0005)
    pts = sorted([(p, i, "H") for i, p in hs] + [(p, i, "L") for i, p in ls])
    groups: list[list] = []
    for p in pts:
        if groups and p[0] - groups[-1][0][0] <= tol:        # a level spans at most one tolerance (no chaining)
            groups[-1].append(p)
        else:
            groups.append([p])
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        lvl = sum(x[0] for x in g) / len(g)
        last = max(x[1] for x in g)
        out.append({"price": round(lvl, 2), "touches": len(g), "kind": "SUPPORT" if lvl < px else "RESISTANCE",
                    "first_ms": b[min(x[1] for x in g)]["t"], "last_ms": b[last]["t"],
                    "distance": round(lvl - px, 2), "distance_atr": round((lvl - px) / atr, 2)})
    out.sort(key=lambda x: (-x["touches"], abs(x["distance"])))
    return sorted(out[:8], key=lambda x: -x["price"])


def _double(b: list[dict], piv: list, atr: float, top: bool) -> dict[str, Any] | None:
    if len(piv) < 2:
        return None
    (i1, p1), (i2, p2) = piv[-2], piv[-1]
    n = len(b)
    tol = max(0.25 * atr, b[-1]["c"] * 0.0005)
    if i2 - i1 < 5 or abs(p1 - p2) > tol or n - 1 - i2 > LOOKBACK:
        return None
    mid = b[i1 + 1:i2]
    if not mid:
        return None
    neck = min(x["l"] for x in mid) if top else max(x["h"] for x in mid)
    extreme = max(p1, p2) if top else min(p1, p2)
    depth = (extreme - neck) if top else (neck - extreme)
    if depth < max(atr, 2 * tol):
        return None
    after = b[i2 + 1:]
    status, at = "FORMING", None
    for j, x in enumerate(after):
        if (x["c"] > extreme + tol) if top else (x["c"] < extreme - tol):
            status, at = "FAILED", x["t"]
            break
        if (x["c"] < neck) if top else (x["c"] > neck):
            status, at = "CONFIRMED", x["t"]
            break
    name = "Double top" if top else "Double bottom"
    tgt = neck - depth if top else neck + depth
    return {"pattern": name, "bias": "BEARISH" if top else "BULLISH", "status": status, "start_ms": b[i1]["t"],
            "end_ms": b[-1]["t"], "status_ms": at,
            "lines": [{"label": "peaks" if top else "troughs", "pts": [[b[i1]["t"], p1], [b[i2]["t"], p2]]},
                      {"label": "neckline", "pts": [[b[i1]["t"], neck], [b[-1]["t"], neck]]}],
            "key_levels": {"neckline": round(neck, 2), "measured_target": round(tgt, 2)},
            "detail": f"{'Peaks' if top else 'Troughs'} {p1:.1f} ({_ist(b[i1]['t'])}) and {p2:.1f} ({_ist(b[i2]['t'])}), "
                      f"neckline {neck:.1f}, depth {depth:.1f} ({depth / atr:.1f} ATR)."}


def _triangle(b: list[dict], hs: list, ls: list, atr: float) -> dict[str, Any] | None:
    n = len(b)
    hs = [p for p in hs if n - 1 - p[0] <= LOOKBACK][-4:]
    ls = [p for p in ls if n - 1 - p[0] <= LOOKBACK][-4:]
    if len(hs) < 2 or len(ls) < 2 or len(hs) + len(ls) < 5:
        return None
    sh, ih = _fit(hs)
    sl, il = _fit(ls)
    nh, nl = sh / atr, sl / atr
    i0 = min(hs[0][0], ls[0][0])
    w0 = (sh * i0 + ih) - (sl * i0 + il)
    w1 = (sh * (n - 1) + ih) - (sl * (n - 1) + il)
    if w0 <= 0 or w1 <= 0 or w1 >= 0.85 * w0:
        return None                                  # not converging
    if abs(nh) < FLAT and nl > FLAT:
        name, bias = "Ascending triangle", "BULLISH"
    elif abs(nl) < FLAT and nh < -FLAT:
        name, bias = "Descending triangle", "BEARISH"
    elif nh < -FLAT and nl > FLAT:
        name, bias = "Symmetrical triangle", "NEUTRAL"
    else:
        return None
    # status from the bars after the last pivot
    last_piv = max(hs[-1][0], ls[-1][0])
    status, at = "FORMING", None
    for j in range(last_piv + 1, n):
        up, lo = sh * j + ih, sl * j + il
        if b[j]["c"] > up + 0.1 * atr:
            status, at = "BROKE UP", b[j]["t"]
            break
        if b[j]["c"] < lo - 0.1 * atr:
            status, at = "BROKE DOWN", b[j]["t"]
            break
    return {"pattern": name, "bias": bias, "status": status, "start_ms": b[i0]["t"], "end_ms": b[-1]["t"], "status_ms": at,
            "lines": [{"label": "upper", "pts": [[b[i0]["t"], round(sh * i0 + ih, 2)], [b[-1]["t"], round(sh * (n - 1) + ih, 2)]]},
                      {"label": "lower", "pts": [[b[i0]["t"], round(sl * i0 + il, 2)], [b[-1]["t"], round(sl * (n - 1) + il, 2)]]}],
            "key_levels": {"upper_now": round(sh * (n - 1) + ih, 2), "lower_now": round(sl * (n - 1) + il, 2)},
            "detail": f"{len(hs)} pivot highs and {len(ls)} pivot lows since {_ist(b[i0]['t'])}; upper slope "
                      f"{nh:+.3f} ATR/bar, lower slope {nl:+.3f} ATR/bar; width {w0:.1f} → {w1:.1f} points."}


def _flag(b: list[dict], atr: float) -> dict[str, Any] | None:
    n = len(b)
    best = None
    for cons in range(5, 16):
        j = n - 1 - cons                             # last bar of the pole
        for pl in range(3, 11):
            a = j - pl
            if a < 0:
                continue
            move = b[j]["c"] - b[a]["o"]
            if abs(move) < 3 * atr:
                continue
            body = b[j + 1:]
            hi, lo = max(x["h"] for x in body[:-1] or body), min(x["l"] for x in body[:-1] or body)
            if hi - lo > 0.5 * abs(move):
                continue
            if move > 0 and lo < b[j]["c"] - 0.5 * move or move < 0 and hi > b[j]["c"] - 0.5 * move:
                continue
            if best is None or abs(move) > abs(best[2]):
                best = (a, j, move, hi, lo)
    if best is None:
        return None
    a, j, move, hi, lo = best
    bull = move > 0
    last = b[-1]
    status = "CONFIRMED" if (last["c"] > hi if bull else last["c"] < lo) else "FAILED" if (last["c"] < lo if bull else last["c"] > hi) else "FORMING"
    body = b[j + 1:]
    s_h, i_h = _fit([(k, x["h"]) for k, x in enumerate(body)])
    s_l, i_l = _fit([(k, x["l"]) for k, x in enumerate(body)])
    m = len(body) - 1
    return {"pattern": "Bull flag" if bull else "Bear flag", "bias": "BULLISH" if bull else "BEARISH", "status": status,
            "start_ms": b[a]["t"], "end_ms": last["t"], "status_ms": last["t"] if status != "FORMING" else None,
            "lines": [{"label": "pole", "pts": [[b[a]["t"], b[a]["o"]], [b[j]["t"], b[j]["c"]]]},
                      {"label": "flag top", "pts": [[body[0]["t"], round(i_h, 2)], [body[-1]["t"], round(s_h * m + i_h, 2)]]},
                      {"label": "flag bottom", "pts": [[body[0]["t"], round(i_l, 2)], [body[-1]["t"], round(s_l * m + i_l, 2)]]}],
            "key_levels": {"flag_high": round(hi, 2), "flag_low": round(lo, 2), "measured_target": round((hi if bull else lo) + move, 2)},
            "detail": f"Pole {move:+.1f} points ({abs(move) / atr:.1f} ATR) from {_ist(b[a]['t'])} to {_ist(b[j]['t'])}, "
                      f"then {len(body)} bars between {lo:.1f} and {hi:.1f}."}


def _atr_series(b: list[dict], n: int = 14) -> list[float]:
    """ATR as it stood at each bar (only that bar and earlier), so each pattern is judged with what was known then."""
    out, trs = [], []
    for i, x in enumerate(b):
        pc = b[i - 1]["c"] if i else x["c"]
        trs.append(max(x["h"] - x["l"], abs(x["h"] - pc), abs(x["l"] - pc)))
        w = trs[-n:]
        out.append(max(sum(w) / len(w), 1e-6))
    return out


def session_start(b: list[dict]) -> int:
    """Index of the first bar on the same IST date as the last bar (market open of the current session)."""
    if not b:
        return 0
    day = datetime.fromtimestamp(b[-1]["t"] / 1000, IST).date()
    i = len(b)
    while i > 0 and datetime.fromtimestamp(b[i - 1]["t"] / 1000, IST).date() == day:
        i -= 1
    return i


def candles(b: list[dict], atr: float | None = None) -> list[dict[str, Any]]:
    """Every candlestick pattern since market open of the current session, oldest first."""
    out = []
    atrs = _atr_series(b)
    for i in range(max(2, session_start(b)), len(b)):
        atr = atrs[i]
        x, p, q = b[i], b[i - 1], b[i - 2]
        rng = x["h"] - x["l"]
        if rng < 0.3 * atr:
            continue
        body = abs(x["c"] - x["o"])
        up_w = x["h"] - max(x["c"], x["o"])
        lo_w = min(x["c"], x["o"]) - x["l"]
        drift = b[i - 1]["c"] - b[max(0, i - 6)]["c"]
        trend = "UP" if drift > 0.5 * atr else "DOWN" if drift < -0.5 * atr else "FLAT"
        found: list[tuple[str, str]] = []
        pb, pbody = p["c"] - p["o"], abs(p["c"] - p["o"])
        if x["c"] > x["o"] and pb < 0 and x["c"] >= p["o"] and x["o"] <= p["c"] and body > pbody and pbody > 0.1 * atr:
            found.append(("Bullish engulfing", "BULLISH"))
        elif x["c"] < x["o"] and pb > 0 and x["c"] <= p["o"] and x["o"] >= p["c"] and body > pbody and pbody > 0.1 * atr:
            found.append(("Bearish engulfing", "BEARISH"))
        qb = q["c"] - q["o"]
        if qb < 0 and abs(qb) >= 0.6 * atr and pbody <= 0.3 * abs(qb) and x["c"] > x["o"] and x["c"] > (q["o"] + q["c"]) / 2:
            found.append(("Morning star", "BULLISH"))
        elif qb > 0 and abs(qb) >= 0.6 * atr and pbody <= 0.3 * abs(qb) and x["c"] < x["o"] and x["c"] < (q["o"] + q["c"]) / 2:
            found.append(("Evening star", "BEARISH"))
        if not found:
            if body <= 0.1 * rng and rng >= 0.5 * atr:
                found.append(("Doji", "NEUTRAL"))
            elif body > 0 and lo_w >= 2 * body and up_w <= 0.25 * rng:
                if trend == "DOWN":
                    found.append(("Hammer", "BULLISH"))
                elif trend == "UP":
                    found.append(("Hanging man", "BEARISH"))
            elif body > 0 and up_w >= 2 * body and lo_w <= 0.25 * rng:
                if trend == "UP":
                    found.append(("Shooting star", "BEARISH"))
                elif trend == "DOWN":
                    found.append(("Inverted hammer", "BULLISH"))
        for name, bias in found:
            follow = None
            if i + FOLLOW < len(b):
                mv = b[i + FOLLOW]["c"] - x["c"]
                follow = round(mv / atr, 2)
            out.append({"t": x["t"], "pattern": name, "bias": bias, "trend_before": trend, "price": x["c"],
                        "high": x["h"], "low": x["l"], "atr": round(atr, 2), "follow_5_atr": follow})
    return out[-CANDLE_MAX:]


def _follow_stats(cs: list[dict]) -> list[dict[str, Any]]:
    by: dict[str, list] = {}
    for c in cs:
        if c["follow_5_atr"] is not None and c["bias"] != "NEUTRAL":
            by.setdefault(c["pattern"], []).append(c)
    rows = []
    for name, xs in sorted(by.items()):
        d = 1 if xs[0]["bias"] == "BULLISH" else -1
        ok = sum(1 for c in xs if c["follow_5_atr"] * d > 0)
        rows.append({"pattern": name, "n": len(xs), "followed": ok,
                     "avg_move_atr": round(sum(c["follow_5_atr"] * d for c in xs) / len(xs), 2)})
    return rows


def analyse(bars: list[Any], tf: int = 1) -> dict[str, Any]:
    """bars: closed index candles (start_ms/open/high/low/close objects or dicts), oldest first."""
    b = [x if isinstance(x, dict) and "o" in x else
         {"t": x.start_ms, "o": x.open, "h": x.high, "l": x.low, "c": x.close} for x in bars]
    base = {"tf": tf, "method": "RULE-BASED (not AI)", "validation": "UNVALIDATED", "decision_use": False}
    if len(b) < 20:
        return {**base, "status": "WARMING UP", "bars": len(b), "note": f"Needs at least 20 closed {tf}-minute bars; have {len(b)}."}
    atr = _atr(b)
    k = K.get(tf, 2)
    hs, ls = pivots(b, k)
    pats = [p for p in (_double(b, hs, atr, True), _double(b, ls, atr, False), _triangle(b, hs, ls, atr), _flag(b, atr)) if p]
    lv = levels(b, hs, ls, atr)
    cs = candles(b, atr)
    return {**base, "status": "OK", "bars": len(b), "as_of_ms": b[-1]["t"] + tf * 60_000, "atr14": round(atr, 2),
            "price": b[-1]["c"], "pivot_k": k,
            "pivots": {"highs": [[b[i]["t"], p] for i, p in hs[-12:]], "lows": [[b[i]["t"], p] for i, p in ls[-12:]]},
            "patterns": pats, "levels": lv, "candles": cs, "latest_candle": cs[-1] if cs else None,
            "session_start_ms": b[session_start(b)]["t"], "candle_follow": _follow_stats(cs),
            "commentary": _commentary(b, pats, lv, cs, atr, tf)}


def _commentary(b, pats, lv, cs, atr, tf) -> list[dict[str, Any]]:
    px = b[-1]["c"]
    out = []
    tone = {"BULLISH": "pos", "BEARISH": "neg"}
    for p in pats:
        out.append({"label": p["pattern"], "tone": tone.get(p["bias"], "neutral") if p["status"] != "FAILED" else "warn",
                    "text": f"{p['status'].capitalize()} {p['pattern'].lower()} ({p['bias'].lower()}). {p['detail']}"
                            + (" Key: " + ", ".join(f"{k.replace('_', ' ')} {v:,.1f}" for k, v in p["key_levels"].items()) + "." if p.get("key_levels") else "")})
    if not pats:
        out.append({"label": "Chart patterns", "tone": "neutral",
                    "text": f"No double top/bottom, triangle or flag meets the rules on the last {LOOKBACK} {tf}-minute bars."})
    sup = [x for x in lv if x["kind"] == "SUPPORT"]
    res = [x for x in lv if x["kind"] == "RESISTANCE"]
    if res:
        r = min(res, key=lambda x: x["price"])
        out.append({"label": "Resistance", "tone": "neutral",
                    "text": f"Nearest resistance {r['price']:,.1f} ({r['touches']} touches, last {_ist(r['last_ms'])}), "
                            f"{r['price'] - px:,.1f} points ({(r['price'] - px) / atr:.1f} ATR) above price."})
    if sup:
        s = max(sup, key=lambda x: x["price"])
        out.append({"label": "Support", "tone": "neutral",
                    "text": f"Nearest support {s['price']:,.1f} ({s['touches']} touches, last {_ist(s['last_ms'])}), "
                            f"{px - s['price']:,.1f} points ({(px - s['price']) / atr:.1f} ATR) below price."})
    recent = [c for c in cs if c["t"] >= b[-1]["t"] - 5 * tf * 60_000]
    for c in recent[-3:]:
        out.append({"label": "Candle", "tone": tone.get(c["bias"], "neutral"),
                    "text": f"{c['pattern']} at {_ist(c['t'])} after a {c['trend_before'].lower()} drift, close {c['price']:,.1f}."})
    return out
