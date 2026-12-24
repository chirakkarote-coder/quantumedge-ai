"""One journal row per paper trade, built from the running engine (shared by /api/journal and the saved journal)."""
from __future__ import annotations

from typing import Any

from ..common.clock import ist_iso
from .snapshot import regime_family


def ratchet_index(p: Any) -> dict[str, list[dict]]:
    rat: dict[str, list[dict]] = {}
    for e in p.bus.latest("qe.ratchet.event.v1", 100_000):
        pl = e["payload"]
        rat.setdefault(pl["trade_id"], []).append(pl)
    return rat


def trade_row(p: Any, t: Any, rat: dict[str, list[dict]]) -> dict[str, Any] | None:
    pos = t.position
    if pos is None:
        return None
    rec = t.record or {}
    fills = p.ledger.for_trade(t.trade_id)
    ent = [f for f in fills if f["purpose"] == "ENTRY"]
    ext = [f for f in fills if f["purpose"] == "EXIT"]
    qty = pos.legs[0]["qty"] if pos.legs else 0
    sign = {"BUY": 1, "SELL": -1}

    def per_unit(fs: list[dict]) -> float | None:
        if not fs:
            return None
        by: dict[str, list[dict]] = {}
        for f in fs:
            by.setdefault(f["instrument_id"], []).append(f)
        v = 0.0
        for iid, xs in by.items():
            q = sum(x["qty"] for x in xs)
            avg = sum(x["price"] * x["qty"] for x in xs) / q if q else 0.0
            leg = next((l for l in pos.legs if l["instrument_id"] == iid), None)
            side = (leg or {}).get("side") or xs[0]["side"]
            v += sign.get(side, 1) * avg       # value of the position per unit, as the entry_value is defined
        return round(v, 2)

    costs = (rec.get("costs") or {})
    steps = [{"t": ist_iso(r["ts_ms"]), "ms": r["ts_ms"], "from": r["from_state"], "to": r["to_state"],
              "stop_from": r["previous_stop"], "stop_to": r["new_stop"], "value": r["reference_value"],
              "locked_pnl": round((r["new_stop"] - pos.entry_value) * qty, 2), "reason": r["reason"]}
             for r in sorted(rat.get(t.trade_id, []), key=lambda r: r["ts_ms"])]
    c = t.candidate
    snap = getattr(t, "snapshot", None) or {}
    entry_ms = ent[0]["fill_ms"] if ent else pos.opened_ms
    exit_ms = rec.get("closed_ms") or (ext[-1]["fill_ms"] if ext else None)
    kinds = sorted({getattr(l, "kind", "") for l in c.legs})
    ordered = sum(l.qty for l in t.entry_order.legs) // max(len(t.entry_order.legs), 1) if t.entry_order else None
    # execution quality: entry fill vs the quote the decision used (buy: ask, sell: bid), per unit
    slip = None
    if ent and c.legs:
        l0 = c.legs[0]
        f0 = [f for f in ent if f["instrument_id"] == l0.instrument_id]
        if f0:
            avg = sum(f["price"] * f["qty"] for f in f0) / max(sum(f["qty"] for f in f0), 1)
            ref = l0.ref_ask if l0.side == "BUY" else l0.ref_bid
            if ref:
                slip = round((avg - ref) if l0.side == "BUY" else (ref - avg), 2)
    exit_delay = None
    if t.exit_order is not None and ext:
        exit_delay = round((ext[-1]["fill_ms"] - t.exit_order.created_ms) / 1000, 1)
    return {
        "trade_id": t.trade_id, "underlying": pos.underlying, "status": t.status,
        "strategy": f"{pos.strategy_id} · {pos.engine_id}", "strategy_id": pos.strategy_id, "engine_id": pos.engine_id,
        "strategy_name": getattr(c, "strategy_name", pos.strategy_id), "structure": getattr(c, "structure", None),
        "direction": c.direction, "option_kind": "/".join(k for k in kinds if k) or None,
        "legs": [f"{l['side']} {l['instrument_id'].replace('NSE_OPT_', '')} × {l['qty']}" for l in pos.legs],
        "qty": qty, "ordered_qty": ordered, "entry_trigger": rec.get("entry_trigger"),
        "validation": rec.get("validation"), "provenance": rec.get("provenance"),
        "decision_ms": snap.get("ts_ms") or getattr(c, "regime_eval_ts", None),
        "entry_ms": entry_ms, "entry_ist": ist_iso(entry_ms),
        "exit_ms": exit_ms, "exit_ist": ist_iso(exit_ms) if exit_ms else None,
        "held_min": rec.get("held_min"),
        "entry_value": round(pos.entry_value, 2), "exit_value": per_unit(ext),
        "initial_stop": round(pos.initial_stop, 2), "final_stop": round(pos.stop, 2), "target": round(pos.target, 2),
        "R": round(pos.R, 2), "risk_rupees": round(pos.R * qty, 2), "last_value": pos.last_value,
        "gross_pnl": rec.get("gross_pnl"), "costs": costs.get("total") if isinstance(costs, dict) else None,
        "cost_detail": costs if isinstance(costs, dict) else None, "net_pnl": rec.get("net_pnl"),
        "open_pnl": round((pos.last_value - pos.entry_value) * qty, 2) if t.status in ("OPEN", "EXITING") and pos.last_value is not None else None,
        "exit_reason": pos.exit_reason, "exit_label": pos.exit_label, "ratchet_final": pos.ratchet,
        "mfe": round(pos.mfe, 2), "mae": round(pos.mae, 2),
        "regime_code": rec.get("regime_code"), "regime_family": regime_family(rec.get("regime_code")),
        "entry_slippage": slip, "exit_delay_s": exit_delay,
        "entry_delay_s": round((entry_ms - snap["ts_ms"]) / 1000, 1) if snap.get("ts_ms") and entry_ms else None,
        "ratchet_steps": steps,
        "marks": [{"t": m["t"], "value": m["value"], "stop": round(m["stop"], 2), "target": m.get("target"),
                   "pnl": m.get("pnl"), "spot": m.get("spot"), "quote_age_ms": m.get("quote_age_ms")} for m in pos.marks],
        # 22 Dec 2026: the plan and the rules the trade was managed by, so it can be re-checked later
        "scalp_setup": rec.get("scalp_setup"), "economics": getattr(c, "economics", None), "design": getattr(c, "design", None),
        "exit_rules": {"invalidation_level": pos.invalidation_level, "max_hold_min": pos.max_hold_min,
                       "ratchet": dict(p.cfg.ratchet)},
        "risk_decision": t.risk, "config_hash": p.cfg.hash,
        "score": getattr(c, "score", None),
        "entry_snapshot": snap or None,
        # 9 Dec 2026 (Trading rework): the execution evidence is saved with the trade, so Orders & Fills and
        # Reconciliation still work after a restart. One correlation ID links the decisions to this trade.
        "correlation_id": rec.get("correlation_id"),
        "orders": [order_dict(o) for o in (t.entry_order, t.exit_order) if o is not None],
        "fills": [fill_dict(f) for f in fills],
        "exit_event": exit_event(p, t.trade_id),
    }


