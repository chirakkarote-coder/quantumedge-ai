"""P09 — paper execution, position monitoring, dynamic exit and ratchet
(spec Sections 6.4 and 6.5).

There is no broker client here. Fills come from the versioned bid/ask fill
model, never from LTP or midpoint. Every fill is labelled PAPER_FILL. The exit
manager keeps running when upstream services fail; a data outage never widens
a stop or raises risk.
"""
from __future__ import annotations

import math

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from ..common.clock import in_window, ms_to_ist, parse_hhmm
from ..common.models import Observation
from ..config import Config
from ..p04_features import indicators as ind

RATCHET_STATES = ["R0_INACTIVE", "R1_ACTIVATED", "R2_INITIAL_PROTECTION", "R3_PROFIT_LOCKED",
                  "R4_PROFIT_EXTENDING", "R5_STRONG_PROTECTION", "R6_EXIT_TRIGGERED", "R7_CLOSED"]


@dataclass
class OrderLeg:
    instrument_id: str
    side: str
    qty: int
    limit: float | None
    lot_size: int = 1
    filled: int = 0
    fills: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class PaperOrder:
    order_id: str
    trade_id: str
    purpose: str                 # ENTRY / EXIT
    legs: list[OrderLeg]
    created_ms: int
    eligible_ms: int             # decision time + simulated latency
    status: str = "WORKING"      # WORKING, FILLED, PARTIAL, UNFILLED
    reason: str | None = None
    closed: bool = False         # no further fills (filled, or remainder cancelled)
    fill_model_version: str = ""
    rejections: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Position:
    position_id: str
    trade_id: str
    candidate_id: str
    strategy_id: str
    engine_id: str
    underlying: str
    direction: int
    legs: list[dict[str, Any]]           # instrument_id, side, qty, lot_size, tick_size
    opened_ms: int
    entry_value: float = 0.0             # per unit, executable
    initial_stop: float = 0.0
    target: float = 0.0
    R: float = 0.0
    stop: float = 0.0
    peak_value: float = 0.0
    ratchet: str = "R0_INACTIVE"
    invalidation_level: float | None = None
    max_hold_min: float = 30.0
    status: str = "OPEN"                 # OPEN, EXITING, CLOSED
    valuation_state: str = "VALID"
    last_value: float | None = None
    last_value_ms: int | None = None
    last_valid_bids: dict[str, float] = field(default_factory=dict)
    pending_stop_hits: list[int] = field(default_factory=list)
    value_bars: list[float] = field(default_factory=list)     # 1-minute closes of position value
    value_highs: list[float] = field(default_factory=list)
    value_lows: list[float] = field(default_factory=list)
    _bar_minute: int | None = None
    exit_reason: str | None = None
    exit_label: str | None = None        # e.g. ESTIMATED_EXIT
    round_trip_cost_per_unit: float = 0.0
    mfe: float = 0.0
    mae: float = 0.0
    regime_code_at_entry: int | None = None
    marks: list[dict[str, Any]] = field(default_factory=list)   # 10-second value/stop marks for charts

    def open_qty(self, ledger: "FillLedger") -> dict[str, int]:
        return ledger.open_qty(self.trade_id)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("value_bars", "value_highs", "value_lows", "pending_stop_hits", "_bar_minute"):
            d.pop(k, None)
        return d


class FillLedger:
    """The authoritative list of PAPER_FILLs. P10 recomputes everything from it."""

    def __init__(self) -> None:
        self.fills: list[dict[str, Any]] = []

    def add(self, f: dict[str, Any]) -> None:
        self.fills.append(f)

    def for_trade(self, trade_id: str) -> list[dict[str, Any]]:
        return [f for f in self.fills if f["trade_id"] == trade_id]

    def open_qty(self, trade_id: str) -> dict[str, int]:
        """Q_open = sum(entry fills) - sum(exit fills), per leg (spec 7.1)."""
        q: dict[str, int] = {}
        for f in self.for_trade(trade_id):
            sgn = 1 if f["purpose"] == "ENTRY" else -1
            q[f["instrument_id"]] = q.get(f["instrument_id"], 0) + sgn * f["qty"]
        return q


