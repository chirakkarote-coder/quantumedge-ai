"""P10 — reconciliation and performance analytics (spec Sections 7.1, 7.3).

P10 recomputes every figure from the fill ledger; it never copies an engine's
own numbers. A trade cannot be CLOSED while any leg has open quantity.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from typing import Any

from ..config import Config
from ..p07_strategy.costs import CostBreakdown, order_cost
from ..p09_execution.paper import FillLedger


def reconcile(cfg: Config, trade_id: str, ledger: FillLedger, legs: list[dict[str, Any]]) -> dict[str, Any]:
    fills = ledger.for_trade(trade_id)
    open_q = ledger.open_qty(trade_id)
    gross = 0.0
    costs = CostBreakdown(version=cfg.costs["version"])
    per_leg = []
    entry_qty_total = 0
    for leg in legs:
        iid = leg["instrument_id"]
        lf = [f for f in fills if f["instrument_id"] == iid]
        ent = [f for f in lf if f["purpose"] == "ENTRY"]
        ext = [f for f in lf if f["purpose"] == "EXIT"]
        eq, xq = sum(f["qty"] for f in ent), sum(f["qty"] for f in ext)
        entry_qty_total += eq
        avg_in = sum(f["price"] * f["qty"] for f in ent) / eq if eq else None
        avg_out = sum(f["price"] * f["qty"] for f in ext) / xq if xq else None
        sign = 1 if leg["side"] == "BUY" else -1
        realised_q = min(eq, xq)
        leg_gross = sign * ((avg_out or 0) - (avg_in or 0)) * realised_q if realised_q else 0.0
        gross += leg_gross
        # Brokerage is per order: an order filled in several slices pays it once (22 Dec 2026).
        by_order: dict[Any, list[dict[str, Any]]] = {}
        for i, f in enumerate(lf):
            by_order.setdefault((f.get("order_id") or i, f["side"]), []).append(f)
        for (_, side), fs in by_order.items():
            q = sum(f["qty"] for f in fs)
            costs = costs + order_cost(cfg, side, sum(f["price"] * f["qty"] for f in fs) / q if q else 0.0, q)
        per_leg.append({"instrument_id": iid, "side": leg["side"], "entry_qty": eq, "exit_qty": xq,
                        "open_qty": open_q.get(iid, 0), "avg_entry": avg_in, "avg_exit": avg_out,
                        "gross_pnl": round(leg_gross, 2)})
    any_open = any(v != 0 for v in open_q.values())
    if entry_qty_total == 0:
        status = "UNRECONCILED"
    elif any_open:
        status = "PARTIALLY_RECONCILED"
    else:
        status = "CLOSED"
    return {"trade_id": trade_id, "status": status, "legs": per_leg, "gross_pnl": round(gross, 2),
            "costs": {**costs.to_dict(), "brokerage_basis": "ORDER"}, "net_pnl": round(gross - costs.total, 2) if not any_open else None,
            "invariant_ok": all(l["entry_qty"] - l["exit_qty"] == l["open_qty"] for l in per_leg),
            "n_fills": len(fills)}


def bootstrap_ci(xs: list[float], n: int = 1000, seed: int = 1) -> tuple[float, float] | None:
    if len(xs) < 2:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(xs) for _ in xs) / len(xs) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def analytics(trades: list[dict[str, Any]], no_trades: list[dict[str, Any]],
              min_sample: int = 30) -> dict[str, Any]:
    closed = [t for t in trades if t.get("status") == "CLOSED" and t.get("net_pnl") is not None]

    def stats(ts: list[dict[str, Any]]) -> dict[str, Any]:
        pnl = [t["net_pnl"] for t in ts]
        wins = [p for p in pnl if p > 0]
        losses = [p for p in pnl if p <= 0]
        eq, peak, dd = 0.0, 0.0, 0.0
        for p in pnl:
            eq += p
            peak = max(peak, eq)
            dd = min(dd, eq - peak)
        gross_win, gross_loss = sum(wins), -sum(losses)
        ci = bootstrap_ci(pnl)
        return {"closed_trades": len(pnl), "net_pnl": round(sum(pnl), 2),
                "win_rate": round(len(wins) / len(pnl), 3) if pnl else None,
                "avg_winner": round(sum(wins) / len(wins), 2) if wins else None,
                "avg_loser": round(sum(losses) / len(losses), 2) if losses else None,
                "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
                "expectancy": round(sum(pnl) / len(pnl), 2) if pnl else None,
                "expectancy_ci95": [round(ci[0], 2), round(ci[1], 2)] if ci else None,
                "max_drawdown": round(dd, 2),
                "sample": "OK" if len(pnl) >= min_sample else "INSUFFICIENT_SAMPLE"}

    by_strategy: dict[str, list] = defaultdict(list)
    by_engine: dict[str, list] = defaultdict(list)
    matrix: dict[str, list] = defaultdict(list)
    for t in closed:
        by_strategy[t["strategy_id"]].append(t)
        by_engine[t["engine_id"]].append(t)
        matrix[f"{t['strategy_id']}|REG{(t.get('regime_code') or 0):02d}"].append(t)
    reasons: dict[str, int] = defaultdict(int)
    for nt in no_trades:
        for r in nt.get("no_trade_reasons", []) or ["UNSPECIFIED"]:
            reasons[r] += 1
    return {
        "portfolio": stats(closed),
        "by_strategy": {k: stats(v) for k, v in by_strategy.items()},
        "by_engine": {k: stats(v) for k, v in by_engine.items()},
        "strategy_regime_matrix": {k: {"n": len(v), "expectancy": round(sum(x["net_pnl"] for x in v) / len(v), 2),
                                       "sample": "OK" if len(v) >= min_sample else "INSUFFICIENT_SAMPLE"}
                                   for k, v in matrix.items()},
        "no_trade": {"count": len(no_trades), "by_reason": dict(sorted(reasons.items(), key=lambda x: -x[1]))},
        "note": "A handful of winners is not evidence of an edge. Cells under 30 closed trades are INSUFFICIENT_SAMPLE.",
    }
