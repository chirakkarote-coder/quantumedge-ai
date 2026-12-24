"""The decision chain, wired end to end (spec Sections 2 and 9).

`Platform` consumes a time-ordered stream of observations and option chain
snapshots (from a recorded DhanHQ session or the simulator) and runs:

  CVMD -> candles/features -> regime -> ORACLE -> strategy engines ->
  selection -> supervisor -> entry validation -> risk -> paper order ->
  fill model -> exit manager / ratchet -> reconciliation -> journal

In production these are separate services joined by Redis Streams; here they
run in one process so a replay is deterministic and testable. Every step still
publishes its versioned event to the bus (topics in common/events.py).
"""
from __future__ import annotations

import copy
import os

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Iterable

from .common.clock import in_window, minutes_since_open, ms_to_ist
from .common.enums import OperatingState, Provenance, Quality
from .common.events import TOPICS, Envelope
from .common.ids import DeterministicIds, uuid7
from .common.models import ChainSnapshot, Instrument, Observation
from .config import Config
from .p00_platform.mode import verify_live_lock
from .p00_platform.state import PlatformState
from .p03_cvmd.service import CVMD
from .p04_features.candles import CandleBook
from .p04_features.features import FeatureEngine
from .p05_regime.classifier import RegimeClassifier, missing_mandatory_inputs
from .p05_regime.intelligence import RegimeIntelligence
from .p06_oracle.oracle import Oracle
from .p06_oracle.horizons import LiveHeads
from .p06_oracle.validation import _open_ms
from .p07_strategy.engine import ENGINES, MarketContext, StrategyService
from .p07_strategy.costs import round_trip
from .p08_authorisation.authorise import EntryValidator, RiskService, Supervisor
from .p09_execution.paper import ExitManager, FillLedger, FillModel, OrderLeg, PaperOrder, Position
from .p10_reconciliation.reconcile import analytics, reconcile
from .p11_learning.journal import Journal, learning_eligibility
from .store.bus import EventBus

log = logging.getLogger(__name__)


MARK_MS = 10_000      # P&L curve and position marks every 10 s (display and trade analysis)
RECHECK_MS = 10_000   # entry re-check cadence between 5-minute signals
MARK_KEEP = 2_600    # > one session (09:00-16:00) of 10-second marks


@dataclass
class Trade:
    trade_id: str
    candidate: Any
    risk: dict[str, Any]
    authorisation: dict[str, Any]
    entry_order: PaperOrder
    status: str = "ORDERED"
    position: Position | None = None
    exit_order: PaperOrder | None = None
    record: dict[str, Any] = field(default_factory=dict)
    snapshot: dict[str, Any] = field(default_factory=dict)   # journal entry snapshot (display only, not published)


def _scale_payoff(pf: dict | None, qty: int) -> dict | None:
    """Re-scale a 1-lot payoff profile to the quantity actually filled (display only)."""
    if not pf or not pf.get("qty") or not qty or qty == pf["qty"]:
        return pf
    f = qty / pf["qty"]
    out = dict(pf, qty=qty, costs=round(pf["costs"] * f, 2))
    out["points"] = [{"S": p["S"], "expiry": round(p["expiry"] * f, 2),
                      "now": None if p["now"] is None else round(p["now"] * f, 2)} for p in pf["points"]]
    for k in ("max_profit_in_range", "max_loss_in_range", "max_loss", "max_profit"):
        if out.get(k) is not None:
            out[k] = round(out[k] * f, 2)
    return out