class FillModel:
    """v1 fill model (spec 6.4). Version is recorded on every fill."""

    def __init__(self, cfg: Config, new_id: Callable[..., str], ledger: FillLedger) -> None:
        self.cfg, self.new_id, self.ledger = cfg, new_id, ledger
        self.version = cfg.execution["fill_model_version"]

    def try_fill(self, order: PaperOrder, quotes: dict[str, Observation], now_ms: int,
                 fast_market: bool) -> list[dict[str, Any]]:
        if order.closed:
            return []
        if now_ms < order.eligible_ms:
            return []
        timeout = self.cfg.execution["rest_timeout_s"] * 1000
        max_age = self.cfg.cvmd["profiles"]["DQ-09" if order.purpose == "EXIT" else "DQ-07"]["max_age_ms"]
        new: list[dict[str, Any]] = []

        def executable(leg: OrderLeg) -> tuple[float, int] | None:
            q = quotes.get(leg.instrument_id)
            if q is None or q.bid is None or q.ask is None or now_ms - q.quote_ms > max_age:
                return None
            tick = 0.05
            slip = self.cfg.execution["slippage_ticks"] * tick if fast_market else 0.0
            buying = leg.side == "BUY"
            px = (q.ask + slip) if buying else (q.bid - slip)
            avail = (q.ask_qty if buying else q.bid_qty) or 0
            if leg.limit is not None and ((buying and px > leg.limit) or (not buying and px < leg.limit)):
                return None
            return round(px, 2), int(avail)

        if len(order.legs) > 1 and order.purpose == "ENTRY":
            # Multi-leg: all legs fillable in the same evaluation, or none.
            ex = [executable(l) for l in order.legs]
            if all(e is not None and e[1] >= l.qty - l.filled for e, l in zip(ex, order.legs)):
                for e, l in zip(ex, order.legs):
                    new.append(self._fill(order, l, e[0], l.qty - l.filled, now_ms, quotes, fast_market))
        else:
            for l in order.legs:
                if l.filled >= l.qty:
                    continue
                e = executable(l)
                if e is None:
                    continue
                q = min(l.qty - l.filled, e[1])
                lot = self._lot(l)
                q = (q // lot) * lot
                if q > 0:
                    new.append(self._fill(order, l, e[0], q, now_ms, quotes, fast_market))
        if all(l.filled >= l.qty for l in order.legs):
            order.status, order.closed = "FILLED", True
        elif any(l.filled for l in order.legs):
            order.status = "PARTIAL"
        # Entry remainders rest up to 10 s, then are cancelled. Exit orders
        # never time out: residual quantity stays OPEN until it fills.
        if order.purpose == "ENTRY" and not order.closed and now_ms - order.eligible_ms > timeout:
            order.status = "PARTIAL" if any(l.filled for l in order.legs) else "UNFILLED"
            order.reason, order.closed = "EXE_REST_TIMEOUT", True
        return new

    @staticmethod
    def _lot(leg: OrderLeg) -> int:
        return leg.lot_size or 1

    def _fill(self, order, leg, px, qty, now_ms, quotes, fast) -> dict[str, Any]:
        leg.filled += qty
        q = quotes[leg.instrument_id]
        f = {"fill_id": self.new_id(now_ms), "order_id": order.order_id, "trade_id": order.trade_id,
             "purpose": order.purpose, "instrument_id": leg.instrument_id, "side": leg.side,
             "qty": qty, "price": px, "fill_ms": now_ms, "label": "PAPER_FILL",
             "fill_model_version": self.version, "fast_market_slippage": fast,
             "quote": {"bid": q.bid, "ask": q.ask, "bid_qty": q.bid_qty, "ask_qty": q.ask_qty,
                       "exchange_ms": q.exchange_ms, "receive_ms": q.quote_ms, "provenance": q.provenance.value},
             "quote_age_ms": now_ms - q.quote_ms}
        leg.fills.append(f)
        self.ledger.add(f)
        return f


class ExitManager:
    """Evaluates every open position at least once per second (gate G14)."""

    def __init__(self, cfg: Config, new_id: Callable[..., str]) -> None:
        self.cfg, self.new_id = cfg, new_id

    def value(self, pos: Position, quotes: dict[str, Observation], now_ms: int) -> tuple[float | None, int | None]:
        """Executable value per unit: bid for long legs, ask for short legs."""
        total, worst_age = 0.0, 0
        for leg in pos.legs:
            q = quotes.get(leg["instrument_id"])
            if q is None or q.bid is None or q.ask is None:
                return None, None
            age = now_ms - q.quote_ms
            worst_age = max(worst_age, age)
            total += q.bid if leg["side"] == "BUY" else -q.ask
            pos.last_valid_bids[leg["instrument_id"]] = q.bid if leg["side"] == "BUY" else q.ask
        return total, worst_age

    def _premium_atr(self, pos: Position) -> float | None:
        if len(pos.value_bars) < 15:
            return None
        a = ind.atr(pos.value_highs, pos.value_lows, pos.value_bars, 14)
        return a[-1]

    def evaluate(self, pos: Position, quotes: dict[str, Observation], now_ms: int,
                 platform_state: str, underlying_1m_close: float | None,
                 regime_direction: int | None, bar_closed: bool) -> tuple[str | None, list[dict]]:
        """Returns (exit reason or None, ratchet/outage events)."""
        events: list[dict] = []
        cfg = self.cfg
        s = cfg.session
        if pos.status != "OPEN":
            return None, events
        if platform_state == "HALTED":
            return "EXIT_EMERGENCY", events

        V, age = self.value(pos, quotes, now_ms)
        out = cfg.data_outage
        if V is None or age is None or age > out["degraded_ms"]:
            state = "UNKNOWN" if (age is None or age > out["unknown_ms"]) else "DEGRADED"
            if state != pos.valuation_state:
                events.append({"type": "VALUATION_" + state, "position_id": pos.position_id,
                               "age_ms": age, "ts_ms": now_ms,
                               "alert": "P1" if state == "UNKNOWN" else "P2"})
            pos.valuation_state = state
            t = ms_to_ist(now_ms).time()
            if t >= parse_hhmm(s["outage_close"]):
                pos.exit_label = "ESTIMATED_EXIT"
                return "EXIT_OUTAGE_SQUARE_OFF", events
            # Keep the stop unchanged; exit on the first valid quote at or below it.
            return None, events
        pos.valuation_state = "VALID"
        pos.last_value, pos.last_value_ms = V, now_ms
        pos.peak_value = max(pos.peak_value, V)
        pos.mfe = max(pos.mfe, V - pos.entry_value)
        pos.mae = min(pos.mae, V - pos.entry_value)
        self._bar(pos, V, now_ms)

        # Priority 2: hard stop.
        if V <= pos.initial_stop:
            return "EXIT_HARD_STOP", events
        # Priority 3: thesis invalidation, on a 1-minute bar close.
        if bar_closed and underlying_1m_close is not None and pos.invalidation_level is not None:
            if (pos.direction > 0 and underlying_1m_close < pos.invalidation_level) or \
                    (pos.direction < 0 and underlying_1m_close > pos.invalidation_level):
                return "EXIT_THESIS_INVALIDATION", events
        if bar_closed and regime_direction is not None and regime_direction == -pos.direction:
            return "EXIT_REGIME_FLIP", events
        # Priority 4: ratchet stop, 2 consecutive quotes at least 500 ms apart.
        if pos.ratchet not in ("R0_INACTIVE",) and V <= pos.stop:
            hits = [t for t in pos.pending_stop_hits if now_ms - t < 5000]
            if not hits or now_ms - hits[-1] >= cfg.ratchet["confirm_gap_ms"]:
                hits.append(now_ms)
            pos.pending_stop_hits = hits
            if len(hits) >= cfg.ratchet["confirm_quotes"]:
                pos.ratchet = "R6_EXIT_TRIGGERED"
                return "EXIT_RATCHET_STOP", events
        else:
            pos.pending_stop_hits = []
        # Priority 5: target.
        if V >= pos.target:
            return "EXIT_TARGET", events
        # Priority 6: time exit.
        held_min = (now_ms - pos.opened_ms) / 60_000
        # Optional (9 Dec 2026, off by default): once the ratchet protects the trade, let the ratchet manage it
        # past the maximum hold time (square-off still applies).
        protected = self.cfg.ratchet.get("extend_hold_when_protected") and pos.ratchet != "R0_INACTIVE"
        if held_min >= pos.max_hold_min and not protected:
            return "EXIT_TIME_MAX_HOLD", events
        if ms_to_ist(now_ms).time() >= parse_hhmm(s["square_off"]):
            return "EXIT_TIME_SQUARE_OFF", events

        events += self._ratchet(pos, V, now_ms)
        return None, events

    def _bar(self, pos: Position, V: float, now_ms: int) -> None:
        minute = now_ms // 60_000
        if pos._bar_minute != minute:
            pos._bar_minute = minute
            pos.value_bars.append(V)
            pos.value_highs.append(V)
            pos.value_lows.append(V)
        else:
            pos.value_bars[-1] = V
            pos.value_highs[-1] = max(pos.value_highs[-1], V)
            pos.value_lows[-1] = min(pos.value_lows[-1], V)

    def _keep_share(self, peak_R: float) -> float:
        """Share of the (stepped) peak gain the stepped trail keeps. keep_share_tiers (9 Dec 2026, empty = off):
        [[peak_R, share], ...]; the highest tier whose peak_R is reached wins, else step_keep_share."""
        rc = self.cfg.ratchet
        share = float(rc.get("step_keep_share", 0.5))
        for lvl, sh in sorted(rc.get("keep_share_tiers") or []):
            if peak_R + 1e-9 >= float(lvl):
                share = max(share, float(sh))
        return share

    def _ratchet(self, pos: Position, V: float, now_ms: int) -> list[dict]:
        """R0–R7 state machine. The stop is monotonic: never lowered."""
        rc = self.cfg.ratchet
        R = pos.R
        if R <= 0:
            return []
        gain_R = (V - pos.entry_value) / R
        new_state, new_stop = pos.ratchet, pos.stop
        if pos.ratchet == "R0_INACTIVE" and gain_R >= rc["activate_r"]:
            new_state = "R2_INITIAL_PROTECTION"   # R1 confirmed in the same evaluation
            new_stop = pos.entry_value + pos.round_trip_cost_per_unit
        if gain_R >= rc["lock_r"] and pos.ratchet in ("R0_INACTIVE", "R1_ACTIVATED", "R2_INITIAL_PROTECTION"):
            new_state = "R3_PROFIT_LOCKED"
            new_stop = max(new_stop, pos.entry_value + rc["lock_stop_r"] * R)
        # Stepped trail (Manoj, 8 Dec 2026: "ratchet should increase based on the position value"). Once active,
        # every further step_r of peak gain moves the stop up to keep step_keep_share of that peak gain, so the
        # stop follows the position up in small steps instead of waiting for +1.5R.
        step = rc.get("step_r") or 0
        if step > 0 and (pos.ratchet != "R0_INACTIVE" or new_state != "R0_INACTIVE"):
            peak_R = (pos.peak_value - pos.entry_value) / R
            stepped = math.floor(peak_R / step + 1e-9) * step
            if stepped >= rc["activate_r"]:
                new_stop = max(new_stop, pos.entry_value + pos.round_trip_cost_per_unit,
                               pos.entry_value + self._keep_share(stepped) * stepped * R)
        if pos.ratchet in ("R3_PROFIT_LOCKED", "R4_PROFIT_EXTENDING") and gain_R > rc["lock_r"]:
            patr = self._premium_atr(pos)
            if patr is not None:
                new_state = "R4_PROFIT_EXTENDING"
                new_stop = max(new_stop, pos.peak_value - rc["trail_atr_multiple"] * patr)
        if gain_R >= rc["strong_r"]:
            new_state = "R5_STRONG_PROTECTION"
            new_stop = max(new_stop, pos.entry_value + rc["strong_keep_share"] * (pos.peak_value - pos.entry_value))
        new_stop = max(pos.stop, new_stop)    # monotonic
        events = []
        if new_stop > pos.stop + 1e-9 or new_state != pos.ratchet:
            events.append({"type": "RATCHET", "ratchet_event_id": self.new_id(now_ms),
                           "position_id": pos.position_id, "trade_id": pos.trade_id,
                           "from_state": pos.ratchet, "to_state": new_state,
                           "previous_stop": round(pos.stop, 2), "new_stop": round(new_stop, 2),
                           "reference_value": round(V, 2),
                           "reason": f"gain {gain_R:.2f}R, peak {(pos.peak_value - pos.entry_value) / R:.2f}R",
                           "version": "ratchet-1.1.0", "ts_ms": now_ms})
            pos.ratchet, pos.stop = new_state, new_stop
        return events
