"""Plain-words reading of each Indicator Studio chart at the latest closed bar.

Rule-based and descriptive: it states where each indicator sits against its usual
reference levels (the textbook reading). It is not a signal, has not been tested
for accuracy on this market, and is never used by the decision pipeline.
"""
from __future__ import annotations

from typing import Any


def _last(xs: list | None) -> Any:
    for v in reversed(xs or []):
        if v is not None:
            return v
    return None


def _prev(xs: list | None, back: int = 1) -> Any:
    vals = [v for v in (xs or []) if v is not None]
    return vals[-1 - back] if len(vals) > back else None


def _n(v: float | None, d: int = 1) -> str:
    return "—" if v is None else f"{v:,.{d}f}"


def _side(price: float, level: float | None, name: str) -> str | None:
    if level is None:
        return None
    gap = price - level
    return f"{'above' if gap >= 0 else 'below'} {name} ({_n(level)}, {abs(gap):,.1f} pts)"


def trend(d: dict) -> list[str]:
    s, c = d["series"], d["close"][-1]
    out = []
    sides = [x for x in (_side(c, _last(s["ema20"]), "EMA 20"), _side(c, _last(s["ema50"]), "EMA 50"),
                         _side(c, _last(s["vwap"]), "VWAP")) if x]
    if sides:
        out.append(f"Price {_n(c)} is " + ", ".join(sides) + ".")
    e20, e50 = _last(s["ema20"]), _last(s["ema50"])
    if e20 is not None and e50 is not None:
        out.append(f"EMA 20 is {'above' if e20 > e50 else 'below'} EMA 50: the short average is "
                   f"{'leading upward' if e20 > e50 else 'leading downward'}.")
    adx, dp, dm = _last(s["adx"]), _last(s["di_plus"]), _last(s["di_minus"])
    if adx is not None:
        strength = "a strong trend" if adx >= 25 else "a weak or no trend" if adx < 20 else "a trend that is forming"
        lead = "" if dp is None or dm is None else f", with {'DI+ (buyers)' if dp > dm else 'DI− (sellers)'} leading"
        out.append(f"ADX {_n(adx)} suggests {strength}{lead}.")
    stdir = _last(s["supertrend_dir"])
    if stdir is not None:
        out.append(f"Supertrend is {'up' if stdir > 0 else 'down'}.")
    return out or ["Not enough bars yet for the trend measures."]


def momentum(d: dict) -> list[str]:
    s = d["series"]
    out = []
    rsi = _last(s["rsi"])
    if rsi is not None:
        zone = "overbought (above 70)" if rsi > 70 else "oversold (below 30)" if rsi < 30 else \
            "above 50, momentum leaning up" if rsi >= 50 else "below 50, momentum leaning down"
        pr = _prev(s["rsi"])
        out.append(f"RSI {_n(rsi)} is {zone}" + ("" if pr is None else f", {'rising' if rsi > pr else 'falling'} from {_n(pr)}") + ".")
    out += macd_lines(s)
    roc = _last(s["roc"])
    if roc is not None:
        out.append(f"ROC 10 is {roc:+.2f}%: price is {'higher' if roc >= 0 else 'lower'} than 10 bars ago.")
    return out or ["Not enough bars yet for the momentum measures."]


def macd_lines(s: dict) -> list[str]:
    m, g, h, hp = _last(s["macd"]), _last(s["macd_signal"]), _last(s["macd_hist"]), _prev(s["macd_hist"])
    if m is None or g is None:
        return []
    out = [f"MACD {_n(m, 2)} is {'above' if m >= g else 'below'} its signal line {_n(g, 2)} and "
           f"{'above' if m >= 0 else 'below'} zero."]
    if h is not None and hp is not None:
        if (h >= 0) != (hp >= 0):
            out.append(f"It has just crossed {'above' if h >= 0 else 'below'} the signal line on this bar.")
        else:
            way = "upward" if h >= 0 else "downward"
            out.append(f"The histogram is {'positive' if h >= 0 else 'negative'} and {'growing' if abs(h) > abs(hp) else 'shrinking'}: "
                       f"{way} momentum is {'building' if abs(h) > abs(hp) else 'fading'}.")
    return out


