"""Portfolio optimizer as a risk-budget allocator (display only).

It answers: within the configured paper risk limits, how many lots of each candidate
position fit? It does not maximise expected return, because no validated return
estimate exists yet; it spreads the risk budget by the user's priority order and
applies the same limits the engine uses (loss per trade, aggregate premium at risk,
concurrent positions, one position per underlying, same-direction correlation factor).
"""
from __future__ import annotations

import math
from typing import Any


def limits(cfg: dict) -> dict[str, float]:
    r = cfg.get("risk", {}) or {}
    cap = float(r.get("paper_capital", 0) or 0)
    return {"capital": cap,
            "max_loss_per_trade": cap * float(r.get("max_loss_per_trade_pct", 0)) / 100,
            "premium_at_risk": cap * float(r.get("aggregate_premium_at_risk_pct", 0)) / 100,
            "daily_loss_limit": cap * float(r.get("daily_loss_limit_pct", 0)) / 100,
            "max_concurrent_positions": int(r.get("max_concurrent_positions", 1)),
            "max_positions_per_underlying": int(r.get("max_positions_per_underlying", 1)),
            "correlation_factor": float(r.get("same_direction_correlation_factor", 1.0))}


def allocate(cfg: dict, candidates: list[dict[str, Any]], capital: float | None = None) -> dict[str, Any]:
    """candidates: [{name, underlying, direction (LONG/SHORT), premium (per unit), stop (per unit),
    lot_size}] in priority order. Returns lots per candidate and the binding limit."""
    lim = limits(cfg)
    if capital:
        scale = float(capital) / lim["capital"] if lim["capital"] else 0
        for k in ("capital", "max_loss_per_trade", "premium_at_risk", "daily_loss_limit"):
            lim[k] = lim[k] * scale if k != "capital" else float(capital)
    rows: list[dict[str, Any]] = []
    used_premium = 0.0
    used_unders: dict[str, int] = {}
    dir_risk: dict[str, float] = {}
    taken = 0
    for c in candidates:
        name = str(c.get("name") or c.get("underlying") or "Position")[:40]
        try:
            prem, stop, lot = float(c["premium"]), float(c["stop"]), int(c["lot_size"])
        except (KeyError, TypeError, ValueError):
            rows.append({"name": name, "lots": 0, "reason": "Premium, stop and lot size must be numbers."})
            continue
        u, d = str(c.get("underlying", "")).upper(), str(c.get("direction", "LONG")).upper()
        row: dict[str, Any] = {"name": name, "underlying": u, "direction": d, "premium_per_lot": round(prem * lot, 2),
                               "risk_per_lot": round(min(stop, prem) * lot, 2)}
        if prem <= 0 or stop <= 0 or lot <= 0:
            rows.append({**row, "lots": 0, "reason": "Premium, stop and lot size must be above zero."})
            continue
        if taken >= lim["max_concurrent_positions"]:
            rows.append({**row, "lots": 0, "reason": f"Concurrent position limit ({lim['max_concurrent_positions']}) reached."})
            continue
        if used_unders.get(u, 0) >= lim["max_positions_per_underlying"]:
            rows.append({**row, "lots": 0, "reason": f"Already {used_unders[u]} position(s) on {u} (limit "
                                                       f"{lim['max_positions_per_underlying']})."})
            continue
        risk_lot = min(stop, prem) * lot          # a long option cannot lose more than its premium
        # positions in the same direction count with the correlation factor against the per-trade loss
        factor = lim["correlation_factor"] if dir_risk.get(d) else 1.0
        by_loss = math.floor(lim["max_loss_per_trade"] / (risk_lot * factor))
        by_prem = math.floor((lim["premium_at_risk"] - used_premium) / (prem * lot))
        lots = max(0, min(by_loss, by_prem))
        binding = "loss per trade" if by_loss <= by_prem else "aggregate premium at risk"
        if factor > 1 and by_loss <= by_prem:
            binding += f" (scaled by the {factor:g}x same-direction factor)"
        row.update(lots=lots, quantity=lots * lot, premium=round(lots * prem * lot, 2), max_loss=round(lots * risk_lot, 2),
                   binding=binding,
                   reason=None if lots else f"One lot exceeds the {binding} budget.")
        rows.append(row)
        if lots:
            taken += 1
            used_unders[u] = used_unders.get(u, 0) + 1
            used_premium += lots * prem * lot
            dir_risk[d] = dir_risk.get(d, 0) + lots * risk_lot
    total_loss = sum(r.get("max_loss", 0) for r in rows)
    return {"limits": {k: round(v, 2) if isinstance(v, float) else v for k, v in lim.items()}, "rows": rows,
            "totals": {"premium": round(used_premium, 2), "max_loss": round(total_loss, 2),
                       "premium_used_pct": round(used_premium / lim["premium_at_risk"] * 100, 1) if lim["premium_at_risk"] else None,
                       "within_daily_loss_limit": total_loss <= lim["daily_loss_limit"]},
            "method": "Lots per position = the smaller of (loss per trade ÷ risk per lot) and (premium budget left ÷ "
                      "premium per lot), taken in your priority order. Risk per lot is the smaller of the stop distance "
                      "and the premium. It allocates risk; it does not predict returns.",
            "decision_use": False}
