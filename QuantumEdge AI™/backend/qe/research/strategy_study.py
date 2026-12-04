"""Per-strategy, per-regime study (backtesting spec Phase 2 / Manoj 4 Dec 2026: "Conduct backtesting
of each identified strategies").

The live engine only trades what passes every gate, so a strategy that is never selected is never
tested. This study asks a different question: if strategy X had been opened at a decision point, what
would it have earned, and how does that depend on the regime at entry? It answers it on the same
replayed quotes the engine sees, without placing or influencing any order.

Method (stated on every result):
- Entries at every 5-minute decision from 09:20 to 14:30 IST, one open position per strategy and
  underlying at a time (non-overlapping, so samples are not counted twice).
- Contracts: ATM CE (bullish) or ATM PE (bearish) of the engine's tradeable expiry; spreads buy ATM and
  sell the strike the engine would sell (config spread width, default 2 strikes further out).
- S03/S08 only open in a pullback, as their rules require. S14/S15 are BANK NIFTY only.
- Longs fill at the ask and exit at the bid; spreads pay ask-bid on entry and receive bid-ask on exit.
- Exit at the first decision at least hold_min after entry, or at 15:20, or at the end of the data.
  No stop or target: this measures the raw directional payoff of each structure, not the engine's
  exits.
- Net rupees per lot after round-trip costs for every leg (cost schedule is still PLACEHOLDER).
- On DhanHQ history days bid/ask are MODELLED, so every number is ESTIMATED.

Scalping setups SC01-SC10 already keep shadow outcomes (stop -1R, target +2R, else 15:20) on index
points; these are grouped here by the regime at the moment the setup triggered.

Display / research only: decision_use is False and nothing here changes a strategy input.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from ..common.enums import Regime
from ..p07_strategy.catalogue import CATALOGUE, StrategyDef
from dataclasses import replace as _dc_replace
from ..p07_strategy.costs import order_cost

# Research variants (Manoj, 4 Dec 2026: focus on S01, rework the 30-minute spreads). Study-only rows: they never
# change the catalogue or the engine, and stay UNVALIDATED. Width = strikes between the long and short leg.
def _var(base: str, suffix: str, name: str, hold: int | None = None) -> StrategyDef:
    b = CATALOGUE[base]
    return _dc_replace(b, sid=f"{base}-{suffix}", name=f"{b.name} · {name}", hold_min=hold or b.hold_min,
                       status="RESEARCH VARIANT")


VARIANTS: dict[str, StrategyDef] = {v.sid: v for v in [
    _var("S01", "H5", "5-min hold", 5), _var("S01", "H10", "10-min hold", 10), _var("S01", "H30", "30-min hold", 30),
    _var("S05", "H15", "15-min hold", 15), _var("S05", "W1", "1-strike width"), _var("S05", "W1H15", "1-strike, 15-min", 15),
    _var("S10", "H15", "15-min hold", 15), _var("S10", "W1", "1-strike width"), _var("S10", "W1H15", "1-strike, 15-min", 15),
    _var("S14", "H15", "15-min hold", 15), _var("S14", "W1H15", "1-strike, 15-min", 15),
    _var("S15", "H15", "15-min hold", 15), _var("S15", "W1H15", "1-strike, 15-min", 15),
]}
ALL_DEFS: dict[str, StrategyDef] = {**CATALOGUE, **VARIANTS}


def _width(sid: str) -> int | None:
    return 1 if "-W1" in sid else None


IST = timezone(timedelta(hours=5, minutes=30))
ENTRY_FROM, ENTRY_TO, FORCE_EXIT = 9 * 60 + 20, 14 * 60 + 30, 15 * 60 + 20
MIN_N, MIN_DAYS = 30, 5
PRICED = ("LONG_CE", "LONG_PE", "BULL_CALL_SPREAD", "BEAR_PUT_SPREAD")
SPREADS = ("BULL_CALL_SPREAD", "BEAR_PUT_SPREAD")


def _ist_min(ms: int) -> int:
    t = datetime.fromtimestamp(ms / 1000, IST)
    return t.hour * 60 + t.minute


def regime_name(code: int | None) -> str:
    if not code:
        return "Unclassified"
    try:
        return Regime(int(code)).label
    except ValueError:
        return f"Regime {code}"


@dataclass
class _Pos:
    sid: str
    u: str
    regime: int | None
    t0: int
    legs: list[tuple[str, str, float, int]]      # (instrument_id, BUY/SELL, entry price, lot size)
    expiry: str
    strikes: list[float]
    spot0: float
    entry_debit: float
    lot: int
    provenance: str
    exit_ms: int | None = None
    exit_value: float | None = None
    net: float | None = None
    gross: float | None = None
    costs: float | None = None
    exit_reason: str | None = None


@dataclass
class StrategyStudy:
    cfg: Any
    strategy: Any                                 # StrategyService (quote, tradeable_expiries, _strike_step)
    day: str = ""
    open: dict[tuple[str, str], _Pos] = field(default_factory=dict)
    closed: list[_Pos] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    _last_ctx: dict[str, Any] = field(default_factory=dict)

    # ---- hooks -------------------------------------------------------------------------
    def on_decision(self, ctx: Any) -> None:
        u, now = ctx.underlying, ctx.now_ms
        self._last_ctx[u] = ctx
        m = _ist_min(now)
        for key, pos in list(self.open.items()):
            if pos.u != u:
                continue
            hold = ALL_DEFS[pos.sid].hold_min
            if m >= FORCE_EXIT or now - pos.t0 >= hold * 60_000:
                self._close(key, ctx, "SQUARE_OFF_1520" if m >= FORCE_EXIT and now - pos.t0 < hold * 60_000 else "HOLD_TIME")
        if not (ENTRY_FROM <= m <= ENTRY_TO):
            return
        spot = ctx.features.ctx.get("close")
        if not spot:
            self.skipped["NO_SPOT"] += 1
            return
        st = ctx.features.ctx.get("structure")
        pull = st is not None and getattr(st, "state", None) == "pullback"
        code = ctx.regime.regime_code if ctx.regime else None
        for s in ALL_DEFS.values():
            if s.structure not in PRICED or (s.underlyings and u not in s.underlyings):
                continue
            if (s.sid, u) in self.open:
                continue
            if s.needs_pullback and not pull:
                continue
            self._enter(s, ctx, spot, code)

    def finish(self) -> None:
        for key, pos in list(self.open.items()):
            ctx = self._last_ctx.get(pos.u)
            if ctx is None or not self._close(key, ctx, "END_OF_DATA"):
                self.open.pop(key, None)
                self.skipped["NO_EXIT_QUOTE"] += 1

    # ---- pricing -------------------------------------------------------------------------
    def _enter(self, s: StrategyDef, ctx: Any, spot: float, code: int | None) -> None:
        exps = self.strategy.tradeable_expiries(ctx)
        if not exps:
            self.skipped["NO_EXPIRY"] += 1
            return
        exp = exps[0]
        step = self.strategy._strike_step(ctx, exp)
        atm = round(spot / step) * step
        kind = "CE" if s.direction > 0 else "PE"
        ql = self.strategy.quote(ctx, exp, atm, kind)
        if ql is None or not ql.ask or not ql.bid:
            self.skipped["NO_ENTRY_QUOTE"] += 1
            return
        legs = [(ql.instrument_id, "BUY", ql.ask, ql.lot_size)]
        strikes, debit, prov = [atm], ql.ask, {ql.provenance}
        if s.structure in SPREADS:
            nw = _width(s.sid) or int((self.cfg.strategy.get("spread_width_strikes") or {}).get(ctx.underlying, 2))
            k2 = atm + (nw * step if kind == "CE" else -nw * step)
            qs = self.strategy.quote(ctx, exp, k2, kind)
            if qs is None or not qs.bid or not qs.ask:
                self.skipped["NO_SHORT_LEG_QUOTE"] += 1
                return
            legs.append((qs.instrument_id, "SELL", qs.bid, qs.lot_size))
            strikes.append(k2)
            debit, prov = ql.ask - qs.bid, prov | {qs.provenance}
            if debit <= 0:
                self.skipped["NON_POSITIVE_DEBIT"] += 1
                return
        self.open[(s.sid, ctx.underlying)] = _Pos(s.sid, ctx.underlying, code, ctx.now_ms, legs, exp, strikes, spot,
                                                  round(debit, 2), ql.lot_size, "/".join(sorted(p or "?" for p in prov)))

    def _close(self, key: tuple[str, str], ctx: Any, reason: str) -> bool:
        pos = self.open[key]
        gross, costs, value = 0.0, 0.0, 0.0
        for iid, side, px0, lot in pos.legs:
            inst = ctx.universe.get(iid)
            q = self.strategy.quote(ctx, pos.expiry, float(inst.strike), inst.kind) if inst else None
            if q is None or not q.bid or not q.ask:
                if reason == "HOLD_TIME":
                    return False                  # try again at the next decision
                self.open.pop(key)
                self.skipped["NO_EXIT_QUOTE"] += 1
                return False
            if side == "BUY":
                px1 = q.bid
                gross += (px1 - px0) * lot
                costs += order_cost(self.cfg, "BUY", px0, lot).total + order_cost(self.cfg, "SELL", px1, lot).total
                value += px1
            else:
                px1 = q.ask
                gross += (px0 - px1) * lot
                costs += order_cost(self.cfg, "SELL", px0, lot).total + order_cost(self.cfg, "BUY", px1, lot).total
                value -= px1
        self.open.pop(key)
        pos.exit_ms, pos.exit_value, pos.exit_reason = ctx.now_ms, round(value, 2), reason
        pos.gross, pos.costs, pos.net = round(gross, 2), round(costs, 2), round(gross - costs, 2)
        self.closed.append(pos)
        return True

    # ---- result ----------------------------------------------------------------------------
    def result(self, scalping: Any = None, regime_history: dict | None = None) -> dict[str, Any]:
        trades = [{"day": self.day, "sid": p.sid, "u": p.u, "regime": p.regime, "t0": p.t0, "t1": p.exit_ms,
                   "strikes": p.strikes, "expiry": p.expiry, "debit": p.entry_debit, "exit_value": p.exit_value,
                   "lot": p.lot, "gross": p.gross, "costs": p.costs, "net": p.net, "exit": p.exit_reason,
                   "provenance": p.provenance} for p in self.closed]
        scalps = []
        if scalping is not None:
            for u, st in scalping.st.items():
                hist = (regime_history or {}).get(u, [])
                for sh in st.closed:
                    if sh.result_r is None:
                        continue
                    code = None
                    for h in hist:
                        if h["ts_ms"] <= sh.t0:
                            code = h["code"]
                        else:
                            break
                    scalps.append({"day": self.day, "sid": sh.sid, "u": u, "regime": code, "r": sh.result_r,
                                   "exit": sh.exit_reason})
        return {"day": self.day, "trades": trades, "scalps": scalps, "skipped": dict(self.skipped)}


# ---- aggregation across days -------------------------------------------------------------
def _stats(xs: list[float], days: set[str]) -> dict[str, Any]:
    n = len(xs)
    if not n:
        return {"n": 0, "days": 0}
    mean = sum(xs) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1)) if n > 1 else 0.0
    gain, loss = sum(x for x in xs if x > 0), -sum(x for x in xs if x < 0)
    t = mean / (sd / math.sqrt(n)) if sd > 0 else None
    if n < MIN_N or len(days) < MIN_DAYS:
        verdict = "INSUFFICIENT_SAMPLE"
    elif t is not None and t >= 2 and mean > 0:
        verdict = "POSITIVE (indicative)"
    elif t is not None and t <= -2:
        verdict = "NEGATIVE"
    else:
        verdict = "INCONCLUSIVE"
    return {"n": n, "days": len(days), "win_pct": round(100 * sum(1 for x in xs if x > 0) / n, 1),
            "mean": round(mean, 2), "median": round(sorted(xs)[n // 2], 2), "total": round(sum(xs), 2),
            "profit_factor": round(gain / loss, 2) if loss else None, "t_stat": round(t, 2) if t is not None else None,
            "verdict": verdict}


def aggregate(parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    parts = [p for p in parts if p]
    if not parts:
        return None
    trades = [t for p in parts for t in p["trades"]]
    scalps = [s for p in parts for s in p["scalps"]]
    skipped: dict[str, int] = defaultdict(int)
    for p in parts:
        for k, v in p["skipped"].items():
            skipped[k] += v

    strategies = []
    for s in ALL_DEFS.values():
        row: dict[str, Any] = {"sid": s.sid, "name": s.name, "structure": s.structure, "status": s.status,
                               "focus": s.sid.split("-")[0] == "S01", "variant": s.sid in VARIANTS,
                               "hold_min": s.hold_min, "eligible_regimes": list(s.eligible_regimes),
                               "underlyings": list(s.underlyings) if s.underlyings else None}
        if s.sid == "S00":
            row.update(testable=False, why="Baseline: no position, zero P&L. Every other row is compared with zero.")
            strategies.append(row)
            continue
        if s.structure not in PRICED:
            row.update(testable=False, why=f"{s.status}: {s.structure} is not implemented in the engine yet, "
                                           "so there are no rules to back-test.")
            strategies.append(row)
            continue
        twins = [o.sid for o in ALL_DEFS.values() if o.sid != s.sid and o.structure == s.structure
                 and o.hold_min == s.hold_min and o.needs_pullback == s.needs_pullback and _width(o.sid) == _width(s.sid)
                 and (o.underlyings or ()) == (s.underlyings or ())]
        if twins:
            row["same_trade_as"] = twins   # same contract and hold: only the eligible-regime split differs
        xs = [t for t in trades if t["sid"] == s.sid]
        by_u = defaultdict(list)
        for t in xs:
            by_u[t["u"]].append(t)
        units = []
        for u, ts in sorted(by_u.items()):
            elig = [t for t in ts if t["regime"] in s.eligible_regimes]
            other = [t for t in ts if t["regime"] not in s.eligible_regimes]
            by_reg = defaultdict(list)
            for t in ts:
                by_reg[t["regime"]].append(t)
            units.append({
                "underlying": u,
                "all": _stats([t["net"] for t in ts], {t["day"] for t in ts}),
                "eligible": _stats([t["net"] for t in elig], {t["day"] for t in elig}),
                "other": _stats([t["net"] for t in other], {t["day"] for t in other}),
                "by_regime": [{"regime": r, "name": regime_name(r), "eligible": r in s.eligible_regimes,
                               **_stats([t["net"] for t in v], {t["day"] for t in v})}
                              for r, v in sorted(by_reg.items(), key=lambda kv: kv[0] or 0)],
            })
        row.update(testable=True, units=units)
        strategies.append(row)

    from ..p07_strategy.scalping import STRATEGIES as SC
    scalp_rows = []
    for sid, name, *_ in SC:
        xs = [x for x in scalps if x["sid"] == sid]
        by_reg = defaultdict(list)
        for x in xs:
            by_reg[x["regime"]].append(x)
        by_u = defaultdict(list)
        for x in xs:
            by_u[x["u"]].append(x)
        scalp_rows.append({"sid": sid, "name": name, "focus": sid == "SC03",
                           "by_underlying": {u: _stats([x["r"] for x in v], {x["day"] for x in v}) for u, v in sorted(by_u.items())},
                           "all": _stats([x["r"] for x in xs], {x["day"] for x in xs}),
                           "by_regime": [{"regime": r, "name": regime_name(r),
                                          **_stats([x["r"] for x in v], {x["day"] for x in v})}
                                         for r, v in sorted(by_reg.items(), key=lambda kv: kv[0] or 0)]})
    provs = sorted({t["provenance"] for t in trades})
    return {
        "days": sorted({p["day"] for p in parts}), "strategies": strategies, "scalping": scalp_rows,
        "skipped": dict(skipped), "provenance": provs,
        "label": "ESTIMATED" if any("ESTIMATED" in p or "MODELLED" in p for p in provs) else
                 "SYNTHETIC" if any("SYNTHETIC" in p for p in provs) else "RECORDED",
        "units": {"strategies": "net rupees per lot after costs", "scalping": "R multiples on index points, before costs"},
        "method": ("Every 5-minute decision 09:20-14:30 IST opens each priced strategy (one at a time per strategy "
                   "and underlying, whatever the gates say): ATM CE/PE at the ask, spreads buy ATM and sell the "
                   "configured width further out. Exit at the bid after the strategy's hold time, or 15:20, or end "
                   "of data. No stop or target. Grouped by the regime at entry. Costs use the PLACEHOLDER schedule."),
        "verdict_rule": (f"POSITIVE (indicative) needs n >= {MIN_N}, >= {MIN_DAYS} days and t >= 2; NEGATIVE needs "
                         "t <= -2; otherwise INCONCLUSIVE. Overlapping strategies share entries, so rows are not independent. "
                         "On history days bid/ask are modelled, so a POSITIVE row still needs recorded-quote confirmation."),
        "scalping_method": ("Shadow outcomes of each triggered setup (stop -1R, target +2R, else marked at 15:20), grouped by "
                            "the regime in force when it triggered. Index points, before option spreads and costs."),
        "decision_use": False,
    }