def volatility(d: dict) -> list[str]:
    s = d["series"]
    out = bollinger(d)[:1]
    atrp = _last(s["atr_pct"])
    if atrp is not None:
        out.append(f"ATR 14 is {_n(_last(s['atr']))} points, {atrp:.2f}% of price per bar.")
    chop = _last(s["chop"])
    if chop is not None:
        out.append(f"Choppiness {_n(chop)}: " + ("range-bound, sideways action (above 61.8)." if chop > 61.8 else
                                                 "trending action (below 38.2)." if chop < 38.2 else "in between, no clear character."))
    er = _last(s["er"])
    if er is not None:
        out.append(f"Efficiency ratio {er:.2f}: price has moved {'in a fairly straight line' if er > 0.5 else 'back and forth'} over 10 bars.")
    return out or ["Not enough bars yet for the volatility measures."]


def participation(d: dict) -> list[str]:
    s = d["series"]
    if not any(s["volume"] or []):
        return ["No futures volume in this session, so participation cannot be read."]
    out = []
    rv = _last(s["rvol"])
    if rv is not None:
        out.append(f"The last bar traded {rv:.1f}× the session's average volume: "
                   + ("heavy participation." if rv >= 1.5 else "light participation." if rv < 0.7 else "normal participation."))
    obv, obvp = _last(s["obv"]), _prev(s["obv"], 5)
    if obv is not None and obvp is not None:
        out.append(f"OBV is {'rising' if obv > obvp else 'falling'} over 5 bars: volume is going more into "
                   f"{'up' if obv > obvp else 'down'} bars.")
    oi, oip = _last(s["fut_oi"]), _prev(s["fut_oi"], 5)
    if oi is not None and oip:
        ch = d["close"][-1] - (d["close"][-6] if len(d["close"]) > 5 else d["close"][0])
        dir_oi = "rising" if oi > oip else "falling"
        reading = {("rising", True): "long build-up", ("rising", False): "short build-up",
                   ("falling", True): "short covering", ("falling", False): "long unwinding"}[(dir_oi, ch >= 0)]
        out.append(f"Futures OI is {dir_oi} ({(oi / oip - 1) * 100:+.2f}% over 5 bars) while price is "
                   f"{'up' if ch >= 0 else 'down'}: the textbook reading is {reading}.")
    b = _last(s["basis"])
    if b is not None:
        out.append(f"Futures basis {b:+.1f} points ({'premium' if b >= 0 else 'discount'} to spot).")
    return out


def structure(d: dict) -> list[str]:
    st, c = d["structure"], d["close"][-1]
    out = []
    if st.get("sequence"):
        out.append(f"Swing sequence {st['sequence'].replace('_', ', ')}; structure trend {st.get('trend') or '—'}.")
    if st.get("event"):
        out.append(f"Latest structure event: {str(st['event']).replace('_', ' ')}.")
    zones = sorted(st.get("zones") or [], key=lambda z: abs(z["price"] - c))
    above = [z for z in zones if z["price"] > c][:1]
    below = [z for z in zones if z["price"] <= c][:1]
    if above:
        out.append(f"Nearest resistance zone {_n(above[0]['price'])} ({above[0]['price'] - c:,.1f} pts above).")
    if below:
        out.append(f"Nearest support zone {_n(below[0]['price'])} ({c - below[0]['price']:,.1f} pts below).")
    if st.get("orh") is not None:
        pos = "above" if c > st["orh"] else "below" if c < st["orl"] else "inside"
        out.append(f"Price is {pos} the opening range ({_n(st['orl'])}–{_n(st['orh'])}).")
    return out or ["No confirmed swings yet."]


def bollinger(d: dict) -> list[str]:
    s, c = d["series"], d["close"][-1]
    up, lo, bw, bwp = _last(s["bb_up"]), _last(s["bb_lo"]), _last(s["bandwidth"]), _prev(s["bandwidth"], 5)
    if up is None or lo is None or up == lo:
        return ["Bands need 20 bars."]
    pb = (c - lo) / (up - lo)
    where = "above the upper band (stretched up)" if pb > 1 else "below the lower band (stretched down)" if pb < 0 else \
        "near the upper band" if pb > 0.8 else "near the lower band" if pb < 0.2 else "in the middle of the bands"
    out = [f"Price is {where}; %B {pb:.2f}."]
    if bw is not None and bwp is not None:
        out.append(f"Bandwidth is {'widening' if bw > bwp else 'narrowing'} over 5 bars ({bwp:.4g} → {bw:.4g}): volatility is "
                   f"{'expanding' if bw > bwp else 'contracting (a squeeze often comes before a larger move, direction unknown)'}.")
    return out


