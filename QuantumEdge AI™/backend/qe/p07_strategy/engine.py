"""P07 — strategy discovery, evaluation, ranking, contract selection and
trade design (spec Stages 08–12).

Three independent engines (Regime Commander, Adaptive Edge, Market Matrix)
propose candidates into one common schema. Every candidate is evaluated on
executable bid/ask economics, every gate result is kept, and NO TRADE is
always candidate zero. A high score never compensates for a failed gate.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any, Callable

from ..common.clock import in_window, ms_to_ist
from ..common.enums import Provenance
from ..common.models import ChainRow, ChainSnapshot, Instrument, Observation
from ..common.score_display import candidate_display
from ..config import Config
from ..p04_features import black76
from ..p04_features.features import FeatureSet
from ..p05_regime.classifier import RegimeState
from ..p06_oracle.oracle import ForecastVintage
from .catalogue import CATALOGUE, StrategyDef
from .costs import CostBreakdown, round_trip
from .payoff import payoff_profile

ENGINES = ("REGIME_COMMANDER", "ADAPTIVE_EDGE", "MARKET_MATRIX")
SUB_SCORES = ("regime_suitability", "forecast_alignment", "market_structure", "momentum",
              "participation", "entry_quality", "remaining_opportunity", "option_suitability",
              "execution_feasibility", "net_risk_reward")


@dataclass
class Quote:
    instrument_id: str
    strike: float
    kind: str
    expiry: str
    bid: float | None
    ask: float | None
    bid_qty: int | None
    ask_qty: int | None
    iv: float | None
    delta: float | None
    gamma: float | None
    theta: float | None
    vega: float | None
    oi: int | None
    volume: int | None
    age_ms: int
    source: str              # CVMD or CHAIN
    provenance: str
    lot_size: int
    tick_size: float

    @property
    def mid(self) -> float | None:
        return (self.bid + self.ask) / 2 if self.bid and self.ask else None

    @property
    def spread_pct(self) -> float | None:
        m = self.mid
        return (self.ask - self.bid) / m * 100 if m else None


@dataclass
class Leg:
    instrument_id: str
    side: str        # BUY / SELL
    kind: str
    strike: float
    expiry: str
    lot_size: int
    ref_bid: float
    ref_ask: float
    delta: float | None = None
    iv: float | None = None


@dataclass
class Candidate:
    candidate_id: str
    engine_id: str
    strategy_id: str
    strategy_name: str
    structure: str
    underlying: str
    direction: int
    regime_eval_ts: int
    regime_code: int | None
    forecast_ids: list[str]
    legs: list[Leg] = field(default_factory=list)
    sub_scores: dict[str, float | None] = field(default_factory=dict)
    score: float | None = None
    gates: dict[str, dict[str, Any]] = field(default_factory=dict)
    economics: dict[str, Any] = field(default_factory=dict)
    contract_comparison: list[dict[str, Any]] = field(default_factory=list)
    state: str = "DISCOVERED"
    reasons: list[str] = field(default_factory=list)
    design: dict[str, Any] = field(default_factory=dict)
    payoff: dict[str, Any] = field(default_factory=dict)
    calc: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(g["pass"] for g in self.gates.values())

    def gate(self, gid: str, ok: bool, code: str | None = None, **detail) -> None:
        self.gates[gid] = {"pass": bool(ok), "code": None if ok else code, **detail}
        if not ok and code:
            self.reasons.append(code)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["display"] = candidate_display(d)   # 0-100 values for screens only (SDD decision 2)
        return d


@dataclass
class MarketContext:
    underlying: str
    now_ms: int
    regime: RegimeState
    features: FeatureSet
    forecasts: list[ForecastVintage]
    chains: dict[str, ChainSnapshot]          # expiry -> snapshot
    quotes: dict[str, Observation]            # CVMD latest by instrument_id
    universe: dict[str, Instrument]
    session_date: date
    risk_precheck: Callable[[str], tuple[bool, str | None]] = lambda u: (True, None)
    engine_status: dict[str, str] = field(default_factory=dict)


def clip01(x: float) -> float:
    return max(0.0, min(1.0, x))


class StrategyService:
    def __init__(self, cfg: Config, new_id: Callable[..., str]) -> None:
        self.cfg = cfg
        self.new_id = new_id
        self._index: dict[tuple, Instrument] = {}
        self._waits: dict[tuple[str, str], dict[str, Any]] = {}   # (underlying, strategy) -> last waiting signal

    # ---- instruments and quotes ------------------------------------------
    def _option_index(self, universe: dict[str, Instrument]) -> dict[tuple, Instrument]:
        if len(self._index) != sum(1 for i in universe.values() if i.kind in ("CE", "PE")):
            self._index = {(i.underlying, i.expiry, float(i.strike), i.kind): i
                           for i in universe.values() if i.kind in ("CE", "PE") and i.strike is not None}
        return self._index

    def tradeable_expiries(self, ctx: MarketContext) -> list[str]:
        today = ctx.session_date.isoformat()
        exps = sorted({i.expiry for i in ctx.universe.values()
                       if i.underlying == ctx.underlying and i.kind in ("CE", "PE") and i.expiry
                       and i.expiry >= today})
        n = self.cfg.markets["tradeable_expiries"].get(ctx.underlying, 1)
        if ctx.underlying == "BANKNIFTY":
            # Manoj 2026-12-03: BANKNIFTY current monthly expiry only.
            months = {}
            for e in exps:
                months.setdefault(e[:7], e)
            exps = sorted(set(months.values()))
        return exps[:n]

    def quote(self, ctx: MarketContext, expiry: str, strike: float, kind: str) -> Quote | None:
        inst = self._option_index(ctx.universe).get((ctx.underlying, expiry, float(strike), kind))
        if inst is None:
            return None
        obs = ctx.quotes.get(inst.instrument_id)
        max_q = self.cfg.cvmd["profiles"]["DQ-06"]["max_age_ms"]
        chain = ctx.chains.get(expiry)
        row: ChainRow | None = chain.row(strike, kind) if chain else None
        if obs and obs.bid and obs.ask and ctx.now_ms - obs.quote_ms <= max_q:
            g = obs.greeks or {}
            return Quote(inst.instrument_id, strike, kind, expiry, obs.bid, obs.ask, obs.bid_qty,
                         obs.ask_qty, obs.iv or (row.iv if row else None),
                         g.get("delta", row.delta if row else None), g.get("gamma", row.gamma if row else None),
                         g.get("theta", row.theta if row else None), g.get("vega", row.vega if row else None),
                         row.oi if row else obs.oi, row.volume if row else obs.volume,
                         ctx.now_ms - obs.quote_ms, "CVMD", obs.provenance.value,
                         inst.lot_size, inst.tick_size)
        if row and row.bid and row.ask:
            return Quote(inst.instrument_id, strike, kind, expiry, row.bid, row.ask, row.bid_qty,
                         row.ask_qty, row.iv, row.delta, row.gamma, row.theta, row.vega, row.oi,
                         row.volume, ctx.now_ms - chain.captured_ms, "CHAIN", chain.provenance.value,
                         inst.lot_size, inst.tick_size)
        return None

    def _fill_greeks(self, q: Quote, ctx: MarketContext) -> None:
        """Recompute missing Greeks with Black-76 (labelled DERIVED)."""
        if q.delta is not None and q.gamma is not None and q.theta is not None:
            return
        F = ctx.features.ctx.get("fut_close") or ctx.features.ctx.get("close")
        if not (F and q.iv):
            return
        T = max((date.fromisoformat(q.expiry) - ctx.session_date).days + 0.25, 0.05) / 365
        g = black76.greeks(F, q.strike, T, q.iv / 100, q.kind)
        q.delta, q.gamma, q.theta, q.vega = g["delta"], g["gamma"], g["theta"], g["vega"]
        q.provenance = "DERIVED" if q.provenance == "REAL" else q.provenance

    # ---- discovery (Stage 08) ---------------------------------------------
    def discover(self, ctx: MarketContext) -> list[Candidate]:
        r = ctx.regime
        st = ctx.features.ctx.get("structure")
        dims = r.dimensions
        out: list[Candidate] = []

        def mk(engine: str, s: StrategyDef) -> Candidate:
            return Candidate(self.new_id(ctx.now_ms), engine, s.sid, s.name, s.structure,
                             ctx.underlying, s.direction, r.as_of_ms, r.regime_code,
                             [f.forecast_id for f in ctx.forecasts])

        enabled = [s for s in CATALOGUE.values() if s.enabled
                   and (s.underlyings is None or ctx.underlying in s.underlyings)]
        code = r.candidate_code or r.regime_code
        # Regime Commander: strategies whose eligibility list holds the regime.
        for s in enabled:
            if code in s.eligible_regimes:
                out.append(mk("REGIME_COMMANDER", s))
        # Adaptive Edge: momentum, participation and early opportunity.
        mom, part = dims.get("momentum"), dims.get("participation")
        D = r.composite_D or 0.0
        if mom in ("POSITIVE", "STRENGTHENING", "NEGATIVE") and part in ("EXPANDING", "NORMAL"):
            want = 1 if D > 0 else -1
            pull = st is not None and st.state == "pullback"
            for s in enabled:
                if s.direction == want and s.structure in ("LONG_CE", "LONG_PE") and \
                        s.needs_pullback == pull and s.sid not in ("S02", "S07", "S04", "S09"):
                    out.append(mk("ADAPTIVE_EDGE", s))
        # Market Matrix: volatility structure and distribution; prefers spreads
        # when IV is rich or the remaining range is small.
        if abs(D) >= self.cfg.regime["direction_bands"]["weak"]:
            want = 1 if D > 0 else -1
            for s in enabled:
                if s.direction == want and s.structure in ("BULL_CALL_SPREAD", "BEAR_PUT_SPREAD"):
                    out.append(mk("MARKET_MATRIX", s))
        for c in out:
            if ctx.engine_status.get(c.engine_id, "ACTIVE") != "ACTIVE":
                c.gate("ENGINE", False, f"SUP_ENGINE_{ctx.engine_status[c.engine_id]}")
        return out

    # ---- contract selection (Stage 12) -------------------------------------
    def contract_score(self, q: Quote, ctx: MarketContext, hold_min: float, gain_pts: float,
                       iv_pctile: float | None, activity: float | None) -> float | None:
        cc = self.cfg.contract
        if q.delta is None or q.spread_pct is None:
            return None
        delta_fit = clip01(1 - abs(abs(q.delta) - cc["delta_target"]) / 0.25)
        liq = clip01((activity or 0) / 100)
        sq = clip01(1 - q.spread_pct / cc["max_spread_pct"])
        theta_burden = clip01(abs(q.theta or 0) / 375 * hold_min / max(gain_pts, 1e-6))
        iv_fit = clip01(1 - (iv_pctile if iv_pctile is not None else 50) / 100)
        w = cc["weights"]
        return (w["delta_fit"] * delta_fit + w["liquidity"] * liq + w["spread_quality"] * sq +
                w["theta"] * (1 - theta_burden) + w["iv_fit"] * iv_fit)

    def _activity_pct(self, chain: ChainSnapshot | None, strike: float, kind: str, spot: float, step: float) -> float | None:
        if chain is None:
            return None
        rows = [r for r in chain.rows if r.kind == kind and abs(r.strike - spot) <= 10 * step]
        me = chain.row(strike, kind)
        if not rows or me is None or me.oi is None or me.volume is None:
            return None
        oi_p = 100 * sum(1 for r in rows if (r.oi or 0) <= me.oi) / len(rows)
        vol_p = 100 * sum(1 for r in rows if (r.volume or 0) <= me.volume) / len(rows)
        return (oi_p + vol_p) / 2

    def _filters(self, q: Quote, lots: int, activity: float | None, expiry_day: bool, itm_or_atm: bool,
                 ctx: MarketContext) -> list[str]:
        cc = self.cfg.contract
        bad = []
        if q.spread_pct is None or q.spread_pct > cc["max_spread_pct"]:
            bad.append("CON_SPREAD")
        need = cc["min_depth_multiple"] * lots * q.lot_size
        if (q.bid_qty or 0) < need or (q.ask_qty or 0) < need:
            bad.append("CON_DEPTH")
        if activity is not None and activity < cc["activity_percentile"]:
            bad.append("CON_ACTIVITY")
        if q.delta is not None and not (cc["delta_band"][0] - 0.15 <= abs(q.delta) <= cc["delta_band"][1] + 0.25):
            bad.append("CON_DELTA")
        if expiry_day and not itm_or_atm:
            bad.append("CON_EXPIRY_DAY_OTM")
        if q.provenance not in ("REAL", "DERIVED") and not self.cfg.get("allow_synthetic") and not (
                q.provenance == "ESTIMATED" and self.cfg.get("allow_modelled")):
            bad.append("CON_PROVENANCE")
        return bad

    # ---- economics (Stage 09) ------------------------------------------------
    def _project_bid(self, q: Quote, dS: float, minutes: float) -> float:
        """Projected executable bid after an underlying move dS and `minutes` of decay."""
        mid = q.mid or 0.0
        half = (q.ask - q.bid) / 2
        theta_day = q.theta or 0.0
        p = mid + (q.delta or 0) * dS + 0.5 * (q.gamma or 0) * dS * dS + theta_day * minutes / 375
        return max(q.tick_size, p - half)

    def _economics_long(self, q: Quote, lots: int, dS_t: float, dS_s: float, hold: float) -> dict:
        qty = lots * q.lot_size
        slip = self.cfg.execution["slippage_ticks"] * q.tick_size
        entry = q.ask + slip
        tgt_bid = self._project_bid(q, dS_t, hold)
        stop_bid = self._project_bid(q, -dS_s if q.kind == "CE" else dS_s, hold / 2)
        if q.kind == "PE":
            tgt_bid = self._project_bid(q, -dS_t, hold)
        costs = round_trip(self.cfg, entry, tgt_bid, qty)
        gross_reward = (tgt_bid - entry) * qty
        reward = gross_reward - costs.total
        loss = (entry - stop_bid) * qty + costs.total
        return {"qty": qty, "entry_ref": round(entry, 2), "target_bid": round(tgt_bid, 2),
                "stop_bid": round(stop_bid, 2), "expected_gross_reward": round(gross_reward, 2),
                "expected_net_reward": round(reward, 2), "expected_net_loss": round(loss, 2),
                "net_rr": round(reward / loss, 3) if loss > 0 else None,
                "costs": costs.to_dict(), "cost_share": (costs.total / gross_reward) if gross_reward > 0 else None,
                "max_loss_per_lot": round(loss / lots, 2) if lots else None,
                "initial_stop_premium": round(stop_bid, 2), "target_premium": round(tgt_bid, 2)}

    def _economics_spread(self, ql: Quote, qs: Quote, lots: int, dS_t: float, dS_s: float, hold: float) -> dict:
        qty = lots * ql.lot_size
        slip = self.cfg.execution["slippage_ticks"] * ql.tick_size
        debit = (ql.ask + slip) - (qs.bid - slip)
        width = abs(qs.strike - ql.strike)
        sign = 1 if ql.kind == "CE" else -1
        tgt_val = (self._project_bid(ql, sign * dS_t, hold) -
                   (self._project_bid(qs, sign * dS_t, hold) + (qs.ask - qs.bid)))
        tgt_val = min(width, max(0.0, tgt_val))
        stop_val = (self._project_bid(ql, -sign * dS_s, hold / 2) -
                    (self._project_bid(qs, -sign * dS_s, hold / 2) + (qs.ask - qs.bid)))
        stop_val = max(0.0, stop_val)
        costs = round_trip(self.cfg, ql.ask, ql.bid, qty) + round_trip(self.cfg, qs.bid, qs.ask, qty)
        gross_reward = (tgt_val - debit) * qty
        reward = gross_reward - costs.total
        loss = min(debit, debit - stop_val) * qty + costs.total
        max_loss = debit * qty + costs.total
        return {"qty": qty, "net_debit": round(debit, 2), "width": width,
                "max_loss": round(max_loss, 2), "max_gain": round((width - debit) * qty - costs.total, 2),
                "breakeven": round(ql.strike + sign * debit, 2),
                "entry_ref": round(debit, 2), "target_value": round(tgt_val, 2), "stop_value": round(stop_val, 2),
                "expected_gross_reward": round(gross_reward, 2), "expected_net_reward": round(reward, 2),
                "expected_net_loss": round(loss, 2), "net_rr": round(reward / loss, 3) if loss > 0 else None,
                "costs": costs.to_dict(), "cost_share": (costs.total / gross_reward) if gross_reward > 0 else None,
                "max_loss_per_lot": round(loss / lots, 2) if lots else None,
                "initial_stop_premium": round(stop_val, 2), "target_premium": round(tgt_val, 2)}

    # ---- evaluation (Stages 09 and 11) ---------------------------------------
    def evaluate(self, c: Candidate, ctx: MarketContext) -> Candidate:
        s = CATALOGUE[c.strategy_id]
        r, fs = ctx.regime, ctx.features
        cfg = self.cfg
        c.state = "EVALUATED"
        spot = fs.ctx.get("close")
        atr = fs.ctx.get("atr")
        st = fs.ctx.get("structure")

        # Gates that do not depend on the contract.
        c.gate("G04", r.status in ("CLASSIFIED", "CLASSIFIED_WITH_LIMITATIONS")
               and r.confidence >= cfg.regime["min_confidence_gate"], "REG_CONFIDENCE",
               confidence=r.confidence, status=r.status)
        fc_ok = bool(ctx.forecasts) and all(f.status in ("VALID", "UNCALIBRATED") for f in ctx.forecasts)
        c.gate("G05", fc_ok, "FC_INVALID")
        c.gate("G06", (r.regime_code in s.eligible_regimes), "STR_REGIME_INELIGIBLE", regime=r.regime_code)
        if r.regime_code == 20:
            c.gate("G06", False, "STR_CHOPPY_NO_TRADE")
        mat = r.maturity
        rem = (r.remaining_opportunity or {}).get("points")
        c.gate("G07", mat not in ("EXHAUSTED",) and (rem or 0) > 0, "OPP_EXHAUSTED", maturity=mat, remaining=rem)
        now = ctx.now_ms
        sess = cfg.session
        in_sess = in_window(now, sess["no_entry_before"], sess["no_entry_after"])
        c.gate("SESSION", in_sess, "ENT_SESSION_WINDOW")
        ok, why = ctx.risk_precheck(ctx.underlying)
        c.gate("RISK_PRE", ok, why or "RSK_PRECHECK")
        if spot is None or atr is None:
            c.gate("G08", False, "CON_NO_UNDERLYING")
            c.state = "REJECTED"
            return c

        # Trade geometry from forecast and structure.
        hold = float(s.hold_min)
        fc = self._forecast_for_hold(ctx.forecasts, hold)
        exp_move = fc.expected_move_pts if fc else atr
        rem_pts = max(0.0, rem or 0.0)
        dS_t = max(0.5 * atr, min(rem_pts, 2.0 * exp_move)) if rem_pts > 0 else 0.5 * atr
        if c.direction > 0 and st and st.nearest_support:
            dS_s = spot - st.nearest_support
        elif c.direction < 0 and st and st.nearest_resistance:
            dS_s = st.nearest_resistance - spot
        else:
            dS_s = atr
        dS_s = min(1.5 * atr, max(0.5 * atr, dS_s))
        # The target is not capped at the next opposing zone: that distance is
        # scored by the market-structure sub-score instead (spec 5.2).
        invalidation = spot - c.direction * dS_s

        # Contracts (Stage 12).
        expiries = self.tradeable_expiries(ctx)
        if not expiries:
            c.gate("G08", False, "CON_NO_EXPIRY")
            c.state = "REJECTED"
            return c
        expiry = expiries[0]
        chain = ctx.chains.get(expiry)
        step = self._strike_step(ctx, expiry)
        atm = round(spot / step) * step
        expiry_day = expiry == ctx.session_date.isoformat()
        if expiry_day and not in_window(now, sess["open"], sess["expiry_day_entry_cutoff"]):
            c.gate("SESSION", False, "ENT_EXPIRY_DAY_CUTOFF")
        kind = "CE" if c.direction > 0 else "PE"
        iv_list = [x.iv for x in (chain.rows if chain else []) if x.iv]
        lots_hint = 1
        comparisons = []
        best = None
        offsets = {"ITM1": -1, "ATM": 0, "OTM1": 1}
        for label, off in offsets.items():
            strike = atm + (off if kind == "CE" else -off) * step
            q = self.quote(ctx, expiry, strike, kind)
            if q is None:
                comparisons.append({"label": label, "strike": strike, "available": False})
                continue
            self._fill_greeks(q, ctx)
            act = self._activity_pct(chain, strike, kind, spot, step)
            ivp = (100 * sum(1 for v in iv_list if v <= q.iv) / len(iv_list)) if (iv_list and q.iv) else None
            gain_pts = abs(q.delta or 0.5) * dS_t
            score = self.contract_score(q, ctx, hold, gain_pts, ivp, act)
            bad = self._filters(q, lots_hint, act, expiry_day, off <= 0, ctx)
            row = {"label": label, "strike": strike, "instrument_id": q.instrument_id, "bid": q.bid,
                   "ask": q.ask, "spread_pct": round(q.spread_pct or 0, 3), "delta": q.delta,
                   "theta": q.theta, "iv": q.iv, "iv_percentile": ivp, "activity_pct": act,
                   "quote_age_ms": q.age_ms, "source": q.source, "provenance": q.provenance,
                   "contract_score": None if score is None else round(score, 4), "filters_failed": bad,
                   "capital_per_lot": round(q.ask * q.lot_size, 2)}
            comparisons.append(row)
            if not bad and score is not None and (best is None or score > best[1]):
                best = (q, score, row)
        c.contract_comparison = comparisons
        if best is None:
            fails = sorted({b for row in comparisons for b in row.get("filters_failed", [])}) or ["CON_NO_QUOTE"]
            c.gate("G08", False, fails[0], failed=fails)
            c.state = "REJECTED"
            return c
        q_long, cscore, _ = best
        c.gate("G08", True)

        legs = [Leg(q_long.instrument_id, "BUY", kind, q_long.strike, expiry, q_long.lot_size,
                    q_long.bid, q_long.ask, q_long.delta, q_long.iv)]
        if s.structure in ("BULL_CALL_SPREAD", "BEAR_PUT_SPREAD"):
            nw = int((cfg.strategy.get("spread_width_strikes") or {}).get(ctx.underlying, 2))
            short_strike = q_long.strike + (nw * step if kind == "CE" else -nw * step)
            q_short = self.quote(ctx, expiry, short_strike, kind)
            if q_short is None or not q_short.bid:
                c.gate("G08", False, "CON_SHORT_LEG_UNAVAILABLE")
                c.state = "REJECTED"
                return c
            self._fill_greeks(q_short, ctx)
            legs.append(Leg(q_short.instrument_id, "SELL", kind, short_strike, expiry, q_short.lot_size,
                            q_short.bid, q_short.ask, q_short.delta, q_short.iv))
            eco = self._economics_spread(q_long, q_short, lots_hint, dS_t, dS_s, hold)
        else:
            eco = self._economics_long(q_long, lots_hint, dS_t, dS_s, hold)
        eco.update({"underlying_target_move": round(dS_t, 2), "underlying_stop_move": round(dS_s, 2),
                    "invalidation_level": round(invalidation, 2), "expected_hold_min": hold,
                    "spot": spot, "atr": round(atr, 2), "sizing_basis_lots": lots_hint,
                    "fill_reference": "ask in, bid out", "provenance": q_long.provenance})
        c.legs, c.economics = legs, eco
        slip = cfg.execution["slippage_ticks"] * q_long.tick_size
        c.payoff = payoff_profile(
            [{"side": l.side, "kind": l.kind, "strike": l.strike, "expiry": l.expiry, "iv": l.iv,
              "mid": (l.ref_bid + l.ref_ask) / 2,
              "entry": (l.ref_ask + slip) if l.side == "BUY" else (l.ref_bid - slip)} for l in legs],
            eco["qty"], spot, now, costs=(eco.get("costs") or {}).get("total", 0.0),
            marks={"spot": spot, "target": spot + c.direction * dS_t, "stop": spot - c.direction * dS_s,
                   "invalidation": invalidation},
            basis=(fs.ctx.get("fut_close") or spot) - spot)

        # One lot must fit the aggregate premium-at-risk cap, or risk will always reject it (BANK NIFTY
        # monthly ATM options cost more than the cap); rank only candidates that can be traded.
        rk = cfg.risk
        cap = rk["paper_capital"] * rk["aggregate_premium_at_risk_pct"] / 100
        lot_premium = sum(l.ref_ask * l.lot_size for l in legs if l.side == "BUY") - \
            sum(l.ref_bid * l.lot_size for l in legs if l.side == "SELL")
        eco["premium_per_lot"] = round(lot_premium, 2)
        c.gate("RISK_FIT", lot_premium <= cap, "STR_PREMIUM_ABOVE_CAP", premium_per_lot=round(lot_premium, 2), cap=cap)

        rr = eco.get("net_rr")
        cost_share = eco.get("cost_share")
        c.gate("G09", rr is not None and rr >= cfg.strategy["min_net_rr"]
               and cost_share is not None and cost_share <= cfg.strategy["max_cost_share"],
               "ECO_RR" if (rr is None or rr < cfg.strategy["min_net_rr"]) else "ECO_COST_SHARE",
               net_rr=rr, cost_share=cost_share)
        er = r.expected_range or atr
        travelled = (r.remaining_opportunity or {}).get("travelled", 0.0)
        if travelled > cfg.strategy["max_move_multiple"] * er:
            c.gate("G07", False, "OPP_MOVE_TRAVELLED")
        if hold < cfg.strategy["min_expected_hold_min"]:
            c.gate("G09", False, "ECO_HOLD_TOO_SHORT")
        if s.needs_pullback and not (st and st.state == "pullback"):
            c.gate("G06", False, "STR_NO_PULLBACK")

        # Sub-scores (SDD Q10).
        ss: dict[str, float | None] = {}
        ss["regime_suitability"] = 1.0 if r.regime_code in s.eligible_regimes else 0.0
        ss["forecast_alignment"] = self._forecast_alignment(ctx.forecasts, hold, spot, c.direction)
        if st and (st.nearest_resistance if c.direction > 0 else st.nearest_support):
            opp = abs((st.nearest_resistance if c.direction > 0 else st.nearest_support) - spot)
            ss["market_structure"] = clip01(opp / max(dS_s, 1e-9) / 3)
        else:
            ss["market_structure"] = 1.0   # no opposing zone in range
        Fm = fs.families.get("momentum", {}).get("F")
        if Fm is not None:
            div = any(x in r.exhaustion_signs for x in (("BEARISH_DIVERGENCE",) if c.direction > 0 else ("BULLISH_DIVERGENCE",)))
            ss["momentum"] = clip01((c.direction * Fm + 10) / 20) * (0.5 if div else 1.0)
        else:
            ss["momentum"] = None
        Fp = fs.families.get("participation", {}).get("F")
        ss["participation"] = None if Fp is None else clip01((c.direction * Fp + 10) / 20)
        ss["entry_quality"] = 1.0  # v1 trigger is the closing price of the evaluation bar
        ss["remaining_opportunity"] = clip01(rem_pts / max(dS_t, 1e-9)) if rem_pts else 0.0
        ss["option_suitability"] = cscore
        sp = q_long.spread_pct or 99
        depth_ratio = min(q_long.bid_qty or 0, q_long.ask_qty or 0) / (5 * q_long.lot_size * lots_hint)
        ss["execution_feasibility"] = 1.0 if (sp < 0.5 and depth_ratio >= 1) else \
            clip01(min(1, 0.5 / sp) * min(1, depth_ratio))
        ss["net_risk_reward"] = None if rr is None else clip01(rr / 3)
        c.sub_scores = {k: (None if v is None else round(v, 4)) for k, v in ss.items()}
        if any(v is None for v in ss.values()):
            missing = [k for k, v in ss.items() if v is None]
            c.gate("SUBSCORES", False, "STR_NULL_SUBSCORE", missing=missing)
            c.score = None
        else:
            w = cfg.strategy["weights"]
            c.score = round(sum(w[k] * ss[k] for k in SUB_SCORES), 2)
        w = cfg.strategy["weights"]
        c.calc = {
            "score_formula": "Score = sum(weight x sub-score), weights sum to 100",
            "score_terms": [{"k": k, "weight": w[k], "value": ss[k],
                             "points": None if ss[k] is None else round(w[k] * ss[k], 2)} for k in SUB_SCORES],
            "geometry": {
                "spot": spot, "atr": round(atr, 2), "hold_min": hold,
                "forecast_expected_move": None if fc is None else round(exp_move, 2),
                "remaining_points": round(rem_pts, 2),
                "target_move": round(dS_t, 2), "stop_move": round(dS_s, 2),
                "target_rule": "max(0.5 ATR, min(remaining, 2 x forecast move))",
                "stop_rule": "distance to nearest opposing zone, clamped to 0.5-1.5 ATR",
                "invalidation": round(invalidation, 2)},
            "sub_score_rules": {
                "regime_suitability": "1 if regime is in the strategy's eligible list, else 0",
                "forecast_alignment": "share of the ORACLE P50 move in the trade direction",
                "market_structure": "distance to the opposing zone / (3 x stop distance), capped at 1",
                "momentum": "(direction x F_momentum + 10) / 20, halved on divergence",
                "participation": "(direction x F_participation + 10) / 20",
                "entry_quality": "1 (v1 trigger: bar close)",
                "remaining_opportunity": "remaining points / target move, capped at 1",
                "option_suitability": "contract score of the chosen strike",
                "execution_feasibility": "1 if spread < 0.5% and depth >= 5 lots, else scaled down",
                "net_risk_reward": "net R:R / 3, capped at 1"},
        }

        c.design = {
            "trigger": "5-minute bar close at evaluation (v1)",
            "entry_price_limit": round(q_long.ask * (1 + cfg.contract["anti_chase_pct"] / 100), 2),
            "initial_stop_premium": eco.get("initial_stop_premium"),
            "target_premium": eco.get("target_premium"),
            "ratchet_profile": "R0-R7 default",
            "time_stop_min": hold * 2,
            "max_authorised_loss_per_lot": eco.get("max_loss_per_lot"),
            "expected_hold_min": hold,
            "invalidation": {"underlying_level": round(invalidation, 2),
                             "regime_flip": "opposite direction", "forecast": "P50 flips against trade"},
        }
        c.state = "EVALUATED" if c.passed else "REJECTED"
        return c

    def _strike_step(self, ctx: MarketContext, expiry: str) -> float:
        ks = sorted({float(i.strike) for i in ctx.universe.values()
                     if i.underlying == ctx.underlying and i.expiry == expiry and i.strike is not None})
        diffs = [b - a for a, b in zip(ks, ks[1:]) if b - a > 0]
        return min(diffs) if diffs else (50.0 if ctx.underlying == "NIFTY" else 100.0)

    @staticmethod
    def _forecast_for_hold(fcs: list[ForecastVintage], hold: float) -> ForecastVintage | None:
        fin = [f for f in fcs if f.horizon != "close"]
        if not fin:
            return None
        return min(fin, key=lambda f: abs(f.horizon_min - hold))

    @staticmethod
    def _forecast_alignment(fcs: list[ForecastVintage], hold: float, spot: float, d: int) -> float | None:
        """SDD Q10: share of [P25, P75] beyond spot on the trade side, averaged
        over horizons up to the hold plus the next one up."""
        fin = sorted([f for f in fcs if f.horizon != "close"], key=lambda f: f.horizon_min)
        if not fin:
            return None
        use = [f for f in fin if f.horizon_min <= hold]
        nxt = [f for f in fin if f.horizon_min > hold][:1]
        use = (use + nxt) or fin[:1]
        vals = []
        for f in use:
            w = f.p75 - f.p25
            if w <= 0:
                continue
            share = (f.p75 - max(spot, f.p25)) / w if d > 0 else (min(spot, f.p75) - f.p25) / w
            vals.append(clip01(share))
        return sum(vals) / len(vals) if vals else None

    def _confirmed(self, c: Candidate, ctx: MarketContext) -> bool:
        """strategy.confirm_waits (22 Dec 2026, off by default). A waiting candidate records its index level; it is
        confirmed when a later 5-minute close within 10 minutes is beyond that level in the trade's direction and
        the candidate passes every gate again. Off: a waiting candidate never becomes a trade, as before."""
        if not self.cfg.strategy.get("confirm_waits") or ctx.regime.as_of_ms != ctx.now_ms:
            return False                      # only on a 5-minute close, never on the 10-second re-check
        spot = ctx.features.ctx.get("close")
        key = (ctx.underlying, c.strategy_id)
        w = self._waits.get(key)
        if w and w["ts"] == ctx.now_ms:       # another engine proposed the same strategy on this bar
            return w["ok"]
        ok = bool(w and not w["ok"] and ctx.now_ms - w["ts"] <= 10 * 60_000 + 5_000
                  and (spot - w["level"]) * c.direction > 0)
        self._waits[key] = {"ts": ctx.now_ms, "level": spot, "ok": ok}
        return ok

    # ---- ranking and selection (Stage 11) ------------------------------------
    def select(self, cands: list[Candidate], ctx: MarketContext) -> tuple[dict[str, Any], list[Candidate]]:
        passing = [c for c in cands if c.passed and c.score is not None]
        passing.sort(key=lambda c: (-c.score, -(c.economics.get("net_rr") or 0),
                                    c.economics.get("expected_net_loss") or math.inf))
        for i, c in enumerate(passing, 1):
            c.state = "RANKED"
            c.economics["rank"] = i
        # Best per engine: these are the proposals the supervisor coordinates.
        proposals: list[Candidate] = []
        seen = set()
        for c in passing:
            if c.engine_id in seen:
                c.state = "WATCH"
                continue
            seen.add(c.engine_id)
            s = CATALOGUE[c.strategy_id]
            if c.score < self.cfg.strategy["min_select_score"]:
                c.state = "WATCH"
                c.reasons.append("STR_SCORE_BELOW_THRESHOLD")
                continue
            if s.status == "CONFIRMATION" or ctx.regime.maturity in ("WAIT_FOR_CONFIRMATION", "WAIT_FOR_PULLBACK"):
                if not self._confirmed(c, ctx):
                    c.state = "WAIT_FOR_CONFIRMATION"
                    c.design["confirmation"] = {"trigger": "next 5-minute close holds beyond the level",
                                                "expires_ms": ctx.now_ms + 10 * 60_000}
                    continue
            c.state = "SELECTED"
            proposals.append(c)
        failed = sorted({code for c in cands if not c.passed for code in c.reasons})
        if proposals:
            decision = "SELECTED"
        elif any(c.state == "WAIT_FOR_CONFIRMATION" for c in cands):
            decision = "WAIT_FOR_CONFIRMATION"
        else:
            decision = "NO_TRADE"
        for c in cands:
            if not c.passed:
                c.state = "REJECTED"
        return {
            "selection_id": self.new_id(ctx.now_ms), "underlying": ctx.underlying, "ts_ms": ctx.now_ms,
            "decision": decision, "proposals": [c.candidate_id for c in proposals],
            "best": proposals[0].candidate_id if proposals else None,
            "n_candidates": len(cands), "n_passing": len(passing),
            "failed_gates": failed if decision == "NO_TRADE" else [],
            "no_trade_reasons": (failed or ["STR_NO_CANDIDATE"]) if decision == "NO_TRADE" else [],
            "regime_code": ctx.regime.regime_code, "regime_name": ctx.regime.regime_name,
        }, proposals
