"""P05 — 20-regime rule classifier with a ten-dimension state vector (spec 4.1).

The rule classifier is the v1 champion. Thresholds are configuration starting
values, and every ambiguity resolved here follows the Score Data Dictionary
defaults (cited inline as SDD).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from ..common.enums import Regime
from ..common.score_display import regime_display
from ..config import Config
from ..p04_features.features import FeatureSet

CLASSIFIER_VERSION = "rule-1.0.0"

BULL_DIRS = {"STRONG_BULL", "BULL", "WEAK_BULL"}
BEAR_DIRS = {"STRONG_BEAR", "BEAR", "WEAK_BEAR"}
BULLISH_REGIMES = {1, 2, 3, 4, 5, 6, 18}
BEARISH_REGIMES = {7, 8, 9, 10, 11, 12, 19}


@dataclass
class RegimeState:
    underlying: str
    as_of_ms: int
    regime_code: int | None
    regime_name: str
    status: str
    dimensions: dict[str, str]
    composite_D: float | None
    confidence: float
    confidence_band: str
    agreement: float
    coverage: float
    quality_factor: float
    supporting: list[str] = field(default_factory=list)
    conflicting: list[str] = field(default_factory=list)
    invalidation: dict[str, Any] = field(default_factory=dict)
    previous: dict[str, Any] | None = None
    limitations: list[str] = field(default_factory=list)
    exhaustion_signs: list[str] = field(default_factory=list)
    expected_range: float | None = None
    maturity: str | None = None
    remaining_opportunity: dict[str, Any] | None = None
    drivers: list[dict[str, Any]] = field(default_factory=list)
    explanation: list[str] = field(default_factory=list)
    classifier_version: str = CLASSIFIER_VERSION
    candidate_code: int | None = None
    candidate_margin: float | None = None
    incumbent_margin: float | None = None
    switch_rule: str | None = None

    @property
    def direction(self) -> int:
        if self.regime_code in BULLISH_REGIMES:
            return 1
        if self.regime_code in BEARISH_REGIMES:
            return -1
        return 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["regime_ref"] = f"REG{self.regime_code:02d}" if self.regime_code else None
        d["display"] = regime_display(d)   # 0-100 values for screens only (SDD decision 2)
        return d


def band(c: float, cfg: Config) -> str:
    b = cfg.regime["confidence_bands"]
    if c >= b["high"]:
        return "HIGH"
    if c >= b["moderate"]:
        return "MODERATE"
    if c >= b["weak"]:
        return "WEAK"
    return "UNRELIABLE"


def direction_state(D: float | None, cfg: Config) -> str:
    if D is None:
        return "UNKNOWN"
    b = cfg.regime["direction_bands"]
    if D >= b["strong"]:
        return "STRONG_BULL"
    if D >= b["normal"]:
        return "BULL"
    if D >= b["weak"]:
        return "WEAK_BULL"
    if D > -b["weak"]:
        return "NEUTRAL"
    if D > -b["normal"]:
        return "WEAK_BEAR"
    if D > -b["strong"]:
        return "BEAR"
    return "STRONG_BEAR"


def expected_session_range(fs: FeatureSet, minutes_left: float, days_to_expiry: float,
                           k: float = 1.0) -> float | None:
    """SDD Q08: k x straddle x sqrt(t_rem / T), both in trading minutes."""
    straddle = fs.ctx.get("straddle")
    if not straddle:
        atr = fs.ctx.get("atr")
        # Fallback when no chain: 5-minute ATR scaled to the remaining bars. ESTIMATED.
        return None if atr is None else atr * math.sqrt(max(minutes_left, 5) / 5)
    T = max(days_to_expiry, 1 / 375) * 375
    return k * straddle * math.sqrt(max(minutes_left, 1) / T)


def missing_mandatory_inputs(fs: FeatureSet) -> list[str]:
    """SDD decision 8: the extended mandatory inputs that are missing on this bar.

    The underlying price is already covered by the DQ-04 gate. Used only when
    regime.mandatory_inputs_extended is on (off by default).
    """
    ctx = fs.ctx
    missing = []
    vols = ctx.get("fut_volumes") or []
    if not vols or not vols[-1]:
        missing.append("FUT_VOLUME")
    if ctx.get("fut_oi") is None:
        missing.append("FUT_OI")
    if ctx.get("straddle") is None:      # both ATM CE and PE need a bid and an ask
        missing.append("ATM_QUOTES")
    return missing


class RegimeClassifier:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.current: dict[str, RegimeState] = {}
        self.pending: dict[str, tuple[int, int]] = {}   # underlying -> (code, bars seen)
        self.history: dict[str, list[dict[str, Any]]] = {}
        self.session_range: dict[str, tuple[float, float]] = {}
        self.open_expected: dict[str, float] = {}
        self.trigger_px: dict[str, float] = {}

    # ---- dimensions -------------------------------------------------------
    def dimensions(self, fs: FeatureSet) -> tuple[dict[str, str], list[str]]:
        r = self.cfg.regime
        ctx = fs.ctx
        dims: dict[str, str] = {}
        dims["direction"] = direction_state(fs.D, self.cfg)

        adx = ctx.get("adx")
        if adx is None:
            dims["trend_strength"] = "UNKNOWN"
        else:
            ab = r["adx_bands"]
            s = "STRONG" if adx >= ab["strong"] else "MODERATE" if adx >= ab["moderate"] \
                else "WEAK" if adx >= ab["weak"] else "NONE"
            slope = ctx.get("adx_slope")
            if slope is not None and abs(slope) >= 1.0:   # SDD guess: +/-1 ADX point
                s += "_ACCELERATING" if slope > 0 else "_DETERIORATING"
            dims["trend_strength"] = s

        pct = ctx.get("atr_pct_percentile")
        if pct is None:
            dims["volatility"] = "UNKNOWN"
        else:
            vb = r["atr_pct_percentile"]
            v = "ABNORMAL" if pct > vb["abnormal"] else "HIGH" if pct >= vb["high"] \
                else "LOW" if pct <= vb["low"] else "NORMAL"
            bs = ctx.get("bandwidth_slope")
            if bs is not None and v in ("NORMAL", "HIGH", "LOW"):
                v += "_EXPANDING" if bs > 0 else "_CONTRACTING"
            dims["volatility"] = v

        rvol = ctx.get("rvol")
        if rvol is None:
            dims["participation"] = "UNKNOWN"
        else:
            rb = r["rvol_bands"]
            p = "EXPANDING" if rvol >= rb["expanding"] else "NORMAL" if rvol >= rb["normal"] else "CONTRACTING"
            bu = ctx.get("buildup")
            if bu in ("LONG_UNWINDING", "SHORT_COVERING") and p == "EXPANDING":
                p = "MIXED"   # SDD guess: RVOL and OI change disagree
            dims["participation"] = p

        # Liquidity: SDD guess reuses the contract filters (set by strategy layer when known).
        dims["liquidity"] = ctx.get("liquidity_state", "UNKNOWN")

        st = ctx.get("structure")
        dims["structure"] = st.state.upper() if st else "UNKNOWN"

        hist = [x for x in (ctx.get("macd_hist") or []) if x is not None]
        if len(hist) >= 4:
            sgn = "POSITIVE" if hist[-1] > 0 else "NEGATIVE"
            slope = hist[-1] - hist[-4]
            if (hist[-1] > 0 and slope < 0) or (hist[-1] < 0 and slope > 0):
                sgn = "WEAKENING"
            elif abs(slope) > 0 and abs(hist[-1]) > abs(hist[-4]):
                sgn = "STRENGTHENING" if sgn == "POSITIVE" else sgn
            dims["momentum"] = sgn
        else:
            dims["momentum"] = "UNKNOWN"

        signs = self.exhaustion_signs(fs)
        dims["exhaustion"] = "HIGH" if len(signs) >= 3 else "DEVELOPING" if len(signs) == 2 else "LOW"

        chop, er, vx = ctx.get("chop"), ctx.get("er"), ctx.get("vwap_crosses")
        whipsaw = vx is not None and vx >= r["vwap_cross_max"]
        choppy = (chop is not None and chop > r["chop_threshold"]) or (er is not None and er < r["efficiency_ratio_min"])
        dims["behaviour"] = "WHIPSAW" if whipsaw else "CHOPPY" if choppy else (
            "SMOOTH" if chop is not None or er is not None else "UNKNOWN")

        liq = dims["liquidity"]
        dims["options_suitability"] = "UNSUITABLE" if liq == "THIN" else (
            "SUITABLE" if liq == "DEEP" else "CONDITIONAL")
        return dims, signs

    def exhaustion_signs(self, fs: FeatureSet) -> list[str]:
        """SDD Q07: count of six independent signs."""
        ctx = fs.ctx
        signs: list[str] = []
        c, atr, vwap = ctx.get("close"), ctx.get("atr"), ctx.get("vwap")
        closes, highs, lows = ctx.get("closes") or [], ctx.get("highs") or [], ctx.get("lows") or []
        if None not in (c, atr, vwap) and abs(c - vwap) > 2 * atr:
            signs.append("EXTENDED_FROM_VWAP")
        rsi = [x for x in (ctx.get("rsi") or [])]
        if len(closes) >= 12 and rsi and rsi[-1] is not None and rsi[-7] is not None:
            if closes[-1] >= max(closes[-12:]) and rsi[-1] < max(x for x in rsi[-12:-1] if x is not None):
                signs.append("BEARISH_DIVERGENCE")
            if closes[-1] <= min(closes[-12:]) and rsi[-1] > min(x for x in rsi[-12:-1] if x is not None):
                signs.append("BULLISH_DIVERGENCE")
        rvol = ctx.get("rvol")
        if rvol is not None and rvol < 0.8 and len(closes) >= 12 and (
                closes[-1] >= max(closes[-12:]) or closes[-1] <= min(closes[-12:])):
            signs.append("FALLING_RVOL_ON_EXTREME")
        st = ctx.get("structure")
        if st and atr:
            if st.nearest_resistance and fs.D and fs.D > 0 and st.nearest_resistance - c < 0.5 * atr:
                signs.append("OPPOSING_ZONE_NEAR")
            elif st.nearest_support and fs.D and fs.D < 0 and c - st.nearest_support < 0.5 * atr:
                signs.append("OPPOSING_ZONE_NEAR")
        if highs and atr and highs[-1] - lows[-1] > 2.5 * atr:   # climax bar: v1 guess
            signs.append("CLIMAX_BAR")
        # "Premium or IV not confirming" needs held-contract data: not evaluated (null).
        return signs

    # ---- confidence (spec 4.1, SDD) ----------------------------------------
    def confidence(self, fs: FeatureSet, mandatory_blocked: bool, any_degraded: bool):
        D = fs.D
        fams = {k: v for k, v in fs.families.items() if v["weight"] > 0 and v["F"] is not None}
        wsum = sum(v["weight"] for v in fams.values())
        if D is None or wsum == 0:
            return 0.0, 0.0
        neutral = abs(D) < self.cfg.regime["direction_bands"]["weak"]
        if neutral:
            thr = self.cfg.regime["neutral_agreement_abs_f"]
            agree = sum(v["weight"] for v in fams.values() if abs(v["F"]) <= thr)
        else:
            agree = sum(v["weight"] for v in fams.values() if v["F"] != 0 and math.copysign(1, v["F"]) == math.copysign(1, D))
        A = agree / wsum
        Q = 0.0 if mandatory_blocked else 0.8 if any_degraded else 1.0
        return A * fs.coverage * Q, A

    # ---- rule margin (SDD decision 10) ----------------------------------------
    def rule_margin(self, code: int, dims: dict[str, str], fs: FeatureSet) -> float | None:
        """How far a label's own primary condition clears its threshold, scaled 0-1.

        Evaluated for any label on the current bar's data, so the candidate and the
        incumbent can be compared. 0 = the condition is at (or short of) its threshold,
        1 = it clears it by a full band. None when the inputs are missing.
        """
        r, ctx, D = self.cfg.regime, fs.ctx, fs.D

        def clr(x: float | None, lo: float, width: float) -> float | None:
            if x is None or width <= 0:
                return None
            return max(0.0, min(1.0, (x - lo) / width))

        b = r["direction_bands"]
        sgn = 1 if code in BULLISH_REGIMES else -1 if code in BEARISH_REGIMES else 0
        dd = None if D is None else D * sgn          # D in the label's own direction
        if code == Regime.CHOPPY_WHIPSAW:
            chop, er, vx = ctx.get("chop"), ctx.get("er"), ctx.get("vwap_crosses")
            parts = [clr(chop, r["chop_threshold"], 100 - r["chop_threshold"]),
                     clr(None if er is None else -er, -r["efficiency_ratio_min"], r["efficiency_ratio_min"]),
                     clr(vx, r["vwap_cross_max"], r["vwap_cross_max"])]
            parts = [p for p in parts if p is not None]
            return max(parts) if parts else None
        if code in (Regime.VOLATILE_BULLISH, Regime.VOLATILE_BEARISH, Regime.HIGH_VOLATILITY):
            vb = r["atr_pct_percentile"]
            vol = clr(ctx.get("atr_pct_percentile"), vb["high"], 100 - vb["high"])
            if code == Regime.HIGH_VOLATILITY:
                neu = clr(None if D is None else -abs(D), -b["weak"], b["weak"])
                return None if vol is None or neu is None else min(vol, neu)
            dirm = clr(dd, b["normal"], b["strong"] - b["normal"])
            return None if vol is None or dirm is None else min(vol, dirm)
        if code in (Regime.BULLISH_BREAKOUT, Regime.BEARISH_BREAKDOWN):
            e = r["rvol_bands"]["expanding"]
            return clr(ctx.get("rvol"), e, e)
        if code in (Regime.BULLISH_EXHAUSTION, Regime.BEARISH_EXHAUSTION):
            return clr(len(self.exhaustion_signs(fs)), 2, 4)
        if code in (Regime.BULLISH_REVERSAL, Regime.BEARISH_REVERSAL):
            return clr(dd, 0, b["strong"])
        if code in (Regime.STRONG_BULLISH, Regime.STRONG_BEARISH):
            return clr(dd, b["strong"], 100 - b["strong"])
        if code in (Regime.BULLISH, Regime.BEARISH):
            return clr(dd, b["normal"], b["strong"] - b["normal"])
        if code in (Regime.WEAK_BULLISH, Regime.WEAK_BEARISH):
            return clr(dd, b["weak"], b["normal"] - b["weak"])
        if code == Regime.LOW_VOLATILITY:
            vb = r["atr_pct_percentile"]
            p = ctx.get("atr_pct_percentile")
            return clr(None if p is None else -p, -vb["low"], vb["low"])
        # Sideways family: how neutral D is.
        return clr(None if D is None else -abs(D), -b["weak"], b["weak"])

    # ---- label (priority list, first match wins) ----------------------------
    def label(self, dims: dict[str, str], fs: FeatureSet, prev: RegimeState | None,
              expected: float | None) -> int | None:
        d = dims["direction"]
        if d == "UNKNOWN":
            return None
        vol = dims["volatility"].split("_")[0]
        hi_vol = vol in ("HIGH", "ABNORMAL")
        st = fs.ctx.get("structure")
        ev = st.event if st else None
        if dims["behaviour"] in ("CHOPPY", "WHIPSAW"):
            return Regime.CHOPPY_WHIPSAW
        if hi_vol and d in ("BULL", "STRONG_BULL"):
            return Regime.VOLATILE_BULLISH
        if hi_vol and d in ("BEAR", "STRONG_BEAR"):
            return Regime.VOLATILE_BEARISH
        if hi_vol and d == "NEUTRAL":
            return Regime.HIGH_VOLATILITY
        if ev == "ACCEPTED_BREAKOUT" and dims["participation"] == "EXPANDING":
            return Regime.BULLISH_BREAKOUT
        if ev == "ACCEPTED_BREAKDOWN" and dims["participation"] == "EXPANDING":
            return Regime.BEARISH_BREAKDOWN
        if d in BULL_DIRS and dims["exhaustion"] == "HIGH":
            return Regime.BULLISH_EXHAUSTION
        if d in BEAR_DIRS and dims["exhaustion"] == "HIGH":
            return Regime.BEARISH_EXHAUSTION
        prev_codes = [h["code"] for h in self.history.get(fs.underlying, [])[-6:]]
        if any(c in BEARISH_REGIMES for c in prev_codes) and st and st.sequence == "HH_HL" \
                and dims["momentum"] in ("POSITIVE", "STRENGTHENING"):
            return Regime.BULLISH_REVERSAL
        if any(c in BULLISH_REGIMES for c in prev_codes) and st and st.sequence == "LH_LL" \
                and dims["momentum"] in ("NEGATIVE",):
            return Regime.BEARISH_REVERSAL
        strong_trend = dims["trend_strength"].split("_")[0] in ("STRONG", "MODERATE")
        if d == "STRONG_BULL":
            return Regime.STRONG_BULLISH if strong_trend else Regime.BULLISH
        if d == "BULL":
            return Regime.BULLISH
        if d == "WEAK_BULL":
            return Regime.WEAK_BULLISH
        if d == "STRONG_BEAR":
            return Regime.STRONG_BEARISH if strong_trend else Regime.BEARISH
        if d == "BEAR":
            return Regime.BEARISH
        if d == "WEAK_BEAR":
            return Regime.WEAK_BEARISH
        rng = self.session_range.get(fs.underlying)
        exp_open = self.open_expected.get(fs.underlying)
        if rng and exp_open:
            width = rng[1] - rng[0]
            if width < 0.6 * exp_open:
                return Regime.NARROW_SIDEWAYS
            if width > 1.2 * exp_open and ev not in ("ACCEPTED_BREAKOUT", "ACCEPTED_BREAKDOWN"):
                return Regime.WIDE_SIDEWAYS
        if vol == "LOW":
            return Regime.LOW_VOLATILITY
        return Regime.SIDEWAYS

    # ---- evaluate ------------------------------------------------------------
    def evaluate(self, fs: FeatureSet, *, minutes_left: float, days_to_expiry: float,
                 mandatory_blocked: bool, any_degraded: bool) -> RegimeState:
        u = fs.underlying
        c = fs.ctx.get("close")
        if c is not None:
            lo, hi = self.session_range.get(u, (c, c))
            highs, lows = fs.ctx.get("highs") or [c], fs.ctx.get("lows") or [c]
            self.session_range[u] = (min(lo, min(lows)), max(hi, max(highs)))
        expected = expected_session_range(fs, minutes_left, days_to_expiry)
        if u not in self.open_expected and fs.ctx.get("straddle"):
            # Full-session expected move fixed at the first estimate (SDD guess).
            self.open_expected[u] = expected_session_range(fs, 375, days_to_expiry) or 0.0

        dims, signs = self.dimensions(fs)
        C, A = self.confidence(fs, mandatory_blocked, any_degraded)
        prev = self.current.get(u)
        code = self.label(dims, fs, prev, expected)

        status = "CLASSIFIED"
        lims = list(fs.limitations)
        if code is None or fs.D is None:
            status = "DATA_INSUFFICIENT"
        elif mandatory_blocked:
            status = "INDETERMINATE"
        elif lims:
            status = "CLASSIFIED_WITH_LIMITATIONS"

        # Hysteresis: a new label needs hysteresis_bars consecutive evaluations. With
        # margin_switch_enabled (SDD decision 10, off by default) it may switch at once
        # when its rule margin beats the incumbent's by hysteresis_margin.
        final_code = code
        cand_m = inc_m = None
        switch_rule = None
        if prev and prev.regime_code and code and code != prev.regime_code and status != "DATA_INSUFFICIENT":
            pc, n = self.pending.get(u, (code, 0))
            n = n + 1 if pc == code else 1
            self.pending[u] = (code, n)
            cand_m = self.rule_margin(int(code), dims, fs)
            inc_m = self.rule_margin(int(prev.regime_code), dims, fs)
            early = (self.cfg.regime.get("margin_switch_enabled", False)
                     and cand_m is not None and inc_m is not None
                     and cand_m - inc_m >= self.cfg.regime["hysteresis_margin"])
            if n >= self.cfg.regime["hysteresis_bars"]:
                self.pending.pop(u, None)
                switch_rule = "PERSISTENCE"
            elif early:
                self.pending.pop(u, None)
                switch_rule = "MARGIN"
            else:
                final_code = prev.regime_code
                status = "TRANSITIONAL"
        else:
            self.pending.pop(u, None)

        drivers = []
        for fam, v in fs.families.items():
            if v["F"] is None or v["weight"] == 0:
                continue
            drivers.append({"family": fam, "F": round(v["F"], 2),
                            "contribution": round(v["weight"] * v["F"] / 10, 2)})
        drivers.sort(key=lambda x: -abs(x["contribution"]))
        sgn = 1 if (fs.D or 0) >= 0 else -1
        supporting = [f"{x['family'].upper()} {x['F']:+.1f}" for x in drivers if x["F"] * sgn > 0][:3]
        conflicting = [f"{x['family'].upper()} {x['F']:+.1f}" for x in drivers if x["F"] * sgn < 0][:3]

        st = fs.ctx.get("structure")
        inval: dict[str, Any] = {}
        if st and fs.D is not None:
            if fs.D > 0 and st.nearest_support:
                inval = {"level": round(st.nearest_support, 2), "rule": "5m close below nearest support zone"}
            elif fs.D < 0 and st.nearest_resistance:
                inval = {"level": round(st.nearest_resistance, 2), "rule": "5m close above nearest resistance zone"}

        state = RegimeState(
            underlying=u, as_of_ms=fs.as_of_ms, regime_code=int(final_code) if final_code else None,
            regime_name=Regime(final_code).label if final_code else "Unclassified",
            status=status, dimensions=dims, composite_D=None if fs.D is None else round(fs.D, 2),
            confidence=round(C, 4), confidence_band=band(C, self.cfg), agreement=round(A, 4),
            coverage=round(fs.coverage, 4),
            quality_factor=0.0 if mandatory_blocked else 0.8 if any_degraded else 1.0,
            supporting=supporting, conflicting=conflicting, invalidation=inval,
            previous=({"regime_code": prev.regime_code, "since_ms": prev.as_of_ms} if prev else None),
            limitations=lims, exhaustion_signs=signs, expected_range=expected, drivers=drivers,
            candidate_code=int(code) if code else None,
            candidate_margin=None if cand_m is None else round(cand_m, 4),
            incumbent_margin=None if inc_m is None else round(inc_m, 4),
            switch_rule=switch_rule,
        )
        self._explain(state, fs)
        if prev is None or state.regime_code != prev.regime_code:
            self.history.setdefault(u, []).append(
                {"code": state.regime_code, "from": prev.regime_code if prev else None,
                 "ts_ms": fs.as_of_ms, "confidence": state.confidence, "D": fs.D})
            self.trigger_px[u] = c if c is not None else self.trigger_px.get(u)
        else:
            self.history.setdefault(u, []).append({"code": state.regime_code, "ts_ms": fs.as_of_ms,
                                                   "from": prev.regime_code, "confidence": state.confidence,
                                                   "D": fs.D, "same": True})
        self.current[u] = state
        return state

    def _explain(self, s: RegimeState, fs: FeatureSet) -> None:
        """Stage 06: market cause, maturity and remaining opportunity (spec 4.2)."""
        ctx = fs.ctx
        c, atr, vwap = ctx.get("close"), ctx.get("atr"), ctx.get("vwap")
        lines = []
        for x in s.drivers[:3]:
            word = "supports" if x["contribution"] * (1 if (s.composite_D or 0) >= 0 else -1) > 0 else "conflicts with"
            lines.append(f"{x['family'].capitalize()} evidence {x['F']:+.1f} {word} the overall direction "
                         f"(contribution {x['contribution']:+.1f} to D).")
        if ctx.get("buildup"):
            lines.append(f"Futures show {ctx['buildup'].replace('_', ' ').lower()}.")
        if s.limitations:
            lines.append("Limitations: " + ", ".join(sorted(set(s.limitations))) + ".")
        s.explanation = lines

        if None in (c, atr) or s.expected_range is None:
            return
        trig = self.trigger_px.get(s.underlying) or c
        travelled = (c - trig) * s.direction if s.direction else 0.0
        ext = abs(c - vwap) / atr if vwap is not None and atr else 0.0
        er = s.expected_range
        st = ctx.get("structure")
        if travelled > 1.2 * er or s.dimensions.get("exhaustion") == "HIGH":
            s.maturity = "EXHAUSTED"
        elif ext > 1.5:
            s.maturity = "WAIT_FOR_PULLBACK"
        elif st and st.event in ("BREAKOUT", "BREAKDOWN"):
            s.maturity = "WAIT_FOR_CONFIRMATION"
        elif travelled < 0.5 * er and ext < 1.0:
            s.maturity = "EARLY"
        else:
            s.maturity = "MATURE"
        remaining = er - max(0.0, travelled)
        s.remaining_opportunity = {"points": round(remaining, 2), "atr": round(remaining / atr, 2),
                                   "travelled": round(travelled, 2), "expected_range": round(er, 2)}
