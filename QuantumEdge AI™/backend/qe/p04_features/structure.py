"""Market structure detection (spec 3.3), on closed bars only."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Swing:
    idx: int
    price: float
    kind: str  # H or L


@dataclass
class Structure:
    swings: list[Swing] = field(default_factory=list)
    trend: str = "range"            # up / down / range
    sequence: str | None = None     # HH_HL, LH_LL, HH_LL, LH_HL
    zones: list[dict] = field(default_factory=list)
    event: str | None = None        # BREAKOUT, BREAKDOWN, ACCEPTED_BREAKOUT, ..., FAILED_BREAKOUT
    state: str = "ranging"          # the 7 structure states of the regime dimension
    nearest_support: float | None = None
    nearest_resistance: float | None = None
    consolidation: bool = False


def fractal_swings(high, low, atr_v, left=2, right=2, min_atr=0.5) -> list[Swing]:
    swings: list[Swing] = []
    for i in range(left, len(high) - right):
        a = atr_v[i] or 0.0
        if all(high[i] > high[j] for j in range(i - left, i + right + 1) if j != i):
            if not swings or abs(high[i] - swings[-1].price) >= min_atr * a:
                swings.append(Swing(i, high[i], "H"))
        if all(low[i] < low[j] for j in range(i - left, i + right + 1) if j != i):
            if not swings or abs(low[i] - swings[-1].price) >= min_atr * a:
                swings.append(Swing(i, low[i], "L"))
    return swings


def _cluster(levels: list[tuple[float, str]], tol: float) -> list[dict]:
    zones: list[dict] = []
    for price, src in sorted(levels):
        if zones and abs(price - zones[-1]["price"]) <= tol:
            z = zones[-1]
            z["touches"] += 1
            z["sources"].append(src)
            z["price"] = (z["price"] * (z["touches"] - 1) + price) / z["touches"]
        else:
            zones.append({"price": price, "touches": 1, "sources": [src]})
    for z in zones:  # zone strength: touches + confluence (SDD Q15: undefined; v1 guess)
        z["strength"] = z["touches"] + 0.5 * (len(set(z["sources"])) - 1)
    return zones


def analyse(high, low, close, atr_v, vwap_v=None, orh=None, orl=None, bandwidth_pct=None) -> Structure:
    st = Structure()
    n = len(close)
    if n < 6 or atr_v[-1] is None:
        return st
    a = atr_v[-1]
    st.swings = fractal_swings(high, low, atr_v)
    hs = [s for s in st.swings if s.kind == "H"]
    ls = [s for s in st.swings if s.kind == "L"]
    if len(hs) >= 2 and len(ls) >= 2:
        hh = hs[-1].price > hs[-2].price
        hl = ls[-1].price > ls[-2].price
        st.sequence = f"{'HH' if hh else 'LH'}_{'HL' if hl else 'LL'}"
        st.trend = "up" if hh and hl else "down" if (not hh and not hl) else "range"

    levels = [(s.price, "swing") for s in st.swings[-12:]]
    if orh:
        levels.append((orh, "ORH"))
    if orl:
        levels.append((orl, "ORL"))
    if vwap_v is not None:
        levels.append((vwap_v, "VWAP"))
    st.zones = _cluster(levels, 0.25 * a)
    c = close[-1]
    above = [z["price"] for z in st.zones if z["price"] > c]
    below = [z["price"] for z in st.zones if z["price"] < c]
    st.nearest_resistance = min(above) if above else None
    st.nearest_support = max(below) if below else None

    # Breakout / breakdown against zones formed before the last 3 bars.
    prior = _cluster([(s.price, "swing") for s in st.swings if s.idx < n - 3]
                     + ([(orh, "ORH")] if orh else []) + ([(orl, "ORL")] if orl else []), 0.25 * a)
    up_zone = max((z["price"] for z in prior if z["price"] < c), default=None)
    dn_zone = min((z["price"] for z in prior if z["price"] > c), default=None)
    if up_zone is not None and c >= up_zone + 0.2 * a:
        if len(close) >= 2 and close[-2] >= up_zone + 0.2 * a:
            st.event = "ACCEPTED_BREAKOUT"
        else:
            st.event = "BREAKOUT"
    if dn_zone is not None and c <= dn_zone - 0.2 * a:
        if len(close) >= 2 and close[-2] <= dn_zone - 0.2 * a:
            st.event = "ACCEPTED_BREAKDOWN"
        else:
            st.event = "BREAKDOWN"
    # Failed breakout: a close beyond a zone within the last 3 bars, now back inside.
    for z in prior:
        zp = z["price"]
        recent = close[-4:-1]
        if any(x >= zp + 0.2 * a for x in recent) and c < zp:
            st.event = "FAILED_BREAKOUT"
        if any(x <= zp - 0.2 * a for x in recent) and c > zp:
            st.event = "FAILED_BREAKDOWN"

    win = close[-10:]
    if len(win) == 10 and (max(high[-10:]) - min(low[-10:])) < 1.0 * a and \
            bandwidth_pct is not None and bandwidth_pct <= 20:
        st.consolidation = True

    # Map events to the 7 structure states (SDD: mapping not written; v1 guess).
    if st.event in ("FAILED_BREAKOUT", "FAILED_BREAKDOWN"):
        st.state = "failed_breakout"
    elif st.event in ("BREAKOUT", "ACCEPTED_BREAKOUT"):
        st.state = "breaking_out"
    elif st.event in ("BREAKDOWN", "ACCEPTED_BREAKDOWN"):
        st.state = "breaking_down"
    elif st.sequence in ("HH_LL", "LH_HL") and n >= 8 and \
            (close[-1] - close[-4]) * (close[-4] - close[-8]) < 0:
        st.state = "reversing"
    elif st.trend in ("up", "down"):
        last3 = close[-1] - close[-4] if n >= 4 else 0
        st.state = "pullback" if (st.trend == "up" and last3 < -0.5 * a) or \
            (st.trend == "down" and last3 > 0.5 * a) else "trending"
    else:
        st.state = "ranging"
    return st
