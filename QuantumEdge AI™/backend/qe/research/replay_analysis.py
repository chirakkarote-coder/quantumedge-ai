"""Complete trade analysis of a replayed day (Manoj, 6 Dec 2026: "the replay should do complete analysis of
any possible trades based on the replay data").

Three layers, all from the same replayed quotes, none of which places or changes an order:
  1. ENGINE: what the platform actually did (5-minute decisions, paper trades with entry, exit and net P&L,
     and every reason a decision ended in NO TRADE).
  2. POSSIBLE TRADES: every priced strategy (long CE/PE and debit spreads, catalogue + research variants)
     opened at every 5-minute decision from 09:20 to 14:30, one at a time per strategy and index, exited at
     its hold time or 15:20 (the StrategyStudy method). Each one carries the engine's verdict on that
     strategy at that decision: PASSED (and whether the engine traded it) or the gate codes that blocked it.
  3. SCALPING SETUPS: SC01-SC10 shadow outcomes in R (stop -1R, target +2R, else 15:20), index points.

Everything is UNVALIDATED research. On HISTORICAL-RECONSTRUCTED days option bid/ask is MODELLED, so every
rupee figure is ESTIMATED. Costs use the app's cost schedule.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .strategy_study import ALL_DEFS, IST, StrategyStudy, regime_name

METHOD = [
    "Possible trades: every priced strategy is opened at each 5-minute decision from 09:20 to 14:30 IST, one open "
    "position per strategy and index at a time, and closed at its hold time or 15:20. No stop or target: this is "
    "the raw payoff of each structure.",
    "Contracts: ATM CE (bullish) or ATM PE (bearish) of the engine's tradeable expiry; spreads buy ATM and sell "
    "the strike the engine would sell. Longs buy at the ask and sell at the bid. Net is per lot after costs.",
    "Engine verdict: the engine's own evaluation of the same strategy at the same decision (passed, or the gate "
    "codes that blocked it).",
    "Scalping setups: SC01-SC10 shadow outcomes in R on index points before costs (stop -1R, target +2R, else 15:20).",
    "UNVALIDATED research. On HISTORICAL-RECONSTRUCTED days option bid/ask is MODELLED, so rupee figures are ESTIMATED.",
]


def _hm(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%H:%M") if ms else None


def _base(sid: str) -> str:
    return sid.split("-", 1)[0]


@dataclass
class ReplayAnalysis(StrategyStudy):
    """StrategyStudy that also remembers the engine's verdict on every candidate at every decision."""
    verdicts: dict[tuple[str, int], dict[str, dict[str, Any]]] = field(default_factory=dict)
    decisions: list[dict[str, Any]] = field(default_factory=list)

    def on_candidates(self, u: str, now: int, cands: list[Any], sel: dict[str, Any]) -> None:
        v: dict[str, dict[str, Any]] = {}
        for c in cands:
            v[c.strategy_id] = {"passed": bool(c.passed), "state": getattr(c, "state", None),
                                "score": None if c.score is None else round(float(c.score), 1),
                                "reasons": list(dict.fromkeys(c.reasons))}
        self.verdicts[(u, now)] = v
        self.decisions.append({"u": u, "t": now, "decision": sel.get("decision"), "regime": sel.get("regime_name"),
                               "n_candidates": sel.get("n_candidates"), "n_passing": sel.get("n_passing"),
                               "reasons": list(sel.get("no_trade_reasons") or [])})


def _verdict(a: ReplayAnalysis, u: str, t0: int, sid: str, engine: list[dict]) -> dict[str, Any]:
    base = _base(sid)
    took = next((e for e in engine if e["u"] == u and e["sid"] == base and e["t0"] is not None
                 and abs(e["t0"] - t0) <= 5 * 60_000), None)
    if took is not None:
        return {"verdict": "ENGINE TRADED", "reasons": [], "score": None}
    v = a.verdicts.get((u, t0), {})
    c = v.get(base)
    if c is None:
        return {"verdict": "NOT A CANDIDATE", "reasons": ["Not offered in this regime"] if v else ["No engine decision at this time"],
                "score": None}
    if c["passed"]:
        state = c.get("state") or "PASSED"
        return {"verdict": "PASSED" if state in ("SELECTED", "RANKED") else state.replace("_", " "),
                "reasons": c["reasons"], "score": c["score"]}
    return {"verdict": "BLOCKED", "reasons": c["reasons"], "score": c["score"]}