class Platform:
    def __init__(self, cfg: Config, universe: dict[str, Instrument], session_date: date,
                 bus: EventBus | None = None, deterministic_seed: str | None = None,
                 allow_synthetic: bool = False, allow_modelled: bool = False) -> None:
        self.cfg = cfg
        if allow_synthetic or allow_modelled:
            # SYNTHETIC (simulator) or ESTIMATED (DhanHQ history with modelled bid/ask) data may pass
            # REAL-only gates in research runs; every record keeps its own provenance label.
            self.cfg = Config({**cfg, "allow_synthetic": allow_synthetic, "allow_modelled": allow_modelled})
        self.universe = universe
        self.session_date = session_date
        self.bus = bus or EventBus()
        self.new_id = DeterministicIds(deterministic_seed) if deterministic_seed else uuid7
        self.lock = verify_live_lock(self.cfg)
        self.state = PlatformState()
        if not self.lock.engaged:
            self.state.set(OperatingState.HALTED, "LIVE_LOCK_CHECK_FAILED")
        self.cvmd = CVMD(self.cfg, universe)
        self.candles = CandleBook((1, 5, 15))
        self.index_ticks: dict[str, list[tuple[int, float]]] = {}
        # 10-second entry re-check between 5-minute signals (Manoj, 4 Dec 2026). Changes the strategy's
        # behaviour, so trades it opens are labelled UNVALIDATED until the rules are re-tested with it.
        self.entry_recheck = os.environ.get("QE_ENTRY_RECHECK", "1").strip() != "0"
        self._last_signal: dict[str, tuple] = {}
        self._recheck_slot = 0
        # Manoj 2026-12-04: scalping setups may place PAPER trades, labelled UNVALIDATED (QE_SCALP_PAPER=0 turns it off)
        self.scalp_paper = os.environ.get("QE_SCALP_PAPER", "1").strip() != "0"
        self.scalp_log: list[dict] = []
        self.recheck_stats = {"checks": 0, "selected": 0, "entered": 0}   # display only: any-interval chart bars
        self.on_trade_closed = None       # host hook: save each closed paper trade to the journal (8 Dec 2026)
        self.journal_iv_rank = None       # host hook: IV Rank from stored IV history for the entry snapshot
        self.journal_unsaved: dict[str, str] = {}    # trades whose last save failed, retried every 10 s (22 Dec 2026)
        self.on_journal_retry = None     # host hook: rebuild CSV files that could not be written
        self.on_trade_update = None       # host hook: save an OPEN / EXITING trade as it happens (8 Dec 2026)
        self.on_event = None              # host hook: save each selection and decision record (9 Dec 2026, display only)
        self._jsaved: dict[str, tuple[int, float]] = {}   # trade id -> (engine ms, wall s) of the last open save
        self.features = FeatureEngine(self.cfg, self.candles)
        self.regime = RegimeClassifier(self.cfg)
        # Regime spec v1.0: advisory only, never gates a trade. Warm start from saved REAL histories when the app sets a folder.
        self.intel = RegimeIntelligence(os.environ.get("QE_INTEL_STATE_DIR") or None)
        self.oracle = Oracle(self.new_id)
        from .p06_oracle.validation import OracleValidator
        self.ofv = OracleValidator(session_date)   # ORACLE validation (display only); history/storage set by the host
        self.heads = LiveHeads(session_date)        # ORACLE 1M-60M heads, one forecast per interval window (display only)
        self.strategy = StrategyService(self.cfg, self.new_id)
        self.entry = EntryValidator(self.cfg, self.cvmd, self.new_id)
        self.risk = RiskService(self.cfg, self.new_id)
        self.supervisor = Supervisor(self.cfg, self.new_id)
        self.ledger = FillLedger()
        self.fills = FillModel(self.cfg, self.new_id, self.ledger)
        self.exits = ExitManager(self.cfg, self.new_id)
        self.journal = Journal()
        self.engine_status = {e: "ACTIVE" for e in ENGINES}

        self.now_ms = 0
        self.catching_up = False                  # live start mid-session: replaying the morning, no entries
        from .p07_strategy.scalping import ScalpingEngine
        self.scalping = ScalpingEngine()          # identification; triggers become UNVALIDATED paper trades via _scalp_trade
        self.study = None                         # research runs only: per-strategy, per-regime study (no orders)
        self.last_lock_check_ms = 0
        self.last_exit_eval_s = 0
        self.last_spot_by_s: dict[str, tuple[int, float]] = {}
        self.fast_market: dict[str, bool] = defaultdict(bool)
        self.trades: dict[str, Trade] = {}
        self.latest_regime: dict[str, dict] = {}
        self.latest_features: dict[str, dict] = {}
        self.latest_candidates: dict[str, list[dict]] = {}
        self.pnl_series: list[dict] = []          # 10-second realised / unrealised P&L for charts
        self._pnl_minute: int | None = None
        self.selections: list[dict] = []
        self.no_trades: list[dict] = []
        self.decisions: list[dict] = []
        self.alerts: list[dict] = []
        self.closed_1m: dict[str, float] = {}
        self.underlyings = list(self.cfg.markets["underlyings"])
        self.fut_ids = {u: self._current_future(u) for u in self.underlyings}
        self.provenance_seen: set[str] = set()

    # ---- helpers -------------------------------------------------------------
    def _current_future(self, u: str) -> str | None:
        today = self.session_date.isoformat()
        futs = sorted((i for i in self.universe.values() if i.underlying == u and i.kind == "FUT"
                       and (i.expiry or "") >= today), key=lambda i: i.expiry or "")
        return futs[0].instrument_id if futs else None

    def publish(self, key: str, payload: dict[str, Any], process: str, instrument_id: str | None = None,
                corr: str | None = None) -> dict:
        env = Envelope(event_id=self.new_id(self.now_ms), event_type=TOPICS[key].rsplit(".v", 1)[0],
                       process=process, config_version=self.cfg["config_version"],
                       instrument_id=instrument_id, exchange_ms=self.now_ms, event_ms=self.now_ms,
                       payload=payload, correlation_id=corr)
        doc = self.bus.publish(TOPICS[key], env)
        if corr:
            self.journal.record(corr, key, {"event_id": doc["event_id"], "ts_ms": self.now_ms, "payload": payload})
        return doc

    def alert(self, severity: str, code: str, detail: dict | None = None) -> None:
        a = {"severity": severity, "code": code, "ts_ms": self.now_ms, **(detail or {})}
        self.alerts.append(a)
        self.publish("alert", a, "P00")

    def minutes_left(self) -> float:
        return max(0.0, 375 - minutes_since_open(self.now_ms))

    # ---- event loop ------------------------------------------------------------
    def run(self, events: Iterable[tuple[int, str, Any]]) -> None:
        for ts, kind, item in events:
            self.step(ts, kind, item)
        self.end_of_session()

    def step(self, ts: int, kind: str, item: Any) -> None:
        self.now_ms = ts
        if ts - self.last_lock_check_ms >= 60_000:
            self.last_lock_check_ms = ts
            if not self.lock.engaged:
                self.state.set(OperatingState.HALTED, "LIVE_LOCK_CHECK_FAILED")
        if kind == "chain":
            self.cvmd.ingest_chain(item)
            return
        if kind != "obs":
            return  # depth: stored by the recorder; book-walking fills are a later step
        obs: Observation = self.cvmd.ingest(item)
        self.provenance_seen.add(obs.provenance.value)
        if obs.quality not in (Quality.VALID, Quality.DEGRADED):
            # A futures print with a last price but no bid/ask (DhanHQ 1-minute candles replayed for the
            # morning) is unusable for fills but still a real trade price, volume and OI: keep it for bars.
            fi = self.universe.get(obs.instrument_id)
            if (fi is not None and fi.kind == "FUT" and obs.ltp and obs.quality == Quality.INCOMPLETE
                    and set(obs.quality_reasons or []) <= {"DQ_MISSING_BID_ASK"}):
                self.candles.update(obs.instrument_id, ts, obs.ltp, obs.volume, obs.oi)
            return
        inst = self.universe[obs.instrument_id]
        if inst.kind == "IDX":
            self._track_fast_market(inst.underlying, obs)
            if inst.underlying in self.underlyings and obs.ltp:
                self._ofv_call(self.ofv.on_open, inst.underlying, ts, obs.ltp, self._regime_code(inst.underlying),
                               self.catching_up)
            closed = self.candles.update(obs.instrument_id, ts, obs.ltp)
            self.index_ticks.setdefault(obs.instrument_id, []).append((ts, obs.ltp))
            for c in closed:
                self.publish("candle", c.to_dict(), "P04", obs.instrument_id)
                if c.timeframe == 1:
                    self.closed_1m[inst.underlying] = c.close
                    # score ORACLE forecasts on every 1-minute close, so 1- and 3-minute horizons are
                    # checked at their own time and not at the next 5-minute bar
                    self.oracle.mark_to_market(inst.underlying, ts, c.close)
                    if inst.underlying in self.underlyings:
                        self._ofv_call(self.ofv.on_bar, inst.underlying, c.start_ms + 60_000, c.close, c.high, c.low,
                                       self._regime_code(inst.underlying), self.catching_up)
                        if self.heads.history is not None:
                            self._ofv_call(self.heads.on_bar, inst.underlying, c.start_ms + 60_000, c.open, c.high, c.low,
                                           c.close, _open_ms(self.session_date))
                    if inst.underlying in self.underlyings:
                        self._scalp(inst.underlying)
                if c.timeframe == 5 and inst.underlying in self.underlyings:
                    self.decision_cycle(inst.underlying)
        elif inst.kind == "FUT":
            self.candles.update(obs.instrument_id, ts, obs.ltp or obs.mid, obs.volume, obs.oi)
        if self.entry_recheck and not self.catching_up and ts // RECHECK_MS != self._recheck_slot:
            self._recheck_slot = ts // RECHECK_MS
            for und in self.underlyings:
                self.entry_recheck_cycle(und)
        self._work_orders()
        if ts // 1000 > self.last_exit_eval_s:
            self.last_exit_eval_s = ts // 1000
            self._manage_positions()
            self.closed_1m.clear()
        if ts // MARK_MS != self._pnl_minute:
            self._pnl_minute = ts // MARK_MS
            self._mark_pnl()

    def _mark_pnl(self) -> None:
        """Every 10 seconds: mark open positions and record the day's P&L curve (display only)."""
        self._retry_saves()
        unreal = 0.0
        for t in self.trades.values():
            pos = t.position
            if pos is None or t.status not in ("OPEN", "EXITING") or pos.last_value is None:
                continue
            qty = pos.legs[0]["qty"] if pos.legs else 0
            u = (pos.last_value - pos.entry_value) * qty
            unreal += u
            spot = self.cvmd.latest.get(f"NSE_IDX_{pos.underlying}")
            pos.marks.append({"t": self.now_ms, "value": round(pos.last_value, 2), "stop": pos.stop,
                              "target": pos.target, "pnl": round(u, 2),
                              "spot": spot.ltp if spot else None,
                              "quote_age_ms": (self.now_ms - pos.last_value_ms) if pos.last_value_ms else None})
            del pos.marks[:-MARK_KEEP]
        real = self.risk.book.realised_today
        self.pnl_series.append({"t": self.now_ms, "realised": round(real, 2), "unrealised": round(unreal, 2),
                                "total": round(real + unreal, 2)})
        del self.pnl_series[:-MARK_KEEP]

    def _track_fast_market(self, u: str, obs: Observation) -> None:
        s = obs.exchange_ms // 1000
        prev = self.last_spot_by_s.get(u)
        if prev and s > prev[0]:
            self.fast_market[u] = abs(obs.ltp / prev[1] - 1) * 100 > self.cfg.execution["fast_market_move_pct"]
        if not prev or s > prev[0]:
            self.last_spot_by_s[u] = (s, obs.ltp)

    # ---- Stages 03–14 on each closed 5-minute bar --------------------------------
    def decision_cycle(self, u: str) -> None:
        now = self.now_ms
        corr = self.new_id(now)
        und_id = f"NSE_IDX_{u}"
        g4 = self.cvmd.gate("DQ-04", und_id, now)
        if not g4.ok:
            self.state.halted_underlyings[u] = "DQ_UNDERLYING_" + "_".join(g4.reasons)
        else:
            self.state.halted_underlyings.pop(u, None)
        expiries = self.strategy.tradeable_expiries(self._ctx_stub(u))
        chains = {e: self.cvmd.chains[(u, e)] for e in expiries if (u, e) in self.cvmd.chains}
        chain = chains.get(expiries[0]) if expiries else None
        if chain and not self.cvmd.chain_gate(u, chain.expiry, now).ok:
            chain = None
        und_obs = self.cvmd.latest.get(und_id)
        src_prov = und_obs.provenance if und_obs else Provenance.UNAVAILABLE
        fs = self.features.compute(u, now, self.fut_ids.get(u), chain, src_prov)
        fs.ctx["liquidity_state"] = self._liquidity_state(u, expiries, fs)
        self.latest_features[u] = fs.to_dict()
        self.publish("feature", {"underlying": u, "D": fs.D, "coverage": fs.coverage,
                                 "families": fs.families, "limitations": fs.limitations}, "P04", und_id, corr)

        days = 1.0
        if expiries:
            days = max((date.fromisoformat(expiries[0]) - self.session_date).days, 0) + self.minutes_left() / 375
        blocked = not g4.ok
        if self.cfg.regime.get("mandatory_inputs_extended", False):
            # SDD decision 8 (off by default): futures volume/OI and ATM quotes are mandatory too.
            missing = missing_mandatory_inputs(fs)
            if missing:
                blocked = True
                fs.limitations.extend(f"MANDATORY_MISSING_{m}" for m in missing)
        regime = self.regime.evaluate(fs, minutes_left=self.minutes_left(), days_to_expiry=days,
                                      mandatory_blocked=blocked, any_degraded=g4.result.value == "PASS_WITH_RESTRICTIONS")
        rd = regime.to_dict()
        self.latest_regime[u] = rd
        self.publish("regime", rd, "P05", und_id, corr)
        try:
            fid = self.fut_ids.get(u)
            self.intel.update(u, now, fs.ctx, self.cvmd.latest.get(fid) if fid else None, chain,
                              days_to_expiry=days, existing_code=regime.regime_code,
                              session=str(self.session_date), real=src_prov == Provenance.REAL)
        except Exception:  # noqa: BLE001 - advisory engine must never stop the pipeline
            self.intel_errors = getattr(self, "intel_errors", 0) + 1

        spot = fs.ctx.get("close")
        self.oracle.mark_to_market(u, now, spot or 0)
        fcs = self.oracle.forecast(u, now, spot, fs.ctx.get("closes") or [], fs.ctx.get("atm_iv"),
                                   self.minutes_left(), regime.invalidation.get("level"),
                                   fs.ctx.get("chain_id")) if spot else []
        for f in fcs:
            self.publish("forecast", f.to_dict(), "P06", und_id, corr)

        self._last_signal[u] = (fs, fcs)
        if self.catching_up:
            # Past bars while the app catches up after a mid-session start: regime, features and
            # forecasts are rebuilt, but no strategy is run, because a trade on an old bar would not be real time.
            return
        ctx = MarketContext(u, now, regime, fs, fcs, chains, self.cvmd.latest, self.universe, self.session_date,
                            risk_precheck=lambda und: self._precheck(und), engine_status=self.engine_status)
        if self.study is not None:
            try:
                self.study.on_decision(ctx)
            except Exception as e:  # noqa: BLE001  research must never break a decision
                self.study.skipped["ERROR_" + type(e).__name__] += 1
        cands = self.strategy.discover(ctx)
        for c in cands:
            self.strategy.evaluate(c, ctx)
        sel, proposals = self.strategy.select(cands, ctx)
        sel["correlation_id"] = corr
        if self.study is not None and hasattr(self.study, "on_candidates"):
            try:
                self.study.on_candidates(u, now, cands, sel)     # replay trade analysis (research, no orders)
            except Exception as e:  # noqa: BLE001
                self.study.skipped["ERROR_" + type(e).__name__] += 1
        self.latest_candidates[u] = [c.to_dict() for c in cands]
        for c in cands:
            self.publish("candidate", c.to_dict(), "P07", und_id, corr)
        self.publish("selection", sel, "P07", und_id, corr)
        self.selections.append(sel)
        self._emit("selection", sel)

        if sel["decision"] != "SELECTED":
            if sel["decision"] == "NO_TRADE":
                self.no_trades.append(sel)
            return

        open_dirs = {t.candidate.underlying: t.candidate.direction for t in self.trades.values()
                     if t.status in ("ORDERED", "OPEN", "EXITING")}
        sup_recs, keep = self.supervisor.coordinate(proposals, now, self.lock.engaged, open_dirs, self.engine_status)
        for r in sup_recs:
            self._decision(r, corr)
        if keep is None:
            self.no_trades.append({**sel, "decision": "NO_TRADE",
                                   "no_trade_reasons": sorted({c for r in sup_recs for c in r["reason_codes"]})})
            return
        allowed, why = self.state.new_entries_allowed(u)
        ent = self.entry.validate(keep, regime, now, now, self.risk.daily_halted())
        if not allowed:
            ent["outcome"], ent["reason_codes"] = "REJECTED", ent["reason_codes"] + [why]
        extra = self._entry_filter_reasons(u, keep.direction, regime, fs.ctx.get("close"), fs.ctx.get("atr"), now)
        if extra:
            ent["outcome"], ent["reason_codes"] = "REJECTED", ent["reason_codes"] + extra
        self._decision(ent, corr)
        if ent["outcome"] != "ENTRY_VALID":
            keep.state = "REJECTED"
            self.no_trades.append({**sel, "decision": "NO_TRADE", "no_trade_reasons": ent["reason_codes"]})
            return
        keep.state = "ENTRY_VALID"
        rsk = self.risk.approve(keep, regime, now)
        self._decision(rsk, corr)
        if rsk["outcome"] not in ("APPROVED", "REDUCED"):
            keep.state = "RISK_REJECTED"
            self.no_trades.append({**sel, "decision": "NO_TRADE", "no_trade_reasons": rsk["reason_codes"]})
            return
        keep.state = "RISK_APPROVED"
        auth = self.supervisor.authorise(keep, rsk, now)
        self._decision(auth, corr)
        self.publish("authorisation", auth, "P08", und_id, corr)
        keep.state = "AUTHORISED_FOR_PAPER"
        self._place_entry(keep, rsk, auth, corr)

    def entry_recheck_cycle(self, u: str) -> None:
        """Every 10 s between 5-minute signals: re-run strategy selection and the entry gates on live
        quotes, with the regime and features of the last closed 5-minute bar. Only a selection that
        passes every gate is acted on and logged, so the 5-minute decision log is unchanged."""
        regime = self.regime.current.get(u)
        last = self._last_signal.get(u)
        if regime is None or last is None or not self.lock.engaged:
            return
        if any(t.candidate.underlying == u and t.status in ("ORDERED", "OPEN", "EXITING") for t in self.trades.values()):
            return
        if not self.cvmd.gate("DQ-04", f"NSE_IDX_{u}", self.now_ms).ok:
            return
        fs0, fcs = last
        und = self.cvmd.latest.get(f"NSE_IDX_{u}")
        if und is None or und.ltp is None:
            return
        fs = copy.copy(fs0)
        fs.ctx = {**fs0.ctx, "close": und.ltp}       # strikes picked around the live spot
        expiries = self.strategy.tradeable_expiries(self._ctx_stub(u))
        chains = {e: self.cvmd.chains[(u, e)] for e in expiries if (u, e) in self.cvmd.chains}
        ctx = MarketContext(u, self.now_ms, regime, fs, fcs, chains, self.cvmd.latest, self.universe, self.session_date,
                            risk_precheck=lambda x: self._precheck(x), engine_status=self.engine_status)
        self.recheck_stats["checks"] += 1
        cands = self.strategy.discover(ctx)
        for c in cands:
            self.strategy.evaluate(c, ctx)
        sel, proposals = self.strategy.select(cands, ctx)
        if sel["decision"] != "SELECTED":
            return
        open_dirs = {t.candidate.underlying: t.candidate.direction for t in self.trades.values()
                     if t.status in ("ORDERED", "OPEN", "EXITING")}
        sup_recs, keep = self.supervisor.coordinate(proposals, self.now_ms, self.lock.engaged, open_dirs, self.engine_status)
        if keep is None:
            return
        allowed, _ = self.state.new_entries_allowed(u)
        ent = self.entry.validate(keep, regime, self.now_ms, self.now_ms, self.risk.daily_halted())
        if not allowed or ent["outcome"] != "ENTRY_VALID":
            return
        if self._entry_filter_reasons(u, keep.direction, regime, und.ltp, fs0.ctx.get("atr"), self.now_ms):
            return
        rsk = self.risk.approve(keep, regime, self.now_ms)
        if rsk["outcome"] not in ("APPROVED", "REDUCED"):
            return
        corr = self.new_id(self.now_ms)
        self.recheck_stats["selected"] += 1
        sel.update(correlation_id=corr, trigger="10S_RECHECK")
        self.selections.append(sel)
        self._emit("selection", sel)
        self.publish("selection", sel, "P07", f"NSE_IDX_{u}", corr)
        for r in sup_recs:
            self._decision(r, corr)
        self._decision(ent, corr)
        self._decision(rsk, corr)
        keep.state = "RISK_APPROVED"
        auth = self.supervisor.authorise(keep, rsk, self.now_ms)
        self._decision(auth, corr)
        self.publish("authorisation", auth, "P08", f"NSE_IDX_{u}", corr)
        keep.state = "AUTHORISED_FOR_PAPER"
        n0 = len(self.trades)
        self._place_entry(keep, rsk, auth, corr)
        if len(self.trades) > n0:
            self.recheck_stats["entered"] += 1
            t = list(self.trades.values())[-1]
            t.record.update(entry_trigger="10S_RECHECK", validation="UNVALIDATED (10-second entry re-check, not yet re-tested)")

    def _scalp(self, u: str) -> None:
        try:
            s = self.candles.get(f"NSE_IDX_{u}", 1)
            fid = self.fut_ids.get(u)
            f = self.candles.get(fid, 1) if fid else None
            last = self._last_signal.get(u)
            out = self.scalping.on_bar(u, list(s.closed) if s else [], list(f.closed) if f else [],
                                       self.latest_regime.get(u), last[1] if last else None, self.catching_up)
            if not self.catching_up:                 # alerts only on live bars, never on the morning rebuild
                for e in out.get("new_events") or []:
                    if e["kind"] in ("TRIGGERED", "INVALIDATED"):
                        self.alert(e["severity"], f"SCALP_{e['kind']}",
                                   {"underlying": u, "sid": e["sid"], "message": e["message"], "decision_use": False})
                if self.scalp_paper:
                    # A trigger is tried once, on its first bar. With entry_filters.scalp_retry_on_upgrade a trigger
                    # that was not yet eligible then is tried once more when it becomes eligible (e.g. volume arrives).
                    up = [{"kind": "TRIGGERED", "sid": sid} for sid in out.get("upgraded") or []] \
                        if (self.cfg.get("entry_filters") or {}).get("scalp_retry_on_upgrade") else []
                    for e in (out.get("new_events") or []) + up:
                        if e["kind"] != "TRIGGERED":
                            continue
                        setup = next((x for x in out.get("setups") or [] if x.get("sid") == e["sid"]), None)
                        if setup:
                            self._scalp_trade(u, setup)
                            self._emit("scalp_attempt", self.scalp_log[-1])   # kept on disk with its reasons
        except Exception:  # noqa: BLE001  identification must never stop the engine
            import logging
            logging.getLogger("qe.scalping").exception("scalping identification failed for %s", u)

    def _scalp_trade(self, u: str, s: dict) -> None:
        """Turn a triggered scalping setup into a PAPER trade: one lot-sized long ATM CE (bullish) or PE (bearish)
        on the first tradeable expiry, exited at the setup's stop on the index (1-minute close), the option
        target, 15 minutes, or square-off. The usual risk limits, contract filters and live lock all apply;
        the engine's 1.5 reward-to-risk gate does not (scalps only need a positive net reward after costs).
        Every trade is labelled UNVALIDATED until the scalping setups pass walk-forward validation."""
        now = self.now_ms
        rec = {"ts_ms": now, "underlying": u, "sid": s.get("sid"), "name": s.get("name"), "direction": s.get("direction"),
               "entry_ref": s.get("entry"), "stop_ref": s.get("stop"), "outcome": "NOT_ENTERED", "reasons": []}
        self.scalp_log = (self.scalp_log + [rec])[-100:]
        why = rec["reasons"]
        d = int(s.get("direction") or 0)
        if s.get("permission") != "ELIGIBLE FOR VALIDATION":
            why.append(f"SCALP_PERMISSION_{str(s.get('permission')).replace(' ', '_')}")
        if not d or not s.get("entry") or not s.get("stop"):
            why.append("SCALP_NO_LEVELS")
        if not self.lock.engaged:
            why.append("SUP_LIVE_LOCK_NOT_ENGAGED")
        if self.engine_status.get("SCALPING", "ACTIVE") != "ACTIVE":
            why.append("SUP_ENGINE_SCALPING_PAUSED")
        m = minutes_since_open(now)
        if m is None or not (5 <= m <= 345):
            why.append("SCALP_OUTSIDE_09:20-15:00")
        if any(t.candidate.underlying == u and t.status in ("ORDERED", "OPEN", "EXITING") for t in self.trades.values()):
            why.append("SUP_POSITION_OPEN_ON_UNDERLYING")
        if d and self.supervisor.reentry_blocked(u, d, now):
            why.append("SUP_REENTRY_BLOCK")
        ok, w = self.state.new_entries_allowed(u)
        if not ok:
            why.append(w)
        regime = self.regime.current.get(u)
        last = self._last_signal.get(u)
        if regime is None or last is None:
            why.append("SCALP_NO_REGIME_YET")
        if why:
            return
        flt = self.cfg.get("entry_filters") or {}
        if flt.get("scalp_regime_gates"):
            if regime.status not in ("CLASSIFIED", "CLASSIFIED_WITH_LIMITATIONS"):
                why.append("SCALP_REG_NOT_CLASSIFIED")
            if regime.confidence < self.cfg.regime["min_confidence_gate"]:
                why.append("SCALP_REG_CONFIDENCE")
            if regime.regime_code == 20:
                why.append("SCALP_REG_CHOPPY")
        und0 = self.cvmd.latest.get(f"NSE_IDX_{u}")
        why.extend(self._entry_filter_reasons(u, d, regime, und0.ltp if und0 and und0.ltp else s.get("entry"),
                                              last[0].ctx.get("atr"), now))
        if why:
            return
        und = self.cvmd.latest.get(f"NSE_IDX_{u}")
        spot = und.ltp if und and und.ltp else s["entry"]
        fs = copy.copy(last[0])
        fs.ctx = {**last[0].ctx, "close": spot}
        expiries = self.strategy.tradeable_expiries(self._ctx_stub(u))
        chains = {e: self.cvmd.chains[(u, e)] for e in expiries if (u, e) in self.cvmd.chains}
        ctx = MarketContext(u, now, regime, fs, last[1], chains, self.cvmd.latest, self.universe, self.session_date,
                            risk_precheck=lambda x: self._precheck(x), engine_status=self.engine_status)
        if not expiries:
            why.append("CON_NO_EXPIRY")
            return
        exp = expiries[0]
        step = self.strategy._strike_step(ctx, exp)
        kind = "CE" if d > 0 else "PE"
        q = self.strategy.quote(ctx, exp, round(spot / step) * step, kind)
        if q is None:
            why.append("CON_NO_QUOTE")
            return
        self.strategy._fill_greeks(q, ctx)
        expiry_day = exp == self.session_date.isoformat()
        if expiry_day and flt.get("scalp_expiry_cutoff") and \
                not in_window(now, self.cfg.session["open"], self.cfg.session["expiry_day_entry_cutoff"]):
            why.append("SCALP_EXPIRY_DAY_CUTOFF")
            return
        act = self.strategy._activity_pct(chains.get(exp), q.strike, kind, spot, step)
        bad = self.strategy._filters(q, 1, act, expiry_day, True, ctx)
        if bad:
            why.extend(bad)
            return
        risk_pts = abs(s["entry"] - s["stop"])
        # Optional (9 Dec 2026, off by default): a scalp's index stop is at least scalp_min_stop_atr x ATR (5-min)
        # from its entry, so ordinary 1-minute noise does not stop it out. The setup's own stop is kept when wider.
        k_atr = float(flt.get("scalp_min_stop_atr") or 0)
        atr0 = last[0].ctx.get("atr")
        if k_atr > 0 and atr0 and risk_pts < k_atr * atr0:
            risk_pts = k_atr * atr0
            s = {**s, "stop": s["entry"] - d * risk_pts, "stop_widened_from": s["stop"]}
            rec["stop_widened"] = round(risk_pts, 2)
        tgts = [t for t in (s.get("targets") or []) if (t - s["entry"]) * d > 0]
        reward_pts = abs(tgts[0] - s["entry"]) if tgts else 2 * risk_pts
        eco = self.strategy._economics_long(q, 1, reward_pts, risk_pts, 15.0)
        rec.update(option=f"{u} {exp} {q.strike:g} {kind}", net_rr=eco.get("net_rr"))
        if (eco.get("expected_net_reward") or 0) <= 0:
            why.append("ECO_SCALP_NO_NET_REWARD")
            return
        from .p07_strategy.engine import Candidate, Leg
        c = Candidate(self.new_id(now), "SCALPING", s["sid"], s.get("name") or s["sid"], "LONG_" + kind, u, d,
                      regime.as_of_ms, regime.regime_code, [f.forecast_id for f in last[1]],
                      legs=[Leg(q.instrument_id, "BUY", kind, q.strike, exp, q.lot_size, q.bid, q.ask, q.delta, q.iv)],
                      score=s.get("score"))
        c.economics = {**eco, "invalidation_level": s["stop"], "spot": spot}
        c.design = {"entry_price_limit": eco["entry_ref"], "time_stop_min": 15, "scalp_setup": {
            k: s.get(k) for k in ("sid", "name", "entry", "stop", "targets", "trigger", "invalidation", "score")}}
        c.state = "ENTRY_VALID"
        rsk = self.risk.approve(c, regime, now)
        if rsk["outcome"] not in ("APPROVED", "REDUCED"):
            why.extend(rsk["reason_codes"])
            return
        corr = self.new_id(now)
        self.publish("candidate", c.to_dict(), "P07", f"NSE_IDX_{u}", corr)
        sel = {"decision": "SELECTED", "candidate_id": c.candidate_id, "strategy_id": c.strategy_id,
               "underlying": u, "direction": d, "ts_ms": now, "correlation_id": corr, "trigger": "SCALP_TRIGGER",
               "regime_ts": regime.as_of_ms, "forecast_ids": c.forecast_ids, "validation": "UNVALIDATED"}
        self.publish("selection", sel, "P07", f"NSE_IDX_{u}", corr)
        self._emit("selection", sel)
        self._decision(rsk, corr)
        auth = self.supervisor.authorise(c, rsk, now)
        self._decision(auth, corr)
        self.publish("authorisation", auth, "P08", f"NSE_IDX_{u}", corr)
        c.state = "AUTHORISED_FOR_PAPER"
        n0 = len(self.trades)
        self._place_entry(c, rsk, auth, corr)
        if len(self.trades) > n0:
            t = list(self.trades.values())[-1]
            t.record.update(entry_trigger="SCALP_TRIGGER", scalp_setup=c.design["scalp_setup"],
                            validation="UNVALIDATED (scalping setup, not yet walk-forward validated)")
            rec.update(outcome="ORDERED", trade_id=t.trade_id, lots=rsk.get("lots"))

    def _entry_filter_reasons(self, u: str, direction: int, regime, spot: float | None, atr: float | None,
                              now_ms: int) -> list[str]:
        """Optional entry filters from config entry_filters (9 Dec 2026), applied on every entry path.
        "Move already spent": an earlier same-direction entry on this underlying within the lookback, and the
        index has since moved move_spent_atr x ATR further in the trade's direction; optionally also the
        regime's momentum dimension reading WEAKENING. Paper only.
        "Options unsuitable" (block_unsuitable): the regime's options_suitability dimension reads UNSUITABLE
        (thin liquidity / whipsaw), reason FLT_OPTIONS_UNSUITABLE."""
        flt = self.cfg.get("entry_filters") or {}
        out: list[str] = []
        if flt.get("block_unsuitable") and regime is not None and \
                (getattr(regime, "dimensions", None) or {}).get("options_suitability") == "UNSUITABLE":
            out.append("FLT_OPTIONS_UNSUITABLE")
        if flt.get("oracle_veto") and direction and self._oracle_vetoes(u, direction, now_ms, flt):
            out.append("FLT_ORACLE_VETO")
        if not flt.get("move_spent_enabled") or not direction:
            return out
        look = float(flt.get("move_spent_lookback_min") or 60) * 60_000
        prev = [r for r in self.supervisor.recent if r["underlying"] == u and r["direction"] == direction
                and 0 <= now_ms - r["ts_ms"] < look and r.get("spot")]
        if prev and spot is not None and atr:
            moved = (spot - prev[-1]["spot"]) * direction
            if moved >= float(flt.get("move_spent_atr") or 1.0) * atr:
                out.append("FLT_MOVE_SPENT")
        if flt.get("move_spent_weakening", True) and regime is not None and \
                (getattr(regime, "dimensions", None) or {}).get("momentum") == "WEAKENING":
            out.append("FLT_MOMENTUM_WEAKENING")
        return out

    def _oracle_vetoes(self, u: str, direction: int, now_ms: int, flt: dict) -> bool:
        """ORACLE veto (15 Dec 2026, entry_filters.oracle_veto): True when every horizon in oracle_veto_horizons
        (default 3M and 5M) has a forecast issued within oracle_veto_max_age_min minutes and all of them point
        against the trade (DOWN for a long call, UP for a long put). SIDEWAYS or a missing/stale forecast never
        vetoes. Uses the newest rolling ORACLE forecast per horizon issued at or before now."""
        horizons = [str(h) for h in (flt.get("oracle_veto_horizons") or ["3M", "5M"])]
        max_age = float(flt.get("oracle_veto_max_age_min") or 10) * 60_000
        against = "DOWN" if direction > 0 else "UP"
        try:
            st = self.ofv.u.get(u)
        except Exception:  # noqa: BLE001
            st = None
        if st is None or not horizons:
            return False
        latest: dict[str, dict] = {}
        for fid in reversed(st.order):
            r = st.recs.get(fid) or {}
            eng = r.get("engine")
            if eng in horizons and eng not in latest and (r.get("created_ms") or 0) <= now_ms:
                latest[eng] = r
                if len(latest) == len(horizons):
                    break
        for h in horizons:
            r = latest.get(h)
            if r is None or now_ms - (r.get("created_ms") or 0) > max_age or r.get("predicted_direction") != against:
                return False
        return True

    def _ctx_stub(self, u: str) -> MarketContext:
        return MarketContext(u, self.now_ms, None, None, [], {}, {}, self.universe, self.session_date)  # type: ignore[arg-type]

    def _precheck(self, u: str):
        ok, why = self.risk.precheck(u, self.now_ms)
        if not ok:
            return ok, why
        return self.state.new_entries_allowed(u)

    def _liquidity_state(self, u: str, expiries: list[str], fs) -> str:
        """SDD guess: deep = spread <= 0.5% and depth >= 5 lots; adequate = within
        the contract filters (<= 1.0%, >= 3 lots); thin = otherwise."""
        spot = fs.ctx.get("close")
        if not expiries or spot is None:
            return "UNKNOWN"
        ctx = MarketContext(u, self.now_ms, None, fs, [], {e: self.cvmd.chains[(u, e)] for e in expiries
                                                             if (u, e) in self.cvmd.chains},
                            self.cvmd.latest, self.universe, self.session_date)  # type: ignore[arg-type]
        step = self.strategy._strike_step(ctx, expiries[0])
        q = self.strategy.quote(ctx, expiries[0], round(spot / step) * step, "CE")
        if q is None or q.spread_pct is None:
            return "UNKNOWN"
        depth = min(q.bid_qty or 0, q.ask_qty or 0) / q.lot_size
        if q.spread_pct <= 0.5 and depth >= 5:
            return "DEEP"
        if q.spread_pct <= self.cfg.contract["max_spread_pct"] and depth >= self.cfg.contract["min_depth_multiple"]:
            return "ADEQUATE"
        return "THIN"

    def _decision(self, rec: dict, corr: str) -> None:
        rec["correlation_id"] = corr
        rec["config_hash"] = self.cfg.hash
        self.decisions.append(rec)
        self.journal.record(corr, "decision", rec)
        self._emit("decision", rec)

    def _emit(self, kind: str, rec: dict) -> None:
        """Hand a selection or decision record to the host (Trading › Entry & Exit Decisions keeps them on disk).
        A copy is passed, with the selected candidate's strategy, direction and score for a selection; the hook
        never changes a decision and an error in it never stops the feed."""
        if self.on_event is None:
            return
        try:
            out = dict(rec)
            if kind == "selection" and out.get("best") and not out.get("strategy_id"):
                c = next((x for x in self.latest_candidates.get(out.get("underlying"), []) if x.get("candidate_id") == out["best"]), None)
                if c:
                    out.update(strategy_id=c.get("strategy_id"), strategy_name=c.get("strategy_name"),
                               direction=c.get("direction"), score=c.get("score"))
            self.on_event(kind, out)
        except Exception:  # noqa: BLE001  saving must never stop the feed
            pass

    # ---- Stage 15: paper execution -----------------------------------------------
    def _place_entry(self, c, rsk: dict, auth: dict, corr: str) -> None:
        trade_id = self.new_id(self.now_ms)
        qty = rsk["quantity"]
        limit = c.design.get("entry_price_limit")
        legs = []
        for l in c.legs:
            lim = (limit if len(c.legs) == 1 else None)
            legs.append(OrderLeg(l.instrument_id, l.side, qty, lim, lot_size=l.lot_size))
        order = PaperOrder(self.new_id(self.now_ms), trade_id, "ENTRY", legs, self.now_ms,
                           self.now_ms + self.cfg.execution["latency_ms"],
                           fill_model_version=self.fills.version)
        t = Trade(trade_id, c, rsk, auth, order)
        t.record = {"trade_id": trade_id, "correlation_id": corr, "candidate_id": c.candidate_id,
                    "strategy_id": c.strategy_id, "engine_id": c.engine_id, "underlying": c.underlying,
                    "direction": c.direction, "regime_code": c.regime_code, "status": "ORDERED",
                    "snapshot_refs": {"regime_ts": c.regime_eval_ts, "forecasts": c.forecast_ids},
                    "entry_trigger": "5M_SIGNAL"}
        self.trades[trade_id] = t
        try:   # trade journal (8 Dec 2026): what the engine knew at entry, for attribution; never affects a decision
            from .journal_book.snapshot import entry_snapshot
            t.snapshot = entry_snapshot(self, c, self.journal_iv_rank)
        except Exception as e:  # noqa: BLE001
            t.snapshot = {"error": f"{type(e).__name__}: {e}"}
        self.publish("order", order.to_dict(), "P09", c.legs[0].instrument_id, corr)

    def _work_orders(self) -> None:
        for t in self.trades.values():
            for order in (t.entry_order, t.exit_order):
                if order is None or order.closed:
                    continue
                fast = self.fast_market[t.candidate.underlying]
                new = self.fills.try_fill(order, self.cvmd.latest, self.now_ms, fast)
                corr = t.record["correlation_id"]
                for f in new:
                    self.publish("fill", f, "P09", f["instrument_id"], corr)
                if order is t.entry_order and order.closed:
                    self._on_entry_done(t)
                if order is t.exit_order and new:
                    self._maybe_close(t)

    def _on_entry_done(self, t: Trade) -> None:
        c = t.candidate
        filled = {l.instrument_id: l for l in t.entry_order.legs}
        if not any(l.filled for l in t.entry_order.legs):
            t.status = "UNFILLED"
            t.record.update(status="UNFILLED", reason=t.entry_order.reason)
            self.publish("position", {"trade_id": t.trade_id, "status": "UNFILLED"}, "P09", None,
                         t.record["correlation_id"])
            if self.on_event is not None:      # Orders & Fills keeps unfilled orders too (9 Dec 2026, display only)
                from .journal_book.rows import order_dict
                self._emit("order", {**order_dict(t.entry_order), "correlation_id": t.record["correlation_id"],
                                     "underlying": c.underlying, "strategy_id": c.strategy_id,
                                     "strategy_name": getattr(c, "strategy_name", None), "ts_ms": self.now_ms})
            return
        qty = min(l.filled for l in t.entry_order.legs)
        entry_value = 0.0
        for l in t.entry_order.legs:
            avg = sum(f["price"] * f["qty"] for f in l.fills) / l.filled
            entry_value += avg if l.side == "BUY" else -avg
        eco = c.economics
        stop = eco.get("initial_stop_premium")
        target = eco.get("target_premium")
        if stop is None or stop >= entry_value:
            stop = entry_value - (eco.get("max_loss_per_lot") or entry_value * c.legs[0].lot_size * 0.3) / c.legs[0].lot_size
        if target is None or target <= entry_value:
            target = entry_value + 1.5 * (entry_value - stop)
        rt = sum(round_trip(self.cfg, l.ref_ask, l.ref_bid, qty).total for l in c.legs) / max(qty, 1)
        pos = Position(self.new_id(self.now_ms), t.trade_id, c.candidate_id, c.strategy_id, c.engine_id,
                       c.underlying, c.direction,
                       [{"instrument_id": l.instrument_id, "side": l.side, "qty": filled[l.instrument_id].filled,
                         "lot_size": l.lot_size} for l in c.legs],
                       self.now_ms, entry_value=round(entry_value, 2), initial_stop=round(max(stop, 0.0), 2),
                       target=round(target, 2), R=round(entry_value - max(stop, 0.0), 2),
                       stop=round(max(stop, 0.0), 2), peak_value=entry_value,
                       invalidation_level=eco.get("invalidation_level"),
                       max_hold_min=c.design.get("time_stop_min", 30), round_trip_cost_per_unit=rt,
                       regime_code_at_entry=c.regime_code)
        t.position, t.status = pos, "OPEN"
        t.record.update(status="OPEN", position_id=pos.position_id, entry_value=pos.entry_value,
                        quantity=qty, entry_status=t.entry_order.status)
        self.risk.on_open(t.trade_id, c, t.risk["risk_rupees"], t.risk["premium_at_risk"])
        self._journal_update(t, force=True)
        self.publish("position", pos.to_dict(), "P09", c.legs[0].instrument_id, t.record["correlation_id"])

    # ---- Stage 16: position management ---------------------------------------------
    def _manage_positions(self) -> None:
        stale_with_open = False
        for t in self.trades.values():
            pos = t.position
            if pos is None or t.status != "OPEN":
                continue
            regime_dir = None
            r = self.regime.current.get(pos.underlying)
            if r is not None and r.as_of_ms == self.now_ms:
                regime_dir = r.direction if r.status != "TRANSITIONAL" else None
            u1 = self.closed_1m.get(pos.underlying)
            reason, events = self.exits.evaluate(pos, self.cvmd.latest, self.now_ms, self.state.state.value,
                                                 u1, regime_dir, bar_closed=u1 is not None)
            for e in events:
                if e["type"] == "RATCHET":
                    self.publish("ratchet", e, "P09", None, t.record["correlation_id"])
                else:
                    self.alert(e.get("alert", "P2"), e["type"], {"position_id": e["position_id"]})
                    stale_with_open = stale_with_open or e["type"] == "VALUATION_UNKNOWN"
            if reason:
                self._exit(t, reason)
            self._journal_update(t, force=bool(reason) or any(e["type"] == "RATCHET" for e in events))
        if stale_with_open and self.state.state == OperatingState.NORMAL:
            self.state.set(OperatingState.PROTECT_ONLY, "HELD_CONTRACT_FEED_STALE")
        elif not stale_with_open and self.state.state == OperatingState.PROTECT_ONLY:
            self.state.set(OperatingState.NORMAL, "FEED_RECOVERED")

    def _journal_update(self, t: Trade, force: bool = False) -> None:
        """Save an open trade to the journal file on entry, on each ratchet step / exit order, and otherwise at
        most every 30 s of market time and 2 s of wall time, so a restart never loses it. Never stops the feed."""
        if self.on_trade_update is None:
            return
        import time as _t
        last = self._jsaved.get(t.trade_id)
        now_w = _t.monotonic()
        if not force and last and (self.now_ms - last[0] < 30_000 or now_w - last[1] < 2.0):
            return
        self._jsaved[t.trade_id] = (self.now_ms, now_w)
        self._save_trade(self.on_trade_update, t)

    def _save_trade(self, hook, t: Trade) -> None:
        """Save through the host hook. A failure never stops the feed: it raises one alert and the trade is retried
        every 10 s and at the end of the session until it is on disk."""
        try:
            hook(t)
        except Exception as e:  # noqa: BLE001
            if t.trade_id not in self.journal_unsaved:
                self.alert("HIGH", "JOURNAL_SAVE_FAILED", {"trade_id": t.trade_id, "error": f"{type(e).__name__}: {e}"})
            self.journal_unsaved[t.trade_id] = f"{type(e).__name__}: {e}"
            return
        if self.journal_unsaved.pop(t.trade_id, None) is not None:
            self.alert("INFO", "JOURNAL_SAVE_RECOVERED", {"trade_id": t.trade_id})

    def _retry_saves(self) -> None:
        for tid in list(self.journal_unsaved):
            t = self.trades[tid]
            hook = self.on_trade_closed if t.status == "CLOSED" else self.on_trade_update
            if hook is not None:
                self._save_trade(hook, t)
        if self.on_journal_retry is not None:
            try:
                self.on_journal_retry()
            except Exception:  # noqa: BLE001  the store keeps the reason and tries again
                pass

    def manual_exit(self, trade_id: str) -> str | None:
        """Close an open paper position now, at the executable bid, as requested from the screen (Manoj, 8 Dec
        2026). Returns None when the exit order was placed, else why not. Paper only: no live order exists."""
        t = self.trades.get(trade_id)
        if t is None or t.position is None:
            return "no such trade"
        if t.status != "OPEN":
            return f"the trade is {t.status.lower()}, not open"
        self._exit(t, "EXIT_MANUAL")
        return None

    def _exit(self, t: Trade, reason: str) -> None:
        pos = t.position
        pos.status, pos.exit_reason = "EXITING", reason
        t.status = "EXITING"
        open_q = self.ledger.open_qty(t.trade_id)
        legs = [OrderLeg(l["instrument_id"], "SELL" if l["side"] == "BUY" else "BUY",
                         open_q.get(l["instrument_id"], 0), None, lot_size=l["lot_size"]) for l in pos.legs]
        t.exit_order = PaperOrder(self.new_id(self.now_ms), t.trade_id, "EXIT", legs, self.now_ms,
                                  self.now_ms + self.cfg.execution["latency_ms"],
                                  fill_model_version=self.fills.version)
        exit_evt = {"trade_id": t.trade_id, "position_id": pos.position_id, "reason": reason,
                    "reference_value": pos.last_value, "stop": pos.stop, "ratchet": pos.ratchet,
                    "label": pos.exit_label, "ts_ms": self.now_ms}
        self.publish("exit", exit_evt, "P09", None, t.record["correlation_id"])
        if pos.exit_label == "ESTIMATED_EXIT":
            # Outage close at the last valid bid; excluded from verified learning.
            for leg in legs:
                px = pos.last_valid_bids.get(leg.instrument_id)
                if px is None or leg.qty <= 0:
                    continue
                f = {"fill_id": self.new_id(self.now_ms), "order_id": t.exit_order.order_id, "trade_id": t.trade_id,
                     "purpose": "EXIT", "instrument_id": leg.instrument_id, "side": leg.side, "qty": leg.qty,
                     "price": px, "fill_ms": self.now_ms, "label": "ESTIMATED_EXIT",
                     "fill_model_version": self.fills.version}
                leg.filled = leg.qty
                self.ledger.add(f)
            t.exit_order.status, t.exit_order.closed = "FILLED", True
            self._maybe_close(t)
        else:
            self._work_orders()

    def _maybe_close(self, t: Trade) -> None:
        rec = reconcile(self.cfg, t.trade_id, self.ledger, t.position.legs)
        if rec["status"] != "CLOSED":
            t.record.update(reconciliation=rec)
            return
        pos = t.position
        pos.status, pos.ratchet = "CLOSED", "R7_CLOSED"
        t.status = "CLOSED"
        provs = {f["quote"]["provenance"] for f in self.ledger.for_trade(t.trade_id) if "quote" in f}
        prov = "REAL" if provs == {"REAL"} else ",".join(sorted(provs)) or "ESTIMATED"
        t.record.update(status="CLOSED", gross_pnl=rec["gross_pnl"], net_pnl=rec["net_pnl"], costs=rec["costs"],
                        exit_reason=pos.exit_reason, exit_label=pos.exit_label, ratchet_final=pos.ratchet,
                        mfe=round(pos.mfe, 2), mae=round(pos.mae, 2), closed_ms=self.now_ms,
                        held_min=round((self.now_ms - pos.opened_ms) / 60000, 1), provenance=prov,
                        reconciliation=rec)
        t.record["learning"] = learning_eligibility(t.record)
        self.risk.on_close(t.trade_id, rec["net_pnl"], self.now_ms)
        self.publish("reconciled", t.record, "P10", None, t.record["correlation_id"])
        if self.on_trade_closed is not None:     # saved trade journal (set by the app; never stops the feed)
            self._save_trade(self.on_trade_closed, t)

    # ---- end of session -----------------------------------------------------------
    def _ofv_call(self, fn, *a) -> None:
        """ORACLE validation is display only: an error there is recorded and never stops the feed."""
        try:
            fn(*a)
        except Exception as e:  # noqa: BLE001
            self.ofv_errors = getattr(self, "ofv_errors", [])[-9:] + [f"{type(e).__name__}: {e}"]

    def _regime_code(self, u: str) -> int | None:
        return (self.latest_regime.get(u) or {}).get("regime_code")

    def end_of_session(self) -> None:
        for u in self.underlyings:
            try:
                self.ofv.finish(u)
            except Exception:  # noqa: BLE001  validation must never break the session close
                pass
        if self.study is not None:
            self.study.finish()
        for t in self.trades.values():
            if t.status == "OPEN":
                t.position.exit_label = t.position.exit_label or None
                self._exit(t, "EXIT_SESSION_END")
            if t.status in ("ORDERED",) and not t.entry_order.closed:
                t.entry_order.closed, t.entry_order.status = True, "UNFILLED"
                self._on_entry_done(t)
        # Any exit still unfilled after the feed ends is closed at the last valid
        # bid and labelled ESTIMATED_EXIT (spec 6.5 outage policy).
        for t in self.trades.values():
            if t.status == "EXITING" and t.exit_order and not t.exit_order.closed:
                t.position.exit_label = "ESTIMATED_EXIT"
                t.exit_order.closed = True
                self._exit(t, t.position.exit_reason or "EXIT_SESSION_END")
        self._retry_saves()

    # ---- read models for the API ---------------------------------------------------
    def trade_records(self) -> list[dict]:
        return [t.record for t in self.trades.values()]

    def positions(self) -> list[dict]:
        out = []
        for t in self.trades.values():
            if t.position is not None:
                d = t.position.to_dict()
                d["open_qty"] = self.ledger.open_qty(t.trade_id)
                c = t.candidate
                d["payoff"] = _scale_payoff(getattr(c, "payoff", None), t.position.legs[0]["qty"] if t.position.legs else 0)
                d["leg_detail"] = [l.__dict__ for l in getattr(c, "legs", [])]
                spot = self.cvmd.latest.get(f"NSE_IDX_{t.position.underlying}")
                d["spot"] = spot.ltp if spot else None
                d["net_pnl"] = t.record.get("net_pnl")
                d["entry_trigger"] = t.record.get("entry_trigger")
                out.append(d)
        return out

    def realtime_check(self) -> dict:
        """Evidence that paper trades run on real-time data: quote age at every fill and valuation."""
        prof = self.cfg.cvmd["profiles"]
        fills = self.ledger.fills
        ages = sorted(f["quote_age_ms"] for f in fills if f.get("quote_age_ms") is not None)
        worst = ages[-1] if ages else None
        pos = []
        for t in self.trades.values():
            ps = t.position
            if ps is None or t.status not in ("OPEN", "EXITING"):
                continue
            pos.append({"trade_id": t.trade_id, "underlying": ps.underlying, "valuation_state": ps.valuation_state,
                        "valued_ms": ps.last_value_ms,
                        "valuation_age_ms": (self.now_ms - ps.last_value_ms) if ps.last_value_ms else None})
        lim = 10_000
        ok = (worst is None or worst <= lim) and all((x["valuation_age_ms"] or 0) <= lim for x in pos)
        return {"limit_ms": lim, "ok": ok, "now_ms": self.now_ms,
                "rules": {"entry_quote_max_age_ms": prof["DQ-07"]["max_age_ms"], "exit_quote_max_age_ms": prof["DQ-09"]["max_age_ms"],
                          "exit_check_every_ms": 1000, "mark_every_ms": MARK_MS, "entry_signal": "closed 5-minute bar",
                          "entry_recheck_ms": RECHECK_MS if self.entry_recheck else None},
                "recheck": dict(self.recheck_stats),
                "fills": {"n": len(ages), "median_quote_age_ms": ages[len(ages) // 2] if ages else None, "max_quote_age_ms": worst},
                "positions": pos}

    def analytics(self) -> dict:
        return analytics(self.trade_records(), self.no_trades)

    def status(self) -> dict:
        return {"operating_mode": "PAPER", **self.lock.to_dict(), "platform": self.state.to_dict(),
                "now_ms": self.now_ms, "now_ist": ms_to_ist(self.now_ms).isoformat() if self.now_ms else None,
                "data_health": self.cvmd.health(self.now_ms) if self.now_ms else {},
                "risk": self.risk.book.to_dict(), "daily_loss_limit": self.risk.limits["daily"],
                "risk_limits": {k: round(v, 2) for k, v in self.risk.limits.items()},
                "max_positions": self.cfg.risk["max_concurrent_positions"],
                "config_version": self.cfg["config_version"], "config_hash": self.cfg.hash,
                "provenance_seen": sorted(self.provenance_seen),
                "open_positions": sum(1 for t in self.trades.values() if t.status in ("OPEN", "EXITING"))}