def ichimoku(d: dict) -> list[str]:
    k, c, n = d["ichimoku"], d["close"][-1], len(d["t"])
    a, b = (k.get("span_a") or [None] * n)[n - 1], (k.get("span_b") or [None] * n)[n - 1]
    tk, kj = _last(k.get("tenkan")), _last(k.get("kijun"))
    out = []
    if a is None or b is None:
        out.append("The cloud at the current bar is not formed yet (span B needs 52 bars).")
    else:
        pos = "above the cloud (textbook bullish)" if c > max(a, b) else "below the cloud (textbook bearish)" if c < min(a, b) \
            else "inside the cloud (no clear trend)"
        out.append(f"Price is {pos}; cloud {_n(min(a, b))}–{_n(max(a, b))}.")
        fa, fb = _last(k.get("span_a")), _last(k.get("span_b"))
        if fa is not None and fb is not None:
            out.append(f"The cloud 26 bars ahead is {'green (span A over B)' if fa >= fb else 'red (span B over A)'}.")
    if tk is not None and kj is not None:
        out.append(f"Tenkan {_n(tk)} is {'above' if tk >= kj else 'below'} Kijun {_n(kj)}.")
    return out


def patterns(d: dict) -> list[str]:
    ps = d["patterns"] or []
    if not ps:
        return ["No candlestick shapes found in today's bars."]
    last = ps[-1]
    bars_ago = len(d["t"]) - 1 - last["i"]
    bull = sum(1 for p in ps[-5:] if p["bias"] == "bullish")
    bear = sum(1 for p in ps[-5:] if p["bias"] == "bearish")
    return [f"Latest shape: {last['name']} ({last['bias']} in textbooks), {bars_ago} bar{'s' if bars_ago != 1 else ''} ago.",
            f"Of the last {min(5, len(ps))} shapes, {bull} bullish and {bear} bearish. Their hit rate on this market is not measured."]


def fibonacci_lines(d: dict) -> list[str]:
    f, c = d["fibonacci"], d["close"][-1]
    if not f:
        return ["Needs two confirmed swings."]
    ret = sorted((x for x in f["levels"] if x["kind"] == "retracement"), key=lambda x: x["price"])
    below = [x for x in ret if x["price"] <= c]
    above = [x for x in ret if x["price"] > c]
    out = [f"Measuring the {f['direction']} leg {_n(f['from']['price'])} → {_n(f['to']['price'])}."]
    if below and above:
        out.append(f"Price sits between the {below[-1]['ratio'] * 100:.1f}% ({_n(below[-1]['price'])}) and "
                   f"{above[0]['ratio'] * 100:.1f}% ({_n(above[0]['price'])}) levels.")
    else:
        out.append("Price is beyond the leg, so the extension levels apply.")
    return out


def gann_lines(d: dict) -> list[str]:
    g, c = d["gann"], d["close"][-1]
    if not g:
        return ["Needs at least one confirmed swing."]
    one = next((f for f in g["fan"] if f["label"] == "1x1"), None)
    if not one or not one["points"]:
        return ["The 1x1 line is not drawn yet."]
    lvl = one["points"][-1]["price"]
    up = g["pivot"]["kind"] == "L"
    stronger = (c >= lvl) if up else (c <= lvl)
    return [f"Price is {'above' if c >= lvl else 'below'} the 1x1 line ({_n(lvl)}) from the swing "
            f"{'low' if up else 'high'} {_n(g['pivot']['price'])}: in Gann's reading the move is "
            f"{'running faster' if stronger else 'running slower'} than one scale unit per bar.",
            "Gann scaling is subjective; treat this as a description, not a level to trade."]


def elliott_lines(d: dict) -> list[str]:
    e = d["elliott"] or {}
    if not e.get("waves"):
        return ["No candidate wave count from today's swings."]
    fails = [r["rule"] for r in e.get("rules", []) if not r["pass"]]
    out = [f"{e.get('pattern') or 'Count'}: {e.get('status')}."]
    out.append("All three impulse rules pass." if not fails else "Failing: " + "; ".join(fails) + ".")
    out.append("A candidate count is a way to label swings, not a forecast.")
    return out


def build_commentary(d: dict) -> dict[str, list[str]]:
    if not d.get("t"):
        return {}
    makers = {"Trend": trend, "Momentum": momentum, "Volatility": volatility, "Participation": participation,
              "Structure": structure, "bollinger": bollinger, "ichimoku": ichimoku, "macd": lambda x: macd_lines(x["series"]) or ["MACD needs 35 bars."],
              "patterns": patterns, "fibonacci": fibonacci_lines, "gann": gann_lines, "elliott": elliott_lines}
    out = {}
    for k, f in makers.items():
        try:
            out[k] = f(d)
        except (KeyError, IndexError, TypeError, ZeroDivisionError):
            out[k] = ["Not enough data to describe this chart yet."]
    return out