def _engine_trades(p: Any) -> list[dict[str, Any]]:
    out = []
    for t in p.trades.values():
        r = t.record or {}
        pos = t.position
        out.append({"u": r.get("underlying"), "sid": r.get("strategy_id"), "t0": pos.opened_ms if pos else None,
                    "t1": r.get("closed_ms"), "entry": _hm(pos.opened_ms) if pos else None, "exit": _hm(r.get("closed_ms")),
                    "status": r.get("status") or t.status, "trigger": r.get("entry_trigger"),
                    "entry_value": pos.entry_value if pos else None, "last_value": pos.last_value if pos else None,
                    "net": r.get("net_pnl"), "gross": r.get("gross_pnl"), "costs": r.get("costs"),
                    "exit_reason": r.get("exit_reason"), "regime": regime_name(r.get("regime_code")),
                    "provenance": r.get("provenance")})
    return sorted(out, key=lambda x: x["t0"] or 0)


def _agg(rows: list[dict[str, Any]], key: str = "net") -> dict[str, Any]:
    xs = [r[key] for r in rows if r.get(key) is not None]
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "wins": sum(1 for x in xs if x > 0), "win_pct": round(100 * sum(1 for x in xs if x > 0) / len(xs), 1),
            "total": round(sum(xs), 2), "avg": round(sum(xs) / len(xs), 2), "best": round(max(xs), 2), "worst": round(min(xs), 2)}


