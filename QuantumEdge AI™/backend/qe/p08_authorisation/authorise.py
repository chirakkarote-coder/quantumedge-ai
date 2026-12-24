"""P08 — entry validation (Stage 13), independent risk approval and the
Supervisory Coordination Mechanism (Stage 14), spec Sections 6.1–6.3.

Risk is a separate service with its own configuration. Size comes from a fixed
risk budget; confidence can only reduce it. The supervisor coordinates engines
and never rewrites a strategy. Only AUTHORISED_FOR_PAPER proceeds to P09.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

from ..common.clock import in_window
from ..config import Config
from ..p03_cvmd.service import CVMD
from ..p05_regime.classifier import RegimeState
from ..p07_strategy.catalogue import CATALOGUE
from ..p07_strategy.costs import round_trip
from ..p07_strategy.engine import Candidate

RISK_VERSION = "risk-1.0.0"
SUPERVISOR_VERSION = "supervisor-1.0.0"


def decision(new_id, now_ms: int, dtype: str, outcome: str, reasons: list[str],
             inputs: dict[str, Any], approver: str, **extra) -> dict[str, Any]:
    """Append-only decision record (spec 10.2)."""
    return {"decision_id": new_id(now_ms), "type": dtype, "ts_ms": now_ms, "outcome": outcome,
            "reason_codes": reasons, "inputs": inputs, "approver": approver, **extra}


# ---- Stage 13: entry validation -------------------------------------------
class EntryValidator:
    def __init__(self, cfg: Config, cvmd: CVMD, new_id: Callable[..., str]) -> None:
        self.cfg, self.cvmd, self.new_id = cfg, cvmd, new_id

    def validate(self, c: Candidate, regime: RegimeState, now_ms: int, selected_ms: int,
                 daily_halted: bool, event_blackout: bool = False) -> dict[str, Any]:
        reasons: list[str] = []
        if now_ms - selected_ms > 60_000:
            reasons.append("ENT_SIGNAL_STALE")
        if regime.regime_code != c.regime_code and \
                regime.regime_code not in CATALOGUE[c.strategy_id].eligible_regimes:
            reasons.append("ENT_REGIME_CHANGED")
        if regime.confidence < self.cfg.regime["min_confidence_gate"]:
            reasons.append("ENT_REGIME_CONFIDENCE")
        und = f"NSE_IDX_{c.underlying}"
        g_und = self.cvmd.gate("DQ-07", und, now_ms)
        if not g_und.ok:
            reasons += [f"ENT_UNDERLYING_{r}" for r in g_und.reasons]
        limit = c.design.get("entry_price_limit")
        for leg in c.legs:
            g = self.cvmd.gate("DQ-07", leg.instrument_id, now_ms)
            if not g.ok:
                reasons += [f"ENT_LEG_{r}" for r in g.reasons]
                continue
            q = self.cvmd.latest[leg.instrument_id]
            if leg.side == "BUY" and limit is not None and len(c.legs) == 1 and q.ask > limit:
                reasons.append("ENT_ANTI_CHASE")
            if q.mid and (q.ask - q.bid) / q.mid * 100 > self.cfg.contract["max_spread_pct"]:
                reasons.append("ENT_SPREAD")
        und_obs = self.cvmd.latest.get(und)
        spot0, atr = c.economics.get("spot"), c.economics.get("atr")
        if und_obs and spot0 and atr and abs(und_obs.ltp - spot0) > 0.5 * atr:
            reasons.append("ENT_UNDERLYING_MOVED")
        if (c.economics.get("net_rr") or 0) < self.cfg.strategy["min_net_rr"]:
            reasons.append("ENT_ECONOMICS")
        s = self.cfg.session
        if not in_window(now_ms, s["no_entry_before"], s["no_entry_after"]):
            reasons.append("ENT_SESSION")
        if event_blackout:
            reasons.append("ENT_EVENT_BLACKOUT")
        if daily_halted:
            reasons.append("ENT_DAILY_LIMIT")
        outcome = "ENTRY_VALID" if not reasons else "REJECTED"
        return decision(self.new_id, now_ms, "ENTRY", outcome, reasons,
                        {"candidate_id": c.candidate_id, "regime_ts": regime.as_of_ms}, "P08-entry")


# ---- Stage 14: independent risk ------------------------------------------------
@dataclass
class OpenRisk:
    trade_id: str
    underlying: str
    direction: int
    risk_rupees: float
    premium_at_risk: float


@dataclass
class RiskBook:
    capital: float
    realised_today: float = 0.0
    realised_week: float = 0.0
    open: dict[str, OpenRisk] = field(default_factory=dict)
    consecutive_losses: int = 0
    cooldown_until_ms: int = 0
    halted_reason: str | None = None
    # Saved live paper results from before this run (an app restart today, earlier days this week). They count
    # towards the loss limits only; realised_today stays this run's own total, which reconciliation checks.
    carried_today: float = 0.0
    carried_week: float = 0.0

    @property
    def day_pnl(self) -> float:
        return self.realised_today + self.carried_today

    @property
    def week_pnl(self) -> float:
        return self.realised_week + self.carried_week

    def to_dict(self) -> dict[str, Any]:
        return {"capital": self.capital, "realised_today": round(self.realised_today, 2),
                "realised_week": round(self.realised_week, 2), "open_positions": len(self.open),
                "open_risk": round(sum(o.risk_rupees for o in self.open.values()), 2),
                "consecutive_losses": self.consecutive_losses,
                "cooldown_until_ms": self.cooldown_until_ms, "halted_reason": self.halted_reason,
                "carried_today": round(self.carried_today, 2), "carried_week": round(self.carried_week, 2)}


class RiskService:
    def __init__(self, cfg: Config, new_id: Callable[..., str]) -> None:
        self.cfg, self.new_id = cfg, new_id
        r = cfg.risk
        self.book = RiskBook(capital=float(r["paper_capital"]))

    @property
    def limits(self) -> dict[str, float]:
        r, cap = self.cfg.risk, self.book.capital
        return {"R_trade": cap * r["max_loss_per_trade_pct"] / 100,
                "daily": cap * r["daily_loss_limit_pct"] / 100,
                "weekly": cap * r["weekly_loss_limit_pct"] / 100,
                "premium_at_risk": cap * r["aggregate_premium_at_risk_pct"] / 100}

    def daily_halted(self) -> bool:
        return -self.book.day_pnl >= self.limits["daily"]

    def precheck(self, underlying: str, now_ms: int | None = None) -> tuple[bool, str | None]:
        r = self.cfg.risk
        if self.daily_halted():
            return False, "RSK_DAILY_LIMIT"
        if -self.book.week_pnl >= self.limits["weekly"]:
            return False, "RSK_WEEKLY_LIMIT"
        if len(self.book.open) >= r["max_concurrent_positions"]:
            return False, "RSK_MAX_POSITIONS"
        if sum(1 for o in self.book.open.values() if o.underlying == underlying) >= r["max_positions_per_underlying"]:
            return False, "RSK_UNDERLYING_POSITION"
        if now_ms is not None and now_ms < self.book.cooldown_until_ms:
            return False, "RSK_COOLDOWN"
        return True, None

    def confidence_multiplier(self, band: str) -> float:
        return float(self.cfg.risk["confidence_multiplier"][band.lower()])

    def approve(self, c: Candidate, regime: RegimeState, now_ms: int) -> dict[str, Any]:
        reasons: list[str] = []
        ok, why = self.precheck(c.underlying, now_ms)
        if not ok:
            reasons.append(why)
        lim = self.limits
        R_day_rem = lim["daily"] + min(0.0, self.book.day_pnl) - sum(o.risk_rupees for o in self.book.open.values())
        R_und_rem = lim["R_trade"] - sum(o.risk_rupees for o in self.book.open.values() if o.underlying == c.underlying)
        L_lot = c.economics.get("max_loss_per_lot")
        m = self.confidence_multiplier(regime.confidence_band)
        lots = 0
        if L_lot and L_lot > 0:
            lots = math.floor(m * min(lim["R_trade"], R_day_rem, R_und_rem) / L_lot)
        if lots <= 0:
            reasons.append("RSK_ZERO_LOTS" if m > 0 else "RSK_CONFIDENCE_MULTIPLIER_ZERO")
        lot_size = c.legs[0].lot_size if c.legs else 1
        qty = lots * lot_size
        risk_rupees = lots * (L_lot or 0)
        premium = sum(l.ref_ask * qty for l in c.legs if l.side == "BUY") - \
            sum(l.ref_bid * qty for l in c.legs if l.side == "SELL")
        agg = sum(o.premium_at_risk for o in self.book.open.values())
        if agg + premium > lim["premium_at_risk"] and lots > 0:
            # REDUCED: scale lots down to fit the aggregate premium cap.
            per_lot = premium / lots if lots else math.inf
            new_lots = math.floor(max(0.0, lim["premium_at_risk"] - agg) / per_lot) if per_lot > 0 else 0
            if new_lots <= 0:
                reasons.append("RSK_PREMIUM_AT_RISK")
            lots, qty = new_lots, new_lots * lot_size
            risk_rupees, premium = lots * (L_lot or 0), per_lot * new_lots
        cost_pct = None
        lim_cost = float((self.cfg.get("entry_filters") or {}).get("max_cost_to_risk_pct") or 0)
        if lim_cost > 0 and lots > 0 and risk_rupees > 0:
            # Optional (9 Dec 2026, off by default): skip a trade whose round-trip charges at the approved size
            # take more than max_cost_to_risk_pct of the money at risk (tiny stops / tiny size: costs eat the edge).
            stop_px = (c.economics or {}).get("initial_stop_premium")
            cost = 0.0
            for l in c.legs:
                if l.side == "BUY":
                    cost += round_trip(self.cfg, l.ref_ask, stop_px if (stop_px and len(c.legs) == 1) else l.ref_bid, qty).total
                else:
                    cost += round_trip(self.cfg, l.ref_ask, l.ref_bid, qty).total
            cost_pct = round(100.0 * cost / risk_rupees, 1)
            if cost_pct > lim_cost:
                reasons.append("RSK_COSTS_VS_RISK")
        corr = [o for o in self.book.open.values() if o.underlying != c.underlying and o.direction == c.direction]
        if corr and lots > 0:
            combined = (risk_rupees + sum(o.risk_rupees for o in corr)) * self.cfg.risk["same_direction_correlation_factor"]
            if combined > lim["R_trade"] * 2:
                reasons.append("RSK_CORRELATION")
        outcome = "APPROVED" if not reasons else "REJECTED"
        if outcome == "APPROVED" and lots < math.floor(min(lim["R_trade"], R_day_rem, R_und_rem) / (L_lot or math.inf)):
            outcome = "REDUCED"
        return decision(self.new_id, now_ms, "RISK", outcome, reasons,
                        {"candidate_id": c.candidate_id, "confidence_band": regime.confidence_band},
                        "P08-risk", lots=lots, quantity=qty, risk_rupees=round(risk_rupees, 2),
                        premium_at_risk=round(premium, 2), multiplier=m, limits=lim, cost_to_risk_pct=cost_pct,
                        version=RISK_VERSION)

    # ---- book updates (from P10) ------------------------------------------
    def carry_over(self, trades: list[dict[str, Any]], today: str) -> None:
        """Start a live run from the saved journal (22 Dec 2026): closed live paper trades of today and of this
        week (Monday to today) count towards the daily and weekly loss limits, and today's losing streak and
        cooldown continue. Before this, every app start reset them, so the weekly limit never spanned two days."""
        monday = date.fromisoformat(today) - timedelta(days=date.fromisoformat(today).weekday())
        rows = sorted((t for t in trades if t.get("source") == "LIVE_PAPER" and t.get("status") == "CLOSED"
                       and t.get("net_pnl") is not None and monday.isoformat() <= str(t.get("day")) <= today),
                      key=lambda t: t.get("exit_ms") or 0)
        b, r = self.book, self.cfg.risk
        b.carried_week = sum(float(t["net_pnl"]) for t in rows)
        rows = [t for t in rows if t.get("day") == today]
        b.carried_today = sum(float(t["net_pnl"]) for t in rows)
        for t in rows:
            b.consecutive_losses = b.consecutive_losses + 1 if t["net_pnl"] < 0 else 0
            if b.consecutive_losses >= r["consecutive_losses_cooldown"]:
                b.cooldown_until_ms = int(t.get("exit_ms") or 0) + r["cooldown_minutes"] * 60_000
                b.consecutive_losses = 0

    def on_open(self, trade_id: str, c: Candidate, risk_rupees: float, premium: float) -> None:
        self.book.open[trade_id] = OpenRisk(trade_id, c.underlying, c.direction, risk_rupees, premium)

    def on_close(self, trade_id: str, net_pnl: float, now_ms: int) -> None:
        self.book.open.pop(trade_id, None)
        self.book.realised_today += net_pnl
        self.book.realised_week += net_pnl
        if net_pnl < 0:
            self.book.consecutive_losses += 1
            if self.book.consecutive_losses >= self.cfg.risk["consecutive_losses_cooldown"]:
                self.book.cooldown_until_ms = now_ms + self.cfg.risk["cooldown_minutes"] * 60_000
                self.book.consecutive_losses = 0
        else:
            self.book.consecutive_losses = 0


# ---- Stage 14: supervisory coordination -----------------------------------------
class Supervisor:
    def __init__(self, cfg: Config, new_id: Callable[..., str]) -> None:
        self.cfg, self.new_id = cfg, new_id
        self.recent: list[dict[str, Any]] = []          # authorised proposals (dup window)
        self.conflict_block_until: dict[str, int] = {}  # underlying -> ms

    def coordinate(self, proposals: list[Candidate], now_ms: int, lock_engaged: bool,
                   open_directions: dict[str, int], engine_status: dict[str, str]) -> tuple[list[dict], Candidate | None]:
        """Returns (decision records, the one proposal to take forward or None)."""
        records: list[dict] = []
        if not proposals:
            return records, None
        u = proposals[0].underlying
        evidence = [{"candidate_id": p.candidate_id, "engine": p.engine_id, "strategy": p.strategy_id,
                     "direction": p.direction, "score": p.score} for p in proposals]
        if not lock_engaged:
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "REJECTED", ["SUP_LIVE_LOCK_FAILED"],
                                    {"proposals": evidence}, "P08-supervisor"))
            return records, None
        if now_ms < self.conflict_block_until.get(u, 0):
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "NO_TRADE", ["SUP_CONFLICT_COOLDOWN"],
                                    {"proposals": evidence}, "P08-supervisor"))
            return records, None
        dirs = {p.direction for p in proposals}
        if len(dirs) > 1:
            self.conflict_block_until[u] = now_ms + 5 * 60_000
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "CONFLICT_REVIEW", ["SUP_DIRECTIONAL_CONFLICT"],
                                    {"proposals": evidence}, "P08-supervisor",
                                    note="Both engines' evidence preserved unchanged; NO_TRADE for the next bar."))
            for p in proposals:
                p.state = "SUPERVISOR_REJECTED"
            return records, None
        ranked = sorted(proposals, key=lambda p: -(p.score or 0))
        keep, dups = ranked[0], ranked[1:]
        window = self.cfg.supervisor["duplicate_window_s"] * 1000
        for d in dups:
            d.state = "DUPLICATE_SUPPRESSED"
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "DUPLICATE_SUPPRESSED", ["SUP_DUPLICATE"],
                                    {"candidate_id": d.candidate_id, "kept": keep.candidate_id}, "P08-supervisor"))
        for r in self.recent:
            if r["underlying"] == u and r["direction"] == keep.direction and now_ms - r["ts_ms"] <= window \
                    and r["expiry"] == (keep.legs[0].expiry if keep.legs else None):
                keep.state = "DUPLICATE_SUPPRESSED"
                records.append(decision(self.new_id, now_ms, "SUPERVISOR", "DUPLICATE_SUPPRESSED", ["SUP_DUPLICATE_RECENT"],
                                        {"candidate_id": keep.candidate_id}, "P08-supervisor"))
                return records, None
        if self.reentry_blocked(u, keep.direction, now_ms):
            keep.state = "SUPERVISOR_REJECTED"
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "NO_TRADE", ["SUP_REENTRY_BLOCK"],
                                    {"candidate_id": keep.candidate_id,
                                     "block_min": self.cfg.supervisor.get("reentry_block_min")}, "P08-supervisor"))
            return records, None
        if open_directions.get(u) == keep.direction:
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "REJECTED", ["SUP_NO_PYRAMIDING"],
                                    {"candidate_id": keep.candidate_id}, "P08-supervisor"))
            return records, None
        if engine_status.get(keep.engine_id, "ACTIVE") != "ACTIVE":
            records.append(decision(self.new_id, now_ms, "SUPERVISOR", "REJECTED", ["SUP_ENGINE_STATUS"],
                                    {"candidate_id": keep.candidate_id}, "P08-supervisor"))
            return records, None
        return records, keep

    def reentry_blocked(self, underlying: str, direction: int, now_ms: int) -> bool:
        """Same-direction re-entry block (8 Dec 2026, off by default): True when an entry in the same
        direction on the same underlying was authorised less than reentry_block_min minutes ago,
        whatever its expiry or engine. Used by every entry path, scalps included."""
        s = self.cfg.supervisor
        if not s.get("reentry_block_enabled"):
            return False
        window = float(s.get("reentry_block_min") or 0) * 60_000
        return any(r["underlying"] == underlying and r["direction"] == direction and 0 <= now_ms - r["ts_ms"] < window
                   for r in self.recent)

    def authorise(self, keep: Candidate, risk_dec: dict[str, Any], now_ms: int) -> dict[str, Any]:
        rec = decision(self.new_id, now_ms, "SUPERVISOR", "AUTHORISED_FOR_PAPER", [],
                       {"candidate_id": keep.candidate_id, "risk_decision": risk_dec["decision_id"]},
                       "P08-supervisor", version=SUPERVISOR_VERSION, operating_mode="PAPER")
        self.recent.append({"underlying": keep.underlying, "direction": keep.direction, "ts_ms": now_ms,
                            "expiry": keep.legs[0].expiry if keep.legs else None,
                            "spot": (keep.economics or {}).get("spot")})
        self.recent = [r for r in self.recent if now_ms - r["ts_ms"] < 3600_000]
        return rec