def order_dict(o: Any) -> dict[str, Any]:
    return {"order_id": o.order_id, "trade_id": o.trade_id, "purpose": o.purpose, "status": o.status, "reason": o.reason,
            "created_ms": o.created_ms, "eligible_ms": o.eligible_ms, "closed": o.closed,
            "fill_model_version": o.fill_model_version, "rejections": list(o.rejections or [])[-20:],
            "legs": [{"instrument_id": l.instrument_id, "side": l.side, "qty": l.qty, "filled": l.filled, "limit": l.limit}
                     for l in o.legs]}


def fill_dict(f: dict[str, Any]) -> dict[str, Any]:
    q = f.get("quote") or {}
    return {k: f.get(k) for k in ("fill_id", "order_id", "trade_id", "purpose", "instrument_id", "side", "qty", "price",
                                  "fill_ms", "label", "fill_model_version", "fast_market_slippage", "quote_age_ms")} | {
        "quote": {k: q.get(k) for k in ("bid", "ask", "exchange_ms", "receive_ms", "provenance")}}


def exit_event(p: Any, trade_id: str) -> dict[str, Any] | None:
    try:
        evs = [e["payload"] for e in p.bus.latest("qe.exit.event.v1", 2000) if e["payload"].get("trade_id") == trade_id]
    except Exception:  # noqa: BLE001
        return None
    return evs[-1] if evs else None