def analyse(p: Any, day: str, fidelity: str | None) -> dict[str, Any]:
    a: ReplayAnalysis | None = p.study if isinstance(p.study, ReplayAnalysis) else None
    engine = _engine_trades(p)
    possible: list[dict[str, Any]] = []
    if a is not None:
        for pos in a.closed + list(a.open.values()):
            s = ALL_DEFS.get(pos.sid)
            v = _verdict(a, pos.u, pos.t0, pos.sid, engine)
            possible.append({"sid": pos.sid, "name": s.name if s else pos.sid, "u": pos.u,
                             "variant": bool(s and s.status == "RESEARCH VARIANT"),
                             "entry": _hm(pos.t0), "exit": _hm(pos.exit_ms), "t0": pos.t0, "t1": pos.exit_ms,
                             "regime": regime_name(pos.regime), "spot": round(pos.spot0, 2),
                             "strikes": pos.strikes, "expiry": pos.expiry, "debit": pos.entry_debit,
                             "exit_value": pos.exit_value, "lot": pos.lot, "gross": pos.gross, "costs": pos.costs,
                             "net": pos.net, "exit_reason": pos.exit_reason or "OPEN", "provenance": pos.provenance, **v})
    possible.sort(key=lambda r: (r["t0"], r["u"], r["sid"]))
    scalps: list[dict[str, Any]] = []
    for u, st in (getattr(p.scalping, "st", None) or {}).items():
        for sh in list(st.closed) + list(st.shadows):
            scalps.append({"sid": sh.sid, "u": u, "direction": "LONG" if sh.direction > 0 else "SHORT",
                           "entry": _hm(sh.t0), "exit": _hm(sh.t1), "t0": sh.t0, "entry_px": sh.entry, "stop": sh.stop,
                           "target": round(sh.target, 2), "r": sh.result_r, "exit_reason": sh.exit_reason or "OPEN",
                           "mae_r": round(sh.mae, 2), "mfe_r": round(sh.mfe, 2)})
    scalps.sort(key=lambda r: r["t0"])

    by_strategy: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in possible:
        by_strategy[(r["sid"], r["u"])].append(r)
    strat_rows = []
    for (sid, u), rows in by_strategy.items():
        g = _agg(rows)
        g.update(sid=sid, u=u, name=rows[0]["name"], variant=rows[0]["variant"],
                 passed=sum(1 for r in rows if r["verdict"] in ("PASSED", "ENGINE TRADED")),
                 blocked=sum(1 for r in rows if r["verdict"] == "BLOCKED"))
        strat_rows.append(g)
    strat_rows.sort(key=lambda r: -(r.get("total") or 0))

    decisions = a.decisions if a is not None else [
        {"u": s.get("underlying"), "t": s.get("ts_ms"), "decision": s.get("decision"), "regime": s.get("regime_name"),
         "reasons": list(s.get("no_trade_reasons") or [])} for s in p.selections]
    dec_count = Counter(d["decision"] for d in decisions)
    blocks = Counter(c for d in p.no_trades for c in (d.get("no_trade_reasons") or []))
    gate_blocks = Counter(c for r in possible if r["verdict"] == "BLOCKED" for c in r["reasons"])
    closed = [r for r in possible if r["net"] is not None]
    best = max(closed, key=lambda r: r["net"], default=None)
    worst = min(closed, key=lambda r: r["net"], default=None)
    sc = [r["r"] for r in scalps if r["r"] is not None]
    passed_rows = [r for r in closed if r["verdict"] in ("PASSED", "ENGINE TRADED")]
    blocked_rows = [r for r in closed if r["verdict"] == "BLOCKED"]
    summary = {
        "decisions": len(decisions), "decision_counts": dict(dec_count),
        "engine": {**_agg([e for e in engine if e["net"] is not None]), "placed": len(engine)},
        "possible": {**_agg(closed), "open": len(possible) - len(closed), "strategies": len({r["sid"] for r in possible})},
        "possible_passed": _agg(passed_rows), "possible_blocked": _agg(blocked_rows),
        "scalps": {"n": len(scalps), "closed": len(sc), "wins": sum(1 for x in sc if x > 0),
                   "total_r": round(sum(sc), 2) if sc else None, "avg_r": round(sum(sc) / len(sc), 2) if sc else None},
        "best": best and {k: best[k] for k in ("sid", "name", "u", "entry", "exit", "net")},
        "worst": worst and {k: worst[k] for k in ("sid", "name", "u", "entry", "exit", "net")},
    }
    return {"day": day, "fidelity": fidelity, "clock_ms": p.now_ms, "status": "UNVALIDATED",
            "money": "ESTIMATED (modelled bid/ask)" if fidelity != "RECORDED" else "Recorded bid/ask",
            "available": a is not None, "summary": summary, "engine_trades": engine, "possible_trades": possible,
            "by_strategy": strat_rows, "scalps": scalps,
            "no_trade_reasons": [{"code": c, "n": n} for c, n in blocks.most_common()],
            "gate_blocks": [{"code": c, "n": n} for c, n in gate_blocks.most_common()],
            "decisions": decisions[-400:], "skipped": dict(a.skipped) if a is not None else {}, "method": METHOD}


COLS = {
    "possible_trades": ["u", "sid", "name", "entry", "exit", "regime", "spot", "strikes", "expiry", "debit", "exit_value",
                        "lot", "gross", "costs", "net", "exit_reason", "verdict", "reasons", "score", "provenance"],
    "engine_trades": ["u", "sid", "entry", "exit", "status", "trigger", "entry_value", "last_value", "gross", "costs", "net",
                      "exit_reason", "regime", "provenance"],
    "scalps": ["u", "sid", "direction", "entry", "exit", "entry_px", "stop", "target", "r", "exit_reason", "mae_r", "mfe_r"],
    "by_strategy": ["u", "sid", "name", "n", "wins", "win_pct", "total", "avg", "best", "worst", "passed", "blocked"],
}


def export_csv(res: dict[str, Any], folder: Path) -> dict[str, int]:
    """Write the analysis as CSV files (data/csv/replay/<day>/), one per table, plus the method notes."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, cols in COLS.items():
        rows = res.get(name) or []
        with open(folder / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for r in rows:
                w.writerow([";".join(map(str, r.get(c))) if isinstance(r.get(c), list) else r.get(c) for c in cols])
        out[f"{name}.csv"] = len(rows)
    (folder / "README.txt").write_text(
        f"Replay trade analysis for {res['day']} ({res.get('fidelity')}). Status {res['status']}; money {res['money']}.\n\n"
        + "\n".join(f"- {m}" for m in res["method"]) + "\n", encoding="utf-8")
    return out
