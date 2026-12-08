"""P04 — feature store and AIET/AUIDS evidence scoring (spec 3.4, SDD Q01–Q03).

On each closed 5-minute bar of an underlying, this computes indicator values,
maps each to a bounded directional evidence score in [-10, +10] through a
versioned piecewise-linear rule, aggregates members into family scores F_f,
and combines families into the composite directional evidence D in
[-100, +100] (the MRIE directional feature).

Every value carries status (OK, WARMING_UP, INSUFFICIENT_INPUT, FAILED),
provenance and the formula version. Missing outputs stay None.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from ..common.enums import Provenance
from ..common.models import ChainSnapshot
from ..config import Config
from . import indicators as ind
from . import structure as struct_mod
from .candles import CandleBook

EVIDENCE_RULE_VERSION = "evidence-1.0.0-draft"

# Registered members per family (coverage c_f = OK members / registered).
FAMILY_MEMBERS = {
    "trend": ["ema_alignment", "ema_cross", "vwap_position", "supertrend", "adx_di"],
    "momentum": ["rsi", "macd_hist", "roc"],
    "participation": ["futures_buildup", "obv_slope", "rvol_direction"],
    "volatility": ["atr_pct", "bandwidth"],
    "options": ["pcr_oi", "iv_change"],
    "global": ["gift_gap", "global_indices"],
    "institutional": ["fii_dii", "participant_oi"],
}
# Context families are optional in v1 and never mandatory for a gate (spec 3.4):
# when absent they are left out of the coverage denominator as well as of D.
OPTIONAL_FAMILIES = {"global", "institutional"}


def clip(x: float, lo: float = -10.0, hi: float = 10.0) -> float:
    return max(lo, min(hi, x))


def piecewise(x: float, points: list[tuple[float, float]]) -> float:
    """Piecewise-linear map, flat beyond the end points (SDD Q01 proposal)."""
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


@dataclass
class FeatureValue:
    name: str
    family: str
    value: float | None
    evidence: float | None
    status: str = "OK"
    provenance: str = "DERIVED"
    formula_version: str = "1.0"


@dataclass
class FeatureSet:
    underlying: str
    as_of_ms: int
    values: dict[str, FeatureValue] = field(default_factory=dict)
    families: dict[str, dict[str, Any]] = field(default_factory=dict)
    D: float | None = None
    coverage: float = 0.0
    provenance: str = "DERIVED"
    limitations: list[str] = field(default_factory=list)
    # Raw context used downstream (regime, strategy). Not evidence.
    ctx: dict[str, Any] = field(default_factory=dict)

    def add(self, fv: FeatureValue) -> None:
        self.values[fv.name] = fv

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        heavy = {"structure", "highs", "lows", "closes", "rsi", "macd_hist", "fut_volumes"}
        d["ctx"] = {k: v for k, v in self.ctx.items() if k not in heavy}
        st = self.ctx.get("structure")
        if st is not None:
            d["ctx"]["structure"] = {"trend": st.trend, "sequence": st.sequence, "event": st.event,
                                     "state": st.state, "support": st.nearest_support,
                                     "resistance": st.nearest_resistance,
                                     "consolidation": st.consolidation}
        return d


def _last(xs):
    return xs[-1] if xs else None


def _nz(*vals) -> bool:
    return all(v is not None for v in vals)


class FeatureEngine:
    def __init__(self, cfg: Config, candles: CandleBook) -> None:
        self.cfg = cfg
        self.candles = candles
        self.prev_iv: dict[str, float] = {}
        self.or_levels: dict[str, tuple[float, float]] = {}

    def compute(self, underlying: str, as_of_ms: int, fut_id: str | None,
                chain: ChainSnapshot | None, source_prov: Provenance) -> FeatureSet:
        fs = FeatureSet(underlying, as_of_ms)
        fs.provenance = Provenance.DERIVED.value if source_prov == Provenance.REAL else source_prov.value
        s5 = self.candles.get(f"NSE_IDX_{underlying}", 5)
        s15 = self.candles.get(f"NSE_IDX_{underlying}", 15)
        if s5 is None or len(s5.closed) < 3:
            fs.limitations.append("IND_WARMING_UP")
            self._families(fs)
            return fs
        o, h, l, c, _, _ = s5.arrays()
        a14 = ind.atr(h, l, c, 14)
        atr_v = _last(a14) or (sum(x - y for x, y in zip(h, l)) / len(h))
        if _last(a14) is None:
            fs.limitations.append("ATR_WARMING_UP_USING_MEAN_RANGE")
        fs.ctx.update(close=c[-1], atr=atr_v, n_bars=len(c), highs=h, lows=l, closes=c)

        # ---- futures: volume proxy for the index (labelled PROXY) ----------
        fv5 = self.candles.get(fut_id, 5) if fut_id else None
        vwap_v = None
        fut_vol: list[float] = []
        if fv5 and fv5.closed:
            fo, fh, fl, fc, fvol, foi = fv5.arrays()
            fut_vol = [v or 0.0 for v in fvol]
            vw = ind.vwap(fh, fl, fc, fut_vol)
            # Map futures VWAP to the index via the current basis.
            basis = fc[-1] - c[-1]
            vwap_v = vw[-1] - basis if vw[-1] is not None else None
            fs.ctx.update(fut_close=fc[-1], fut_oi=foi[-1], fut_oi_prev=foi[-2] if len(foi) > 1 else None,
                          fut_volumes=fut_vol, basis=basis)
        else:
            fs.limitations.append("FUTURES_UNAVAILABLE")
        fs.ctx["vwap"] = vwap_v

        # Opening range 09:15–09:30 = first three 5-minute bars.
        if len(c) >= 3 and underlying not in self.or_levels:
            self.or_levels[underlying] = (max(h[:3]), min(l[:3]))
        orh, orl = self.or_levels.get(underlying, (None, None))
        fs.ctx.update(orh=orh, orl=orl)

        e9, e21, e50 = ind.ema(c, 9), ind.ema(c, 21), ind.ema(c, 50)
        add = fs.add
        # ---- trend --------------------------------------------------------
        if _nz(_last(e21)):
            x = (c[-1] - e21[-1]) / atr_v
            add(FeatureValue("ema_alignment", "trend", x, clip(x * 4)))
        else:
            add(FeatureValue("ema_alignment", "trend", None, None, "WARMING_UP"))
        if _nz(_last(e9), _last(e21)):
            x = (e9[-1] - e21[-1]) / atr_v
            add(FeatureValue("ema_cross", "trend", x, clip(x * 6)))
        else:
            add(FeatureValue("ema_cross", "trend", None, None, "WARMING_UP"))
        if vwap_v is not None:
            x = (c[-1] - vwap_v) / atr_v
            add(FeatureValue("vwap_position", "trend", x, clip(x * 4), provenance="PROXY"))
        else:
            add(FeatureValue("vwap_position", "trend", None, None, "INSUFFICIENT_INPUT"))
        stv = ind.supertrend(h, l, c, 10, 3.0)
        if _last(stv) is not None:
            add(FeatureValue("supertrend", "trend", stv[-1], 6.0 * stv[-1]))
        else:
            add(FeatureValue("supertrend", "trend", None, None, "WARMING_UP"))
        if s15 and len(s15.closed) >= 3:
            _, h15, l15, c15, _, _ = s15.arrays()
            adx15, dip, dim = ind.adx(h15, l15, c15, 14)
            # Warm-up fallback: ADX on 5-minute bars until 15-minute is ready.
            if adx15[-1] is None:
                adx15, dip, dim = ind.adx(h, l, c, 14)
                if adx15[-1] is not None:
                    fs.limitations.append("ADX_FROM_5M_WARMUP")
        else:
            adx15, dip, dim = ind.adx(h, l, c, 14)
            fs.limitations.append("ADX_FROM_5M_WARMUP")
        if _nz(_last(adx15), _last(dip), _last(dim)):
            spread = (dip[-1] - dim[-1]) / max(dip[-1] + dim[-1], 1e-9)
            add(FeatureValue("adx_di", "trend", adx15[-1], clip(10 * spread * min(1.0, adx15[-1] / 25))))
            fs.ctx["adx"] = adx15[-1]
            fs.ctx["adx_slope"] = (adx15[-1] - adx15[-4]) if len(adx15) >= 4 and adx15[-4] is not None else None
        else:
            add(FeatureValue("adx_di", "trend", None, None, "WARMING_UP"))
            fs.ctx["adx"] = None

        # ---- momentum -----------------------------------------------------
        r = ind.rsi(c, 14)
        if _last(r) is not None:
            add(FeatureValue("rsi", "momentum", r[-1],
                             piecewise(r[-1], [(20, -10), (30, -6), (50, 0), (70, 6), (80, 10)])))
        else:
            add(FeatureValue("rsi", "momentum", None, None, "WARMING_UP"))
        fs.ctx["rsi"] = r
        _, _, hist = ind.macd(c)
        if _last(hist) is not None:
            add(FeatureValue("macd_hist", "momentum", hist[-1], clip(hist[-1] / atr_v * 20)))
            fs.ctx["macd_hist"] = hist
        else:
            add(FeatureValue("macd_hist", "momentum", None, None, "WARMING_UP"))
            fs.ctx["macd_hist"] = hist
        rc = ind.roc(c, 10)
        if _last(rc) is not None:
            add(FeatureValue("roc", "momentum", rc[-1], clip(rc[-1] / 0.5 * 5)))
        else:
            add(FeatureValue("roc", "momentum", None, None, "WARMING_UP"))

        # ---- participation (futures, PROXY for the index) ------------------
        oi, oi_prev = fs.ctx.get("fut_oi"), fs.ctx.get("fut_oi_prev")
        if fv5 and len(fv5.closed) >= 2 and _nz(oi, oi_prev):
            dp = fv5.closed[-1].close - fv5.closed[-2].close
            doi = oi - oi_prev
            cls = ("LONG_BUILDUP" if dp > 0 and doi > 0 else "SHORT_BUILDUP" if dp < 0 and doi > 0
                   else "SHORT_COVERING" if dp > 0 else "LONG_UNWINDING" if dp < 0 else "NEUTRAL")
            score = {"LONG_BUILDUP": 5, "SHORT_BUILDUP": -5, "SHORT_COVERING": 3,
                     "LONG_UNWINDING": -3, "NEUTRAL": 0}[cls]
            add(FeatureValue("futures_buildup", "participation", doi, score, provenance="REAL"))
            fs.ctx["buildup"] = cls
        else:
            add(FeatureValue("futures_buildup", "participation", None, None, "INSUFFICIENT_INPUT"))
        if len(fut_vol) >= 11:
            ob = ind.obv(c[-len(fut_vol):], fut_vol)
            slope = (ob[-1] - ob[-11]) / max(sum(fut_vol[-10:]), 1.0)
            add(FeatureValue("obv_slope", "participation", slope, clip(slope * 10), provenance="PROXY"))
        else:
            add(FeatureValue("obv_slope", "participation", None, None, "WARMING_UP"))
        if len(fut_vol) >= 4 and sum(fut_vol[:-1]) > 0:
            # Spec: RVOL vs the same time of day over 20 sessions. No session
            # history yet, so v1 compares with this session's mean bar volume.
            rvol = fut_vol[-1] / (sum(fut_vol[:-1]) / len(fut_vol[:-1]))
            fs.limitations.append("RVOL_INTRADAY_BASELINE")
            sign = 1 if c[-1] > c[-4] else -1 if c[-1] < c[-4] else 0
            add(FeatureValue("rvol_direction", "participation", rvol,
                             clip(sign * max(0.0, rvol - 0.8) * 8), provenance="PROXY"))
            fs.ctx["rvol"] = rvol
        else:
            add(FeatureValue("rvol_direction", "participation", None, None, "WARMING_UP"))
            fs.ctx["rvol"] = None

        # ---- volatility (weight 0 in D: no sign rule, SDD K7) ---------------
        atr_pct_series = [x / y * 100 for x, y in zip(a14, c) if x is not None]
        if atr_pct_series:
            pct = ind.percentile_rank(atr_pct_series, atr_pct_series[-1])
            fs.limitations.append("ATR_PERCENTILE_INTRADAY_ONLY")
            add(FeatureValue("atr_pct", "volatility", atr_pct_series[-1], 0.0))
            fs.ctx["atr_pct_percentile"] = pct
        else:
            add(FeatureValue("atr_pct", "volatility", None, None, "WARMING_UP"))
            fs.ctx["atr_pct_percentile"] = None
        _, _, _, bw = ind.bollinger(c, 20, 2.0)
        bws = [x for x in bw if x is not None]
        if bws:
            add(FeatureValue("bandwidth", "volatility", bws[-1], 0.0))
            fs.ctx["bandwidth_pct"] = ind.percentile_rank(bws, bws[-1])
            fs.ctx["bandwidth_slope"] = bws[-1] - bws[-4] if len(bws) >= 4 else None
        else:
            add(FeatureValue("bandwidth", "volatility", None, None, "WARMING_UP"))
            fs.ctx["bandwidth_pct"] = None

        # ---- options (from the chain snapshot) -----------------------------
        if chain is not None and chain.rows:
            ce_oi = sum(r.oi or 0 for r in chain.rows if r.kind == "CE")
            pe_oi = sum(r.oi or 0 for r in chain.rows if r.kind == "PE")
            pcr = pe_oi / ce_oi if ce_oi else None
            prov = "REAL" if chain.provenance == Provenance.REAL else chain.provenance.value
            if pcr is not None:
                add(FeatureValue("pcr_oi", "options", pcr, clip((pcr - 1.0) * 10), provenance=prov))
            else:
                add(FeatureValue("pcr_oi", "options", None, None, "INSUFFICIENT_INPUT"))
            strikes = chain.strikes()
            spot = chain.spot or c[-1]
            atm = min(strikes, key=lambda k: abs(k - spot))
            ce, pe = chain.row(atm, "CE"), chain.row(atm, "PE")
            atm_iv = (ce.iv + pe.iv) / 2 if ce and pe and ce.iv and pe.iv else None
            straddle = None
            if ce and pe and ce.bid and ce.ask and pe.bid and pe.ask:
                straddle = (ce.bid + ce.ask) / 2 + (pe.bid + pe.ask) / 2
            fs.ctx.update(atm_iv=atm_iv, atm_strike=atm, straddle=straddle, pcr=pcr,
                          max_pain=_max_pain(chain), chain_id=chain.snapshot_id)
            if atm_iv is not None and underlying in self.prev_iv:
                d_iv = atm_iv - self.prev_iv[underlying]
                # Rising IV with rising price confirms; v1 draft rule.
                sign = 1 if c[-1] >= c[-2] else -1
                add(FeatureValue("iv_change", "options", d_iv, clip(sign * d_iv * 5), provenance=prov))
            else:
                add(FeatureValue("iv_change", "options", None, None, "WARMING_UP"))
            if atm_iv is not None:
                self.prev_iv[underlying] = atm_iv
        else:
            for m in FAMILY_MEMBERS["options"]:
                add(FeatureValue(m, "options", None, None, "INSUFFICIENT_INPUT"))
            fs.limitations.append("CHAIN_UNAVAILABLE")

        # ---- optional context: not connected in v1 -------------------------
        for fam in ("global", "institutional"):
            for m in FAMILY_MEMBERS[fam]:
                add(FeatureValue(m, fam, None, None, "INSUFFICIENT_INPUT", provenance="UNAVAILABLE"))
        fs.limitations.append("BREADTH_UNAVAILABLE")

        # ---- structure and behaviour context -------------------------------
        st = struct_mod.analyse(h, l, c, a14 if a14[-1] is not None else [atr_v] * len(c),
                                vwap_v, orh, orl, fs.ctx.get("bandwidth_pct"))
        fs.ctx["structure"] = st
        ch = ind.chop(h, l, c, 14)
        er = ind.efficiency_ratio(c, 10)
        fs.ctx["chop"] = _last(ch)
        fs.ctx["er"] = _last(er)
        if vwap_v is not None and len(c) >= 12:
            sides = [1 if x > vwap_v else -1 for x in c[-12:]]
            fs.ctx["vwap_crosses"] = sum(1 for a_, b_ in zip(sides, sides[1:]) if a_ != b_)
        else:
            fs.ctx["vwap_crosses"] = None

        self._families(fs)
        return fs

    # ---- aggregation (SDD Q02, Q03) ---------------------------------------
    def _families(self, fs: FeatureSet) -> None:
        c_min = self.cfg.evidence["c_min"]
        weights = self.cfg.evidence["family_weights"]
        num = den = 0.0
        expected = present = 0
        for fam, members in FAMILY_MEMBERS.items():
            ok = [fs.values[m] for m in members if m in fs.values and fs.values[m].status == "OK"
                  and fs.values[m].evidence is not None]
            c_f = len(ok) / len(members)
            F = None
            if ok:
                F = clip(sum(v.evidence for v in ok) / len(ok)) * min(1.0, c_f / c_min)
            w = weights.get(fam, 0)
            fs.families[fam] = {"F": F, "coverage": c_f, "weight": w, "members": len(ok)}
            if w > 0 and not (fam in OPTIONAL_FAMILIES and not ok):
                expected += len(members)
                present += len(ok)
                if F is not None:
                    num += w * F
                    den += w
        # Renormalise over present families (SDD default for open question 4).
        fs.D = (num / den) * 10 if den > 0 else None
        fs.coverage = present / expected if expected else 0.0


def _max_pain(chain: ChainSnapshot) -> float | None:
    strikes = chain.strikes()
    if not strikes:
        return None
    best, best_pain = None, math.inf
    for k in strikes:
        pain = 0.0
        for r in chain.rows:
            if r.oi is None:
                continue
            if r.kind == "CE" and k > r.strike:
                pain += (k - r.strike) * r.oi
            elif r.kind == "PE" and k < r.strike:
                pain += (r.strike - k) * r.oi
        if pain < best_pain:
            best, best_pain = k, pain
    return best
