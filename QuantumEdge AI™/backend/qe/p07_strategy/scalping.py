"""Intraday scalping identification (Manoj's "Top 10 Professional Intraday Scalping
Strategies" specification, 4 Dec 2026). RESEARCH AND IDENTIFICATION ONLY.

On every closed 1-minute index bar this module identifies, scores and explains the ten
scalping setups for NIFTY and BANK NIFTY, and tracks what each eligible setup would
have done afterwards ("shadow outcomes" in R, with MAE and MFE). This module itself never
places, sizes or authorises an order and never changes a risk setting. Since 4 Dec 2026
(Manoj's decision) the pipeline turns a new trigger into a PAPER trade through the normal
risk, contract and authorisation gates (pipeline._scalp_trade, QE_SCALP_PAPER=0 turns it
off); those trades are labelled UNVALIDATED. Every setup is UNVALIDATED until it passes
the spec's walk-forward validation.

Data honesty (spec section 10):
  * Price: DhanHQ index ticks built into 1-minute bars.
  * Volume and OI: the near-month index FUTURES (an index has no traded volume).
    VWAP is the index price weighted by futures volume.
  * Volume profile (POC, value area, HVN, LVN) is APPROXIMATE: each 1-minute bar's
    futures volume is spread evenly across that bar's price range. It is not a
    tick-level profile.
  * RVOL compares a bar with the previous 20 bars of today. Time-of-day normalisation
    needs at least 20 recorded days and is not applied yet (stated on every output).
  * Delta / CVD and footprint are UNAVAILABLE: the DhanHQ feed has no trade aggressor
    side, so they are never estimated. Strategy 7 is therefore always UNAVAILABLE and
    the delta component of the score is excluded, not awarded.
  * Confidence is not calibrated; the score is an evidence score, not a probability.

Missing-data policy: a score component whose data is unavailable is excluded and the
score is renormalised over the components that are available. Coverage (the weight
that was available) is reported, and a score built on less than 70% coverage can be
"Developing" at most.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from typing import Any

from ..common.clock import IST

# Research parameters from the spec (proposals, not validated values).
P = {
    "sweep_vol_mult": 2.0, "orb_vol_mult": 1.5, "rvol_breakout": 1.5, "rvol_min": 1.2,
    "atr_expansion": 1.2,           # ATR(14) > 1.2 x ATR(20) for the LVN breakout
    "atr_expansion_universal": 1.15,  # ATR(14) > 1.15 x ATR(50)
    "oi_build_pct": 10.0, "oi_vol_pct": 50.0,
    "min_rr": 1.5, "eligible_score": 75, "observe_score": 60,
}
WEIGHTS = {"structure": 20, "volume": 20, "profile": 15, "vwap": 15, "oi": 15, "delta": 15}
COMPONENT_NAMES = {"structure": "Liquidity sweep and structural behaviour", "volume": "Volume participation and RVOL",
                   "profile": "LVN/HVN and volume-profile location (approx.)", "vwap": "VWAP alignment",
                   "oi": "OI confirmation (futures)", "delta": "Delta confirmation"}
STRATEGIES = [
    ("SC01", "Liquidity sweep + volume spike reversal", "Reversal", "Very High", ("structure", "volume", "profile", "vwap", "oi", "delta")),
    ("SC02", "Volume profile LVN breakout", "Momentum / breakout", "Very High", ("structure", "volume", "profile", "vwap", "oi")),
    ("SC03", "VWAP pullback trend continuation", "Trend continuation", "Very High", ("structure", "volume", "vwap", "oi")),
    ("SC04", "Opening range breakout (5 and 15 min)", "Opening momentum", "Very High", ("structure", "volume", "vwap", "oi")),
    ("SC05", "POC rejection", "Value-area reversal", "High", ("structure", "profile", "vwap", "delta")),
    ("SC06", "VWAP ±2 SD mean reversion", "Mean reversion", "High", ("structure", "vwap", "volume")),
    ("SC07", "Delta divergence reversal", "Order-flow reversal", "High", ("delta",)),
    ("SC08", "Volume compression / expansion breakout", "Volatility expansion", "High", ("structure", "volume", "vwap")),
    ("SC09", "Order block retest", "Structural", "Medium-High", ("structure", "volume", "profile")),
    ("SC10", "OI build-up + price breakout", "Positioning / momentum", "Medium-High", ("structure", "volume", "oi", "vwap")),
]
SESSIONS = [("Morning", dtime(9, 20), dtime(11, 0)), ("Midday", dtime(11, 15), dtime(13, 15)),
            ("Afternoon", dtime(13, 45), dtime(15, 0))]
SQUARE_OFF = dtime(15, 20)
BIN = {"NIFTY": 10.0, "BANKNIFTY": 25.0}


# ---------------------------------------------------------------- small maths
def _ema(xs: list[float], n: int) -> list[float | None]:
    out: list[float | None] = []
    k, e = 2 / (n + 1), None
    for i, x in enumerate(xs):
        e = x if e is None else e + k * (x - e)
        out.append(e if i >= n - 1 else None)
    return out


def _atr(b: list[dict], n: int) -> float | None:
    if len(b) < n + 1:
        return None
    trs = [max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])) for i in range(1, len(b))]
    a = sum(trs[:n]) / n
    for t in trs[n:]:
        a = (a * (n - 1) + t) / n
    return a


def _swings(b: list[dict], k: int = 2) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    hs, ls = [], []
    for i in range(k, len(b) - k):
        if all(b[i]["h"] > b[j]["h"] for j in range(i - k, i + k + 1) if j != i):
            hs.append((i, b[i]["h"]))
        if all(b[i]["l"] < b[j]["l"] for j in range(i - k, i + k + 1) if j != i):
            ls.append((i, b[i]["l"]))
    return hs, ls


def _ist(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, IST)


@dataclass
class Shadow:
    sid: str
    u: str
    direction: int
    t0: int
    entry: float
    stop: float
    target: float
    score: float
    risk: float
    mae: float = 0.0
    mfe: float = 0.0
    result_r: float | None = None
    exit_reason: str | None = None
    t1: int | None = None


@dataclass
class _State:
    shadows: list[Shadow] = field(default_factory=list)
    closed: list[Shadow] = field(default_factory=list)
    log: deque = field(default_factory=lambda: deque(maxlen=300))
    latest: dict[str, Any] | None = None
    bars: list[dict] = field(default_factory=list)
    prev: dict[str, str] = field(default_factory=dict)          # sid -> last state
    armed: dict[str, dict] = field(default_factory=dict)        # sid -> last trigger still in play
    tried: dict[str, tuple[int, bool]] = field(default_factory=dict)  # sid -> (direction, was eligible) while triggered
    events: deque = field(default_factory=lambda: deque(maxlen=300))


class ScalpingEngine:
    def __init__(self) -> None:
        self.st: dict[str, _State] = {}

    # ------------------------------------------------------------ main entry
    def on_bar(self, u: str, idx: list[Any], fut: list[Any], regime: dict | None, forecasts: list | None,
               catching_up: bool = False) -> dict[str, Any]:
        """idx / fut: closed 1-minute candles (index, near-month futures), oldest first."""
        st = self.st.setdefault(u, _State())
        b = [{"t": c.start_ms, "o": c.open, "h": c.high, "l": c.low, "c": c.close} for c in idx]
        fv = {c.start_ms: c for c in fut}
        for x in b:
            f = fv.get(x["t"])
            x["v"] = (f.volume if f is not None else None)
            x["oi"] = (f.oi if f is not None else None)
        if len(b) < 3:
            out = {"underlying": u, "status": "WARMING UP", "note": "Needs at least 3 closed 1-minute bars.", "bars": len(b)}
            st.latest = out
            return out
        self._advance_shadows(st, b[-1])
        m = self._measures(u, b)
        setups = [self._detect(sid, name, cat, pri, comps, u, b, m) for sid, name, cat, pri, comps in STRATEGIES]
        out = self._compose(u, b, m, setups, regime, forecasts, catching_up)
        for s in setups:
            if s["state"] == "TRIGGERED":
                st.log.append({"t": b[-1]["t"], "sid": s["sid"], "name": s["name"], "direction": s["direction"],
                               "score": s["score"], "strategy_score": s["strategy_score"], "permission": s["permission"],
                               "entry": s.get("entry"), "stop": s.get("stop"), "targets": s.get("targets"),
                               "catch_up": catching_up})
            if s["permission"] == "ELIGIBLE FOR VALIDATION" and s.get("entry") and s.get("stop"):
                if not any(x.sid == s["sid"] and x.result_r is None for x in st.shadows):
                    risk = abs(s["entry"] - s["stop"])
                    if risk > 0:
                        tgt = s["entry"] + s["direction"] * 2 * risk
                        st.shadows.append(Shadow(s["sid"], u, s["direction"], b[-1]["t"], s["entry"], s["stop"], tgt,
                                                 s["score"], risk))
        ok = {s["sid"]: s["direction"] for s in setups
              if s["state"] == "TRIGGERED" and s["permission"] == "ELIGIBLE FOR VALIDATION"}
        # still-triggered setups that turned eligible on this bar, after a first bar that was not eligible
        out["upgraded"] = [sid for sid, d in ok.items() if st.prev.get(sid) == "TRIGGERED"
                           and st.tried.get(sid) == (d, False)]
        for s in setups:
            if s["state"] != "TRIGGERED":
                st.tried.pop(s["sid"], None)
            else:
                was = st.tried.get(s["sid"])
                st.tried[s["sid"]] = (s["direction"], s["sid"] in ok or bool(was and was == (s["direction"], True)))
        out["new_events"] = self._events(st, u, b, setups, catching_up)
        out["shadow"] = self.shadow_stats(u)
        st.bars = b
        st.latest = out
        return out

    # ------------------------------------------------------------ alerts
    def _events(self, st: _State, u: str, b: list[dict], setups: list[dict], catching_up: bool) -> list[dict]:
        """Setup transitions worth an alert: a trigger, a trigger invalidated (stop level crossed),
        a setup starting to develop, and shadow outcomes. Identification only."""
        x, t = b[-1], b[-1]["t"] + 60_000
        new: list[dict] = []

        def ev(kind: str, s: dict, msg: str, sev: str) -> None:
            new.append({"t": t, "kind": kind, "sid": s["sid"], "name": s["name"], "underlying": u,
                        "direction": s.get("direction"), "severity": sev, "message": msg, "catch_up": catching_up})
        names = {sid: name for sid, name, *_ in STRATEGIES}
        for sid, a in list(st.armed.items()):
            d = a["direction"]
            crossed = (x["l"] <= a["stop"]) if d > 0 else (x["h"] >= a["stop"])
            if crossed:
                ev("INVALIDATED", {"sid": sid, "name": names[sid], "direction": d},
                   f"{sid} {names[sid]} ({'bullish' if d > 0 else 'bearish'}) invalidated: price crossed the "
                   f"stop level {a['stop']:.1f} set at {_ist(a['t']).strftime('%H:%M')}.", "P2")
                del st.armed[sid]
            elif x["t"] - a["t"] > 30 * 60_000:
                del st.armed[sid]                          # stale: the trigger is no longer in play
        for s in setups:
            was = st.prev.get(s["sid"])
            if s["state"] == "TRIGGERED" and s.get("stop"):
                prev_arm = st.armed.get(s["sid"])
                if was != "TRIGGERED" or (prev_arm and prev_arm["direction"] != s["direction"]):
                    tg = ", ".join(f"{v:.1f}" for v in s.get("targets") or [])
                    ev("TRIGGERED", s, f"{s['sid']} {s['name']} triggered {'bullish' if s['direction'] > 0 else 'bearish'} "
                       f"at {s['entry']:.1f}; stop {s['stop']:.1f}; targets {tg or '—'}; strategy score "
                       f"{s['strategy_score']:.0f}; {s['permission']}.", "P3")
                st.armed[s["sid"]] = {"t": x["t"], "direction": s["direction"], "stop": s["stop"], "entry": s["entry"]}
            elif s["state"] == "DEVELOPING" and was not in ("DEVELOPING", "TRIGGERED"):
                ev("DEVELOPING", s, f"{s['sid']} {s['name']} is developing: " + ("; ".join(s.get("evidence") or []) or "conditions forming") + ".", "INFO")
            st.prev[s["sid"]] = s["state"]
        for sh in st.closed:
            if sh.t1 == x["t"]:
                ev("SHADOW " + (sh.exit_reason or ""), {"sid": sh.sid, "name": names[sh.sid], "direction": sh.direction},
                   f"Shadow outcome {sh.sid}: {sh.exit_reason} at {sh.result_r:+.2f}R (no order placed).", "INFO")
        st.events.extend(new)
        return new

    # ------------------------------------------------------------ chart series
    @staticmethod
    def _series(b: list[dict]) -> dict[str, list]:
        """Per-bar overlays for the charts: session VWAP and ±1/±2 SD (futures volume), EMA 9/20."""
        e9, e20 = _ema([x["c"] for x in b], 9), _ema([x["c"] for x in b], 20)
        vw, sd = [], []
        pv = vv = pv2 = 0.0
        for x in b:
            v = x["v"] or 0
            tp = (x["h"] + x["l"] + x["c"]) / 3
            pv, vv, pv2 = pv + tp * v, vv + v, pv2 + tp * tp * v
            if vv > 0:
                m = pv / vv
                vw.append(round(m, 2))
                sd.append(round(math.sqrt(max(pv2 / vv - m * m, 0.0)), 2))
            else:
                vw.append(None)
                sd.append(None)
        return {"t": [x["t"] for x in b], "o": [x["o"] for x in b], "h": [x["h"] for x in b], "l": [x["l"] for x in b],
                "c": [x["c"] for x in b], "v": [x["v"] for x in b], "vwap": vw, "vwap_sd": sd,
                "ema9": [None if y is None else round(y, 2) for y in e9], "ema20": [None if y is None else round(y, 2) for y in e20]}

    # ------------------------------------------------------------ measures
    def _measures(self, u: str, b: list[dict]) -> dict[str, Any]:
        c = [x["c"] for x in b]
        vols = [x["v"] for x in b]
        has_vol = sum(1 for v in vols if v) >= max(3, len(b) // 2)
        m: dict[str, Any] = {"has_vol": has_vol}
        m["ema9"], m["ema20"] = _ema(c, 9)[-1], _ema(c, 20)[-1]
        m["atr14"], m["atr20"], m["atr50"] = _atr(b, 14), _atr(b, 20), _atr(b, 50)
        # VWAP and SD bands (index price weighted by futures volume)
        if has_vol:
            pv = vv = 0.0
            for x in b:
                v = x["v"] or 0
                tp = (x["h"] + x["l"] + x["c"]) / 3
                pv, vv = pv + tp * v, vv + v
            vw = pv / vv if vv else None
            if vw is not None:
                var = sum((x["v"] or 0) * (((x["h"] + x["l"] + x["c"]) / 3) - vw) ** 2 for x in b) / vv
                m["vwap"], m["vwap_sd"] = vw, math.sqrt(var)
            prev = [v for v in vols[-21:-1] if v]
            m["vol_avg20"] = sum(prev) / len(prev) if prev else None
            m["rvol"] = (vols[-1] / m["vol_avg20"]) if (vols[-1] and m["vol_avg20"]) else None
        # structure
        hs, ls = _swings(b)
        m["swing_highs"], m["swing_lows"] = hs[-3:], ls[-3:]
        trend = "RANGE"
        if len(hs) >= 2 and len(ls) >= 2:
            if hs[-1][1] > hs[-2][1] and ls[-1][1] > ls[-2][1]:
                trend = "BULLISH"
            elif hs[-1][1] < hs[-2][1] and ls[-1][1] < ls[-2][1]:
                trend = "BEARISH"
        m["structure"] = trend
        # opening ranges
        d0 = _ist(b[0]["t"]).replace(hour=9, minute=15, second=0, microsecond=0)
        open_ms = int(d0.timestamp() * 1000)
        for n in (5, 15):
            rng = [x for x in b if open_ms <= x["t"] < open_ms + n * 60_000]
            m[f"or{n}"] = ({"high": max(x["h"] for x in rng), "low": min(x["l"] for x in rng)}
                           if len(rng) >= n and b[-1]["t"] >= open_ms + n * 60_000 else None)
        # previous completed 15-minute bucket
        cur = (b[-1]["t"] - open_ms) // 900_000
        prev15 = [x for x in b if (x["t"] - open_ms) // 900_000 == cur - 1]
        m["prev15"] = {"high": max(x["h"] for x in prev15), "low": min(x["l"] for x in prev15)} if prev15 else None
        # approximate volume profile
        m["profile"] = self._profile(u, b) if has_vol else None
        # futures OI change over 15 bars
        ois = [x["oi"] for x in b[-16:] if x["oi"]]
        m["oi_chg_pct"] = (100 * (ois[-1] - ois[0]) / ois[0]) if len(ois) >= 2 and ois[0] else None
        v15 = [x["v"] for x in b[-15:] if x["v"]]
        v15p = [x["v"] for x in b[-30:-15] if x["v"]]
        m["vol_chg_pct"] = (100 * (sum(v15) / len(v15) / (sum(v15p) / len(v15p)) - 1)) if v15 and v15p else None
        return m

    def _profile(self, u: str, b: list[dict]) -> dict[str, Any] | None:
        step = BIN.get(u, 10.0)
        hist: dict[float, float] = {}
        for x in b:
            v = x["v"] or 0
            if v <= 0:
                continue
            lo, hi = math.floor(x["l"] / step) * step, math.floor(x["h"] / step) * step
            n = int(round((hi - lo) / step)) + 1
            for k in range(n):
                p = lo + k * step
                hist[p] = hist.get(p, 0) + v / n
        if len(hist) < 3:
            return None
        lv = sorted(hist)
        tot = sum(hist.values())
        poc = max(lv, key=lambda p: hist[p])
        i = j = lv.index(poc)
        acc = hist[poc]
        while acc < 0.7 * tot and (i > 0 or j < len(lv) - 1):
            a = hist[lv[i - 1]] if i > 0 else -1
            c = hist[lv[j + 1]] if j < len(lv) - 1 else -1
            if a >= c:
                i -= 1
                acc += a
            else:
                j += 1
                acc += c
        mean = tot / len(lv)
        hvn = [p for k, p in enumerate(lv) if 0 < k < len(lv) - 1 and hist[p] >= hist[lv[k - 1]] and hist[p] >= hist[lv[k + 1]] and hist[p] > 1.2 * mean]
        lvn = [p for k, p in enumerate(lv) if 0 < k < len(lv) - 1 and hist[p] <= hist[lv[k - 1]] and hist[p] <= hist[lv[k + 1]] and hist[p] < 0.5 * mean]
        return {"poc": poc + step / 2, "vah": lv[j] + step, "val": lv[i], "hvn": [p + step / 2 for p in hvn],
                "lvn": [p + step / 2 for p in lvn], "bin": step, "approx": True}

    # ------------------------------------------------------------ detectors
    def _detect(self, sid: str, name: str, cat: str, pri: str, comps: tuple, u: str, b: list[dict], m: dict) -> dict[str, Any]:
        s: dict[str, Any] = {"sid": sid, "name": name, "category": cat, "priority": pri, "components": list(comps),
                             "state": "NOT PRESENT", "direction": 0, "evidence": [], "contra": [], "validation": "UNVALIDATED"}
        x, p = b[-1], b[-2]
        atr = m["atr14"] or max(x["h"] - x["l"], 1e-9)
        bull, bear = x["c"] > x["o"], x["c"] < x["o"]
        vwap, prof = m.get("vwap"), m.get("profile")
        avg = m.get("vol_avg20")

        def trig(direction: int, entry: float, stop: float, targets: list[float], trigger: str, invalid: str) -> None:
            s.update(state="TRIGGERED", direction=direction, entry=round(entry, 2), stop=round(stop, 2),
                     targets=[round(t, 2) for t in targets if t is not None], trigger=trigger, invalidation=invalid)

        if sid == "SC07":
            s.update(state="UNAVAILABLE", note="Needs trade-side (aggressor) data; the DhanHQ feed has none, so CVD is not estimated.")
            return self._score(s, m, x)
        if sid == "SC01" and m.get("prev15"):
            lo, hi = m["prev15"]["low"], m["prev15"]["high"]
            recent = b[-3:]
            sw_l = min(recent, key=lambda y: y["l"])
            sw_h = max(recent, key=lambda y: y["h"])
            if sw_l["l"] < lo and x["c"] > lo and bull:
                spike = bool(avg and sw_l["v"] and sw_l["v"] >= P["sweep_vol_mult"] * avg)
                s["evidence"] += [f"swept previous 15-min low {lo:.1f} to {sw_l['l']:.1f}", "closed back above it"]
                (s["evidence"] if spike else s["contra"]).append(f"sweep-bar volume {'≥' if spike else '<'} 2× 20-bar average")
                if spike:
                    r = x["h"] - sw_l["l"]
                    trig(1, x["h"], sw_l["l"], [x["h"] + r, vwap if vwap and vwap > x["h"] else None,
                                                min([h for h in (prof or {}).get("hvn", []) if h > x["h"]], default=None)],
                         f"buy above rejection candle high {x['h']:.1f}", f"acceptance below swept low {lo:.1f}")
                else:
                    s["state"] = "DEVELOPING"
            elif sw_h["h"] > hi and x["c"] < hi and bear:
                spike = bool(avg and sw_h["v"] and sw_h["v"] >= P["sweep_vol_mult"] * avg)
                s["evidence"] += [f"swept previous 15-min high {hi:.1f} to {sw_h['h']:.1f}", "closed back below it"]
                (s["evidence"] if spike else s["contra"]).append(f"sweep-bar volume {'≥' if spike else '<'} 2× 20-bar average")
                if spike:
                    r = sw_h["h"] - x["l"]
                    trig(-1, x["l"], sw_h["h"], [x["l"] - r, vwap if vwap and vwap < x["l"] else None,
                                                 max([h for h in (prof or {}).get("hvn", []) if h < x["l"]], default=None)],
                         f"sell below rejection candle low {x['l']:.1f}", f"acceptance above swept high {hi:.1f}")
                else:
                    s["state"] = "DEVELOPING"
        elif sid == "SC02":
            if not prof:
                s.update(state="UNAVAILABLE", note="No futures volume for a profile yet.")
            else:
                for lvn in prof["lvn"]:
                    for d in (1, -1):
                        if (p["c"] - lvn) * d < 0 < (x["c"] - lvn) * d:
                            s["evidence"].append(f"closed {'above' if d > 0 else 'below'} LVN {lvn:.1f} (approx. profile)")
                            ok_v = (m.get("rvol") or 0) > P["rvol_breakout"]
                            ok_a = bool(m["atr14"] and m["atr20"] and m["atr14"] > P["atr_expansion"] * m["atr20"])
                            (s["evidence"] if ok_v else s["contra"]).append(f"RVOL {m.get('rvol') or 0:.2f} vs 1.5")
                            (s["evidence"] if ok_a else s["contra"]).append("ATR(14) > 1.2 × ATR(20)" if ok_a else "no ATR expansion")
                            if ok_v and ok_a:
                                nxt = [h for h in prof["hvn"] if (h - x["c"]) * d > 0]
                                e, st_ = (x["h"], x["l"]) if d > 0 else (x["l"], x["h"])
                                tgt = (min(nxt) if d > 0 else max(nxt)) if nxt else e + d * 2 * abs(e - st_)
                                trig(d, e, st_, [tgt], f"{'buy above' if d > 0 else 'sell below'} breakout candle {e:.1f}",
                                     f"close back {'below' if d > 0 else 'above'} LVN {lvn:.1f}")
                            else:
                                s["state"] = "DEVELOPING"
                            break
                    if s["state"] != "NOT PRESENT":
                        break
        elif sid == "SC03" and vwap and m["ema9"] and m["ema20"]:
            for d in (1, -1):
                aligned = (m["ema9"] - m["ema20"]) * d > 0 and (m["ema20"] - vwap) * d > 0
                if not aligned or m["structure"] != ("BULLISH" if d > 0 else "BEARISH"):
                    continue
                pull = b[-6:-1]
                touched = any((y["l"] <= max(vwap, m["ema20"]) * 1.0005) if d > 0 else (y["h"] >= min(vwap, m["ema20"]) * 0.9995) for y in pull)
                if not touched:
                    s.update(state="DEVELOPING", direction=d, evidence=[f"9 EMA {'>' if d > 0 else '<'} 20 EMA {'>' if d > 0 else '<'} VWAP", f"{m['structure'].lower()} structure", "waiting for a pullback to VWAP or 20 EMA"])
                    break
                pv = [y["v"] for y in pull if y["v"]]
                before = [y["v"] for y in b[-16:-6] if y["v"]]
                contracting = bool(pv and before and sum(pv) / len(pv) < sum(before) / len(before))
                resume = (x["c"] > p["h"]) if d > 0 else (x["c"] < p["l"])
                s["evidence"] += [f"9 EMA {'>' if d > 0 else '<'} 20 EMA {'>' if d > 0 else '<'} VWAP", "pulled back to VWAP/20 EMA"]
                (s["evidence"] if contracting else s["contra"]).append("pullback volume contracted" if contracting else "pullback volume did not contract")
                if resume:
                    sw = min(y["l"] for y in b[-6:]) if d > 0 else max(y["h"] for y in b[-6:])
                    e = x["h"] if d > 0 else x["l"]
                    prev_sw = [h for _, h in (m["swing_highs"] if d > 0 else m["swing_lows"]) if (h - e) * d > 0]
                    tgt = prev_sw[-1] if prev_sw else e + d * 2.5 * abs(e - sw)
                    trig(d, e, sw, [tgt, e + d * 2.5 * abs(e - sw)], f"{'buy above' if d > 0 else 'sell below'} signal candle {e:.1f}",
                         f"close {'below' if d > 0 else 'above'} pullback swing {sw:.1f}")
                else:
                    s.update(state="DEVELOPING", direction=d)
                break
        elif sid == "SC04":
            for n in (5, 15):
                orr = m.get(f"or{n}")
                if not orr:
                    continue
                for d, lvl in ((1, orr["high"]), (-1, orr["low"])):
                    if (p["c"] - lvl) * d <= 0 < (x["c"] - lvl) * d:
                        vok = bool(avg and x["v"] and x["v"] >= P["orb_vol_mult"] * avg)
                        s["evidence"].append(f"closed {'above' if d > 0 else 'below'} the {n}-min opening range {'high' if d > 0 else 'low'} {lvl:.1f}")
                        (s["evidence"] if vok else s["contra"]).append(f"breakout volume {'≥' if vok else '<'} 1.5× average")
                        if vok:
                            mid = (orr["high"] + orr["low"]) / 2
                            e = x["h"] if d > 0 else x["l"]
                            stop = max(mid, x["l"]) if d > 0 else min(mid, x["h"])
                            r = abs(e - stop)
                            trig(d, e, stop, [e + d * 1.5 * r, e + d * 3 * r], f"{'buy above' if d > 0 else 'sell below'} breakout candle {e:.1f} ({n}-min range)",
                                 f"close back inside the {n}-min opening range")
                            s["or_minutes"] = n
                        else:
                            s.update(state="DEVELOPING", direction=d)
                        break
                if s["state"] == "TRIGGERED":
                    break
        elif sid == "SC05":
            if not prof:
                s.update(state="UNAVAILABLE", note="No futures volume for a profile yet.")
            else:
                poc = prof["poc"]
                near = any(y["l"] <= poc + 0.1 * atr and y["h"] >= poc - 0.1 * atr for y in b[-3:])
                if near:
                    for d in (1, -1):
                        if (x["c"] - poc) * d > 0.15 * atr and ((bull and d > 0) or (bear and d < 0)):
                            e = x["h"] if d > 0 else x["l"]
                            stop = (min(y["l"] for y in b[-3:]) if d > 0 else max(y["h"] for y in b[-3:]))
                            tgt = prof["vah"] if d > 0 else prof["val"]
                            s["evidence"] += [f"tested POC {poc:.1f} (approx.) and rejected it", "no acceptance through POC"]
                            s["contra"].append("delta shift unavailable (no aggressor data)")
                            if (tgt - e) * d > 0:
                                trig(d, e, stop, [tgt], f"{'buy above' if d > 0 else 'sell below'} rejection candle {e:.1f}", f"acceptance back through POC {poc:.1f}")
                            else:
                                s.update(state="DEVELOPING", direction=d)
                            break
        elif sid == "SC06" and vwap and m.get("vwap_sd"):
            sd = m["vwap_sd"]
            expanding = bool(m["atr14"] and m["atr50"] and m["atr14"] > P["atr_expansion"] * m["atr50"])
            for d, band in ((-1, vwap + 2 * sd), (1, vwap - 2 * sd)):
                stretched = any((y["h"] >= band) if d < 0 else (y["l"] <= band) for y in b[-3:])
                if not stretched:
                    continue
                s["evidence"].append(f"price reached VWAP {'+' if d < 0 else '−'}2 SD ({band:.1f})")
                if expanding or m["structure"] == ("BULLISH" if d < 0 else "BEARISH"):
                    s["contra"].append("strong directional expansion: do not fade")
                    s.update(state="DEVELOPING", direction=d)
                    break
                rev = (bear and x["c"] < p["c"]) if d < 0 else (bull and x["c"] > p["c"])
                if rev:
                    e = x["l"] if d < 0 else x["h"]
                    stop = max(y["h"] for y in b[-3:]) if d < 0 else min(y["l"] for y in b[-3:])
                    trig(d, e, stop, [vwap], f"{'sell below' if d < 0 else 'buy above'} reversal candle {e:.1f}", "new extreme beyond the band")
                else:
                    s.update(state="DEVELOPING", direction=d)
                break
        elif sid == "SC08" and m["atr14"] and len(b) >= 40:
            box = b[-16:-1]
            hi, lo = max(y["h"] for y in box), min(y["l"] for y in box)
            atr_then = _atr(b[:-15], 14)
            quiet_v = [y["v"] for y in box if y["v"]]
            compressed = (hi - lo) < 3 * (atr_then or m["atr14"]) and atr_then is not None and m["atr50"] is not None and atr_then < m["atr50"]
            if compressed:
                for d, lvl in ((1, hi), (-1, lo)):
                    if (x["c"] - lvl) * d > 0:
                        vok = bool(avg and x["v"] and quiet_v and x["v"] >= 1.5 * (sum(quiet_v) / len(quiet_v)))
                        s["evidence"] += [f"15-bar compression {lo:.1f}–{hi:.1f}", f"broke {'above' if d > 0 else 'below'} the range"]
                        (s["evidence"] if vok else s["contra"]).append("volume expanded" if vok else "no volume expansion")
                        if vok and m["atr14"] > (atr_then or 0):
                            e = x["h"] if d > 0 else x["l"]
                            stop = lo if d > 0 else hi
                            trig(d, e, stop, [e + d * 1.5 * m["atr14"], e + d * 2 * m["atr14"]], f"{'buy above' if d > 0 else 'sell below'} breakout candle {e:.1f}",
                                 "close back inside the compression range")
                        else:
                            s.update(state="DEVELOPING", direction=d)
                        break
        elif sid == "SC09" and m["atr14"] and len(b) >= 10:
            # Order block (explicit rule): the last opposite-colour candle before a displacement candle whose
            # body is at least 1.5 x ATR(14), within the last 30 bars. A price-action label, not proof of orders.
            for i in range(len(b) - 2, max(len(b) - 31, 1), -1):
                y = b[i]
                body = abs(y["c"] - y["o"])
                if body < 1.5 * m["atr14"]:
                    continue
                d = 1 if y["c"] > y["o"] else -1
                ob = next((b[j] for j in range(i - 1, max(i - 6, -1), -1) if (b[j]["c"] - b[j]["o"]) * d < 0), None)
                if ob is None:
                    break
                zl, zh = ob["l"], ob["h"]
                revisit = (x["l"] <= zh and x["c"] > zh and bull) if d > 0 else (x["h"] >= zl and x["c"] < zl and bear)
                s["evidence"].append(f"{'bullish' if d > 0 else 'bearish'} displacement at {_ist(y['t']).strftime('%H:%M')} from zone {zl:.1f}–{zh:.1f}")
                if revisit:
                    e = x["h"] if d > 0 else x["l"]
                    stop = zl if d > 0 else zh
                    sw = [h for _, h in (m["swing_highs"] if d > 0 else m["swing_lows"]) if (h - e) * d > 0]
                    trig(d, e, stop, [sw[-1] if sw else e + d * 2 * abs(e - stop)], f"{'buy above' if d > 0 else 'sell below'} rejection {e:.1f}",
                         f"close {'below' if d > 0 else 'above'} the zone")
                else:
                    s.update(state="DEVELOPING", direction=d)
                break
        elif sid == "SC10":
            if m.get("oi_chg_pct") is None:
                s.update(state="UNAVAILABLE", note="No futures OI yet.")
            else:
                hi15, lo15 = max(y["h"] for y in b[-16:-1]), min(y["l"] for y in b[-16:-1])
                for d, lvl in ((1, hi15), (-1, lo15)):
                    if (x["c"] - lvl) * d > 0:
                        oi_ok = m["oi_chg_pct"] >= P["oi_build_pct"]
                        v_ok = (m.get("vol_chg_pct") or 0) >= P["oi_vol_pct"]
                        label = ("long" if d > 0 else "short") + " build-up hypothesis" if m["oi_chg_pct"] > 0 else ("short covering" if d > 0 else "long unwinding") + " hypothesis"
                        s["evidence"] += [f"new 15-bar {'high' if d > 0 else 'low'}", f"futures OI {m['oi_chg_pct']:+.2f}% over 15 bars ({label})"]
                        (s["evidence"] if oi_ok else s["contra"]).append(f"OI change {'≥' if oi_ok else '<'} {P['oi_build_pct']:.0f}% research threshold")
                        (s["evidence"] if v_ok else s["contra"]).append(f"volume {m.get('vol_chg_pct') or 0:+.0f}% vs previous 15 bars")
                        if oi_ok and v_ok:
                            e = x["h"] if d > 0 else x["l"]
                            sw = [h for _, h in (m["swing_lows"] if d > 0 else m["swing_highs"])]
                            stop = sw[-1] if sw else (lo15 if d > 0 else hi15)
                            trig(d, e, stop, [e + d * 3 * abs(e - stop)], f"{'buy above' if d > 0 else 'sell below'} breakout candle {e:.1f}",
                                 "OI and price contradict the thesis")
                        else:
                            s.update(state="DEVELOPING", direction=d)
                        break
        return self._score(s, m, x)

    # ------------------------------------------------------------ scoring
    def _components(self, d: int, s: dict, m: dict, x: dict) -> dict[str, float | None]:
        vw, prof = m.get("vwap"), m.get("profile")
        c: dict[str, float | None] = {"delta": None}
        sweep = s["sid"] == "SC01" and s["state"] == "TRIGGERED"
        aligned = m["structure"] == ("BULLISH" if d > 0 else "BEARISH")
        c["structure"] = 1.0 if (sweep or (aligned and s["state"] == "TRIGGERED")) else 0.5 if aligned or s["state"] == "TRIGGERED" else 0.0
        rv = m.get("rvol")
        c["volume"] = None if not m["has_vol"] or rv is None else (1.0 if rv >= 2 else 0.75 if rv >= 1.5 else 0.5 if rv >= 1.2 else 0.0)
        if prof is None:
            c["profile"] = None
        else:
            px = x["c"]
            near_lvn = any(abs(px - l) <= prof["bin"] * 1.5 for l in prof["lvn"])
            edge = (px >= prof["vah"] and d > 0) or (px <= prof["val"] and d < 0)
            c["profile"] = 1.0 if near_lvn or (s["sid"] == "SC05" and s["state"] == "TRIGGERED") else 0.5 if edge else 0.0
        if vw is None:
            c["vwap"] = None
        elif s["sid"] == "SC06":
            c["vwap"] = 1.0 if s["state"] == "TRIGGERED" else 0.5
        else:
            e9, e20 = m.get("ema9"), m.get("ema20")
            stack = e9 is not None and e20 is not None and (e9 - e20) * d > 0 and (e20 - vw) * d > 0
            c["vwap"] = 1.0 if stack else 0.5 if (x["c"] - vw) * d > 0 else 0.0
        oc = m.get("oi_chg_pct")
        c["oi"] = None if oc is None else (1.0 if oc >= P["oi_build_pct"] else 0.5 if oc > 0 else 0.0)
        return c

    def _score(self, s: dict, m: dict, x: dict) -> dict:
        d = s["direction"] or (1 if x["c"] >= (m.get("vwap") or x["c"]) else -1)
        comp = self._components(d, s, m, x)
        avail = {k: v for k, v in comp.items() if v is not None}
        cov = sum(WEIGHTS[k] for k in avail)
        s["score"] = round(100 * sum(WEIGHTS[k] * v for k, v in avail.items()) / cov, 1) if cov else 0.0
        s["coverage"] = cov
        rel = [k for k in s["components"] if comp.get(k) is not None]
        rw = sum(WEIGHTS[k] for k in rel)
        s["strategy_score"] = round(100 * sum(WEIGHTS[k] * comp[k] for k in rel) / rw, 1) if rw else 0.0
        s["strategy_coverage"] = round(100 * rw / sum(WEIGHTS[k] for k in s["components"])) if s["components"] else 0
        s["component_values"] = {k: (None if v is None else round(v, 2)) for k, v in comp.items()}
        if s.get("entry") and s.get("stop") and s.get("targets"):
            risk = abs(s["entry"] - s["stop"])
            s["rr"] = round(abs(s["targets"][0] - s["entry"]) / risk, 2) if risk else None
        return s

    # ------------------------------------------------------------ output
    def _compose(self, u: str, b: list[dict], m: dict, setups: list[dict], regime: dict | None,
                 forecasts: list | None, catching_up: bool) -> dict[str, Any]:
        now = _ist(b[-1]["t"] + 60_000)
        sess = next((n for n, a, z in SESSIONS if a <= now.time() <= z), None)
        for s in setups:
            score = s["strategy_score"]
            cls = ("Exceptional confluence candidate" if score >= 90 else "High-confluence candidate" if score >= 85 else
                   "A-grade candidate" if score >= 75 else "Developing" if score >= 60 else "Weak")
            if s.get("strategy_coverage", 0) < 70 and score >= 75:
                cls = "Developing"
            s["classification"] = cls
            if s["state"] == "UNAVAILABLE":
                perm = "UNAVAILABLE"
            elif s["state"] != "TRIGGERED":
                perm = "OBSERVE" if s["state"] == "DEVELOPING" else "NO TRADE"
            elif cls in ("Weak",):
                perm = "REJECTED"
            elif cls == "Developing" or sess is None or (s.get("rr") or 0) < P["min_rr"] or catching_up:
                perm = "OBSERVE"
            else:
                perm = "ELIGIBLE FOR VALIDATION"
            s["permission"] = perm
            why = []
            if s["state"] == "TRIGGERED" and sess is None:
                why.append("outside the research session windows")
            if s["state"] == "TRIGGERED" and (s.get("rr") or 0) < P["min_rr"]:
                why.append(f"R:R {s.get('rr')} below {P['min_rr']}")
            if catching_up:
                why.append("old bar (catching up)")
            s["permission_notes"] = why
        rank = sorted([s for s in setups if s["state"] in ("TRIGGERED", "DEVELOPING")],
                      key=lambda s: (s["state"] == "TRIGGERED", s["strategy_score"]), reverse=True)
        primary = rank[0] if rank else None
        secondary = next((s for s in rank[1:] if s["direction"] == (primary or {}).get("direction")), None) if primary else None
        alternative = next((s for s in rank if primary and s["direction"] == -primary["direction"]), None)
        vol_state = None
        if m["atr14"] and m["atr50"]:
            r = m["atr14"] / m["atr50"]
            vol_state = "EXPANDING" if r > P["atr_expansion_universal"] else "CONTRACTING" if r < 0.85 else "STABLE"
        f30 = next((f for f in (forecasts or []) if getattr(f, "horizon_min", None) == 30), None)
        path = None
        if f30 is not None:
            path = {"horizon_min": 30, "p10": getattr(f30, "p10", None), "p50": getattr(f30, "p50", None),
                    "p90": getattr(f30, "p90", None), "status": f"{getattr(f30, 'status', '')} (ORACLE, uncalibrated)"}
        p = primary or {}
        d = p.get("direction", 0)
        return {
            "underlying": u, "status": "OK", "as_of_ms": b[-1]["t"] + 60_000, "bars": len(b), "session": sess or "Outside research windows",
            "market_regime": {"engine": (regime or {}).get("regime_name"), "ref": (regime or {}).get("regime_ref"),
                              "structure": m["structure"], "volatility": vol_state},
            "primary": p.get("sid"), "secondary": (secondary or {}).get("sid"), "alternative": (alternative or {}).get("sid"),
            "direction": "BULLISH" if d > 0 else "BEARISH" if d < 0 else "NEUTRAL",
            "evidence": p.get("evidence", []), "contradicting": p.get("contra", []),
            "entry_trigger": p.get("trigger"), "invalidation": p.get("invalidation"), "stop": p.get("stop"),
            "targets": p.get("targets"), "risk_reward": p.get("rr"), "expected_path": path,
            "options_structure": (None if not d else (("ATM CE" if d > 0 else "ATM PE") if u == "NIFTY" else
                                                     ("bull call spread (monthly)" if d > 0 else "bear put spread (monthly)"))
                                  + " — suggestion only; contract selection stays with the strategy engine"),
            "confidence": "NOT CALIBRATED (evidence score only)",
            "score": p.get("score"), "strategy_score": p.get("strategy_score"), "classification": p.get("classification"),
            "permission": p.get("permission", "NO TRADE"),
            "data_quality": {"price": "DhanHQ index ticks → 1-minute bars", "volume_oi": "near-month futures" if m["has_vol"] else "UNAVAILABLE",
                             "profile": "APPROXIMATE (1-minute bar volume spread over each bar's range)" if m.get("profile") else "UNAVAILABLE",
                             "rvol": "today's previous 20 bars; no time-of-day normalisation yet",
                             "delta": "UNAVAILABLE (no aggressor side in the DhanHQ feed)", "last_bar_ms": b[-1]["t"]},
            "levels": {"vwap": m.get("vwap"), "vwap_sd": m.get("vwap_sd"), "ema9": m.get("ema9"), "ema20": m.get("ema20"),
                       "atr14": m.get("atr14"), "atr20": m.get("atr20"), "atr50": m.get("atr50"), "rvol": m.get("rvol"),
                       "or5": m.get("or5"), "or15": m.get("or15"), "prev15": m.get("prev15"), "profile": m.get("profile"),
                       "oi_chg_15_pct": m.get("oi_chg_pct")},
            "setups": setups, "weights": WEIGHTS, "component_names": COMPONENT_NAMES,
            "rules": "Identification only: never places or authorises a paper order and never changes a risk setting. "
                     "Every setup is UNVALIDATED. Missing evidence is excluded and the score renormalised; coverage is shown.",
        }

    # ------------------------------------------------------------ shadow outcomes
    def _advance_shadows(self, st: _State, x: dict) -> None:
        late = _ist(x["t"] + 60_000).time() >= SQUARE_OFF
        for s in st.shadows:
            if s.result_r is not None or x["t"] <= s.t0:
                continue
            d = s.direction
            adverse = (s.entry - x["l"]) if d > 0 else (x["h"] - s.entry)
            fav = (x["h"] - s.entry) if d > 0 else (s.entry - x["l"])
            s.mae, s.mfe = max(s.mae, adverse / s.risk), max(s.mfe, fav / s.risk)
            hit_stop = (x["l"] <= s.stop) if d > 0 else (x["h"] >= s.stop)
            hit_tgt = (x["h"] >= s.target) if d > 0 else (x["l"] <= s.target)
            if hit_stop:                                   # stop first when both fall in one bar (conservative)
                s.result_r, s.exit_reason = -1.0, "STOP"
            elif hit_tgt:
                s.result_r, s.exit_reason = 2.0, "TARGET 2R"
            elif late:
                s.result_r, s.exit_reason = round(((x["c"] - s.entry) * d) / s.risk, 2), "SQUARE-OFF 15:20"
            if s.result_r is not None:
                s.t1 = x["t"]
                st.closed.append(s)
        st.shadows = [s for s in st.shadows if s.result_r is None]

    def shadow_stats(self, u: str) -> dict[str, Any]:
        st = self.st.get(u)
        if st is None:
            return {"by_strategy": [], "open": [], "closed": []}
        rows = []
        for sid, name, *_ in STRATEGIES:
            xs = [s for s in st.closed if s.sid == sid]
            if not xs:
                continue
            rs = [s.result_r for s in xs]
            gain, loss = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
            rows.append({"sid": sid, "name": name, "n": len(xs), "win_rate": round(100 * sum(1 for r in rs if r > 0) / len(xs), 1),
                         "expectancy_r": round(sum(rs) / len(xs), 2), "profit_factor": round(gain / loss, 2) if loss else None,
                         "avg_mae_r": round(sum(s.mae for s in xs) / len(xs), 2), "avg_mfe_r": round(sum(s.mfe for s in xs) / len(xs), 2)})
        conv = lambda s: {"sid": s.sid, "direction": s.direction, "t0": s.t0, "t1": s.t1, "entry": s.entry, "stop": s.stop,  # noqa: E731
                          "target": round(s.target, 2), "score": s.score, "result_r": s.result_r, "exit": s.exit_reason,
                          "mae_r": round(s.mae, 2), "mfe_r": round(s.mfe, 2)}
        return {"by_strategy": rows, "open": [conv(s) for s in st.shadows], "closed": [conv(s) for s in st.closed[-50:]][::-1],
                "note": "Shadow outcomes: what each ELIGIBLE setup would have done (stop −1R, target +2R, else marked at 15:20), "
                        "on index points before costs. No order was placed. Small samples mean nothing; see the spec's validation rules."}

    def view(self, u: str) -> dict[str, Any]:
        st = self.st.get(u)
        if st is None or st.latest is None:
            return {"underlying": u, "status": "WAITING", "note": "No closed 1-minute bar yet."}
        out = {**st.latest, "log": list(st.log)[-100:][::-1], "shadow": self.shadow_stats(u),
               "events": list(st.events)[-100:][::-1]}
        out.pop("new_events", None)
        if st.bars:
            out["series"] = self._series(st.bars)
            out["commentary"] = commentary(out)
            out["setup_commentary"] = {x["sid"]: setup_lines(x, out) for x in out.get("setups") or []}
            out["summary"] = summary_lines(out)
        return out


def _f(v: Any, d: int = 1) -> str:
    return "—" if v is None else f"{v:,.{d}f}"


def commentary(v: dict[str, Any]) -> list[dict[str, Any]]:
    """Plain-language reading of the current scalping state (interpretation, never an instruction)."""
    L = v.get("levels") or {}
    ser = v.get("series") or {}
    px = (ser.get("c") or [None])[-1]
    out: list[dict[str, Any]] = []

    def line(label: str, text: str, tone: str = "neutral", sid: str | None = None) -> None:
        out.append({"label": label, "text": text, "tone": tone, **({"sid": sid} if sid else {})})
    if px is None:
        return out
    vw, sd = L.get("vwap"), L.get("vwap_sd")
    if vw:
        z = (px - vw) / sd if sd else None
        line("VWAP", f"Price {_f(px)} is {_f(abs(px - vw))} points {'above' if px >= vw else 'below'} VWAP {_f(vw)}"
             + (f" ({_f(z, 2)} SD)." if z is not None else "."), "pos" if px >= vw else "neg")
    else:
        line("VWAP", "VWAP is unavailable: no futures volume yet.", "warn")
    st = (v.get("market_regime") or {}).get("structure")
    if st:
        line("Structure", f"Swing structure is {st.lower()}; volatility {(v.get('market_regime') or {}).get('volatility') or 'not measured yet'}.",
             "pos" if st == "BULLISH" else "neg" if st == "BEARISH" else "neutral")
    if L.get("rvol") is not None:
        r = L["rvol"]
        line("Participation", f"Last bar volume is {_f(r, 2)}× the 20-bar average"
             + (" (strong participation)." if r >= 1.5 else " (normal)." if r >= 0.8 else " (thin)."), "pos" if r >= 1.5 else "neutral" if r >= 0.8 else "warn")
    for nm, k in (("5-minute", "or5"), ("15-minute", "or15")):
        o = L.get(k)
        if o:
            where = "above" if px > o["high"] else "below" if px < o["low"] else "inside"
            line("Opening range", f"Price is {where} the {nm} opening range {_f(o['low'], 0)}–{_f(o['high'], 0)}.",
                 "pos" if where == "above" else "neg" if where == "below" else "neutral")
            break
    pr = L.get("profile")
    if pr:
        line("Profile", f"Approximate POC {_f(pr['poc'], 0)}, value area {_f(pr['val'], 0)}–{_f(pr['vah'], 0)}; price is "
             + ("inside value." if pr["val"] <= px <= pr["vah"] else "above value." if px > pr["vah"] else "below value."), "neutral")
    for s in v.get("setups") or []:
        if s["state"] == "TRIGGERED":
            line(s["sid"], f"{s['name']} TRIGGERED {'bullish' if s['direction'] > 0 else 'bearish'}: entry {_f(s.get('entry'))}, "
                 f"stop {_f(s.get('stop'))}, R:R {_f(s.get('rr'), 2)}, strategy score {_f(s.get('strategy_score'), 0)} → {s['permission']}"
                 + (f" ({'; '.join(s.get('permission_notes') or [])})" if s.get("permission_notes") else "") + ".",
                 "pos" if s["permission"] == "ELIGIBLE FOR VALIDATION" else "warn", s["sid"])
        elif s["state"] == "DEVELOPING":
            line(s["sid"], f"{s['name']} developing: " + ("; ".join(s.get("evidence") or []) or "conditions forming")
                 + (f". Against it: {'; '.join(s.get('contra') or [])}" if s.get("contra") else "") + ".", "warn", s["sid"])
    if not any(s["state"] in ("TRIGGERED", "DEVELOPING") for s in v.get("setups") or []):
        line("Setups", "None of the ten setups is developing or triggered on the last closed bar.", "neutral")
    return out



WHAT = {
    "SC01": "Looks for a quick sweep beyond the previous 15-minute high or low that closes back inside on a volume spike, then trades the reversal.",
    "SC02": "Looks for price leaving a low-volume node (LVN) with expanding range and volume, expecting a fast move to the next high-volume node.",
    "SC03": "In a trend (9 EMA > 20 EMA > VWAP, or the reverse), waits for a pullback to VWAP or the 20 EMA and a rejection candle to rejoin the trend.",
    "SC04": "Trades a close beyond the 5- or 15-minute opening range with volume, in the direction of the break.",
    "SC05": "Fades a test of the point of control (POC) that is rejected, back toward the value-area edge.",
    "SC06": "Fades a stretch to VWAP ±2 standard deviations once momentum stalls, targeting a return toward VWAP.",
    "SC07": "Needs cumulative delta (buy vs sell aggression), which the DhanHQ feed does not provide.",
    "SC08": "Waits for a tight, low-volume squeeze and trades the first expansion bar out of it.",
    "SC09": "Marks the zone a strong displacement candle started from (order block) and trades the first retest of it.",
    "SC10": "Looks for a new 15-bar high or low together with a futures OI build-up (long or short build-up).",
}


def setup_lines(s: dict[str, Any], v: dict[str, Any]) -> list[dict[str, Any]]:
    """Real-time reading of one setup: what it looks for, where it stands, what would change it."""
    L = v.get("levels") or {}
    px = ((v.get("series") or {}).get("c") or [None])[-1]
    tone = {"TRIGGERED": "pos", "DEVELOPING": "warn"}.get(s["state"], "neutral")
    d = "bullish" if s.get("direction", 0) > 0 else "bearish" if s.get("direction", 0) < 0 else ""
    out = [{"label": "Looks for", "text": WHAT.get(s["sid"], s["name"]), "tone": "neutral"}]
    if s["state"] == "UNAVAILABLE":
        out.append({"label": "Status", "text": f"Unavailable: {s.get('note') or 'data missing'}", "tone": "warn"})
        return out
    st = {"TRIGGERED": f"TRIGGERED {d}", "DEVELOPING": f"developing {d}".strip(), "NOT PRESENT": "not present on the last bar"}[s["state"]]
    out.append({"label": "Status", "text": f"{st}; strategy score {_f(s.get('strategy_score'), 0)} with {s.get('strategy_coverage', 0)}% of its "
                                           f"evidence available → {s.get('permission')}.", "tone": tone})
    if s.get("evidence"):
        out.append({"label": "For", "text": "; ".join(s["evidence"]) + ".", "tone": "pos" if s["state"] != "NOT PRESENT" else "neutral"})
    if s.get("contra"):
        out.append({"label": "Against", "text": "; ".join(s["contra"]) + ".", "tone": "warn"})
    if s["state"] == "TRIGGERED" and s.get("entry"):
        out.append({"label": "Plan", "text": f"Entry {_f(s['entry'])}, stop {_f(s.get('stop'))}, targets "
                                             f"{', '.join(_f(t) for t in s.get('targets') or []) or '—'}, R:R {_f(s.get('rr'), 2)}"
                                             + (f"; {'; '.join(s.get('permission_notes') or [])}" if s.get("permission_notes") else "") + ".",
                    "tone": "pos"})
    # what to watch, per setup
    w = None
    if px is not None:
        if s["sid"] == "SC01" and L.get("prev15"):
            w = f"previous 15-min high {_f(L['prev15']['high'])} ({_f(L['prev15']['high'] - px)} pts away) and low {_f(L['prev15']['low'])} ({_f(px - L['prev15']['low'])} pts away)"
        elif s["sid"] == "SC04":
            o = L.get("or15") or L.get("or5")
            if o:
                w = f"opening range {_f(o['low'], 0)}–{_f(o['high'], 0)}; price {_f(px)} is " + ("above" if px > o["high"] else "below" if px < o["low"] else "inside")
        elif s["sid"] in ("SC03", "SC06", "SC08") and L.get("vwap"):
            sd = L.get("vwap_sd") or 0
            w = f"VWAP {_f(L['vwap'])} (±2 SD {_f(L['vwap'] - 2 * sd)}–{_f(L['vwap'] + 2 * sd)}); price is {_f(px - L['vwap'])} pts from VWAP"
        elif s["sid"] in ("SC02", "SC05") and L.get("profile"):
            pr = L["profile"]
            w = f"POC {_f(pr['poc'], 0)}, value area {_f(pr['val'], 0)}–{_f(pr['vah'], 0)} (approx.)"
        elif s["sid"] == "SC10" and L.get("oi_chg_15_pct") is not None:
            w = f"futures OI {_f(L['oi_chg_15_pct'], 2)}% over 15 bars (the spec wants a 10% build-up)"
    if s.get("invalidation"):
        out.append({"label": "Invalid if", "text": s["invalidation"], "tone": "neutral"})
    if w:
        out.append({"label": "Watch", "text": w + ".", "tone": "neutral"})
    ev = next((e for e in v.get("events") or [] if e["sid"] == s["sid"] and e["kind"] in ("TRIGGERED", "INVALIDATED")), None)
    if ev:
        out.append({"label": "Last alert", "text": f"{_ist(ev['t']).strftime('%H:%M')} {ev['message']}", "tone": "pos" if ev["kind"] == "TRIGGERED" else "warn"})
    return out


def summary_lines(v: dict[str, Any]) -> list[dict[str, Any]]:
    """One consolidated reading of all ten setups."""
    ss = v.get("setups") or []
    trig = [s for s in ss if s["state"] == "TRIGGERED"]
    dev = [s for s in ss if s["state"] == "DEVELOPING"]
    na = [s for s in ss if s["state"] == "UNAVAILABLE"]
    bull = sum(1 for s in trig + dev if s.get("direction", 0) > 0)
    bear = sum(1 for s in trig + dev if s.get("direction", 0) < 0)
    lean = "bullish" if bull > bear else "bearish" if bear > bull else "balanced"
    elig = [s for s in trig if s.get("permission") == "ELIGIBLE FOR VALIDATION"]
    out = [{"label": "Summary", "tone": "pos" if lean == "bullish" and (trig or dev) else "neg" if lean == "bearish" and (trig or dev) else "neutral",
            "text": f"{len(trig)} triggered, {len(dev)} developing, {len(ss) - len(trig) - len(dev) - len(na)} not present and {len(na)} unavailable. "
                    f"Active setups lean {lean} ({bull} bullish, {bear} bearish). "
                    + (f"Eligible for validation now: {', '.join(s['sid'] for s in elig)}." if elig else "Nothing is eligible for validation right now.")}]
    for s in trig:
        out.append({"label": s["sid"], "tone": "pos" if s.get("permission") == "ELIGIBLE FOR VALIDATION" else "warn",
                    "text": f"{s['name']}: triggered {'bullish' if s['direction'] > 0 else 'bearish'} at {_f(s.get('entry'))}, stop {_f(s.get('stop'))} → {s['permission']}."})
    for s in dev:
        out.append({"label": s["sid"], "tone": "warn", "text": f"{s['name']}: developing; " + ("; ".join(s.get("evidence") or []) or "conditions forming") + "."})
    if na:
        out.append({"label": "Unavailable", "tone": "warn",
                    "text": "; ".join(f"{s['sid']} ({s.get('note') or 'data missing'})" for s in na)})
    sess = v.get("session")
    out.append({"label": "Session", "tone": "neutral",
                "text": f"{sess}. Regime engine: {(v.get('market_regime') or {}).get('engine') or '—'}; scalping structure "
                        f"{((v.get('market_regime') or {}).get('structure') or '—').lower()}. Identification only, no orders."})
    return out
