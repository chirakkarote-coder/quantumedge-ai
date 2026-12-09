"""Trading › Orders & Fills and Trading › Entry & Exit Decisions (Manoj, 9 Dec 2026).

Both read the saved journal (trades with their orders and fills, and the decisions log), so they still show earlier
runs after a restart. Nothing is rebuilt for trades or days saved before the 9 Dec build: they are reported as
having no saved evidence. Paper trading only.
"""
from __future__ import annotations

import statistics
from typing import Any

OPEN_STATES = ("OPEN", "EXITING", "ORDERED")
LABELS = ("REAL", "DERIVED", "ESTIMATED", "PROXY", "UNAVAILABLE")


def _label(prov: Any) -> str:
    p = str(prov or "").upper()
    if p in LABELS:
        return p
    if p in ("SYNTHETIC", "MODELLED", "STATIC"):
        return "ESTIMATED"
    return "UNAVAILABLE"


def fill_view(f: dict[str, Any], limit_ms: dict[str, int]) -> dict[str, Any]:
    q = f.get("quote") or {}
    bid, ask, px, qty = q.get("bid"), q.get("ask"), f.get("price"), int(f.get("qty") or 0)
    mid = (bid + ask) / 2 if bid is not None and ask is not None else None
    slip = None
    if mid is not None and px is not None:
        slip = (px - mid) if f.get("side") == "BUY" else (mid - px)     # positive = paid away from mid
    age = f.get("quote_age_ms")
    lim = limit_ms.get(f.get("purpose") or "ENTRY")
    return {"fill_id": f.get("fill_id"), "order_id": f.get("order_id"), "trade_id": f.get("trade_id"),
            "purpose": f.get("purpose"), "instrument_id": f.get("instrument_id"), "side": f.get("side"), "qty": qty,
            "price": px, "fill_ms": f.get("fill_ms"), "bid": bid, "ask": ask, "mid": None if mid is None else round(mid, 4),
            "quote_ms": q.get("receive_ms") or q.get("exchange_ms"), "slippage_pts": None if slip is None else round(slip, 4),
            "slippage_inr": None if slip is None else round(slip * qty, 2), "quote_age_ms": age,
            "stale": (age is not None and lim is not None and age > lim), "limit_ms": lim,
            "fast_market": bool(f.get("fast_market_slippage")), "data_label": _label(q.get("provenance"))}


def orders_view(trades: list[dict[str, Any]], limit_ms: dict[str, int], unfilled: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """trades = saved journal trades (with orders and fills); unfilled = entry orders that never filled (no trade was
    opened, so they are only in the decisions log)."""
    orders: list[dict[str, Any]] = []
    no_evidence = []
    seen = {o.get("order_id") for t in trades for o in (t.get("orders") or [])}
    for o in unfilled or []:
        if o.get("order_id") in seen:
            continue
        legs = o.get("legs") or []
        req = sum(int(l.get("qty") or 0) for l in legs)
        orders.append({"order_id": o.get("order_id"), "trade_id": o.get("trade_id"), "correlation_id": o.get("correlation_id"),
                       "day": None, "source": o.get("source"), "underlying": o.get("underlying"),
                       "strategy": f"{o.get('strategy_id', '')} {o.get('strategy_name') or ''}".strip(),
                       "created_ms": o.get("created_ms"), "purpose": o.get("purpose"), "status": o.get("status"),
                       "instruments": [f"{l.get('side')} {str(l.get('instrument_id', '')).replace('NSE_OPT_', '')}" for l in legs],
                       "requested_qty": req, "filled_qty": 0, "remaining_qty": req, "unfilled_closed": True,
                       "reason": o.get("reason"), "rejections": o.get("rejections") or [], "fills": [],
                       "fill_model_version": o.get("fill_model_version")})
    for t in trades:
        os_, fs = t.get("orders"), t.get("fills")
        if not isinstance(os_, list) or not isinstance(fs, list):
            no_evidence.append({"trade_id": t.get("trade_id"), "day": t.get("day"), "underlying": t.get("underlying"),
                                "entry_ist": t.get("entry_ist"), "net_pnl": t.get("net_pnl")})
            continue
        fv = [fill_view(f, limit_ms) for f in fs]
        for o in os_:
            legs = o.get("legs") or []
            req = sum(int(l.get("qty") or 0) for l in legs)
            filled = sum(int(l.get("filled") or 0) for l in legs)
            ofills = sorted((f for f in fv if f["order_id"] == o.get("order_id")), key=lambda f: f["fill_ms"] or 0)
            closed = bool(o.get("closed")) or o.get("status") in ("FILLED", "UNFILLED")
            orders.append({
                "order_id": o.get("order_id"), "trade_id": t.get("trade_id"), "correlation_id": t.get("correlation_id"),
                "day": t.get("day"), "source": t.get("source"), "underlying": t.get("underlying"),
                "strategy": f"{t.get('strategy_id', '')} {t.get('strategy_name') or ''}".strip(),
                "created_ms": o.get("created_ms"), "purpose": o.get("purpose"), "status": o.get("status"),
                "instruments": [f"{l.get('side')} {str(l.get('instrument_id', '')).replace('NSE_OPT_', '')}" for l in legs],
                "requested_qty": req, "filled_qty": filled,
                "remaining_qty": 0 if o.get("status") == "FILLED" else req - filled,
                "unfilled_closed": closed and filled < req, "reason": o.get("reason"),
                "rejections": o.get("rejections") or [], "fills": ofills,
                "fill_model_version": o.get("fill_model_version"),
            })
    orders.sort(key=lambda o: o.get("created_ms") or 0, reverse=True)
    fills = [f for o in orders for f in o["fills"]]
    ages = [f["quote_age_ms"] for f in fills if f["quote_age_ms"] is not None]
    slips = [f["slippage_pts"] for f in fills if f["slippage_pts"] is not None]
    slip_inr = [f["slippage_inr"] for f in fills if f["slippage_inr"] is not None]
    n_filled = sum(1 for o in orders if o["status"] == "FILLED")
    kpi = {
        "orders": len(orders), "orders_filled": n_filled, "orders_partial": sum(1 for o in orders if o["status"] == "PARTIAL"),
        "orders_unfilled": sum(1 for o in orders if o["status"] == "UNFILLED"),
        "fill_rate": round(n_filled / len(orders), 4) if orders else None,
        "fills": len(fills), "avg_slippage_pts": round(statistics.fmean(slips), 4) if slips else None,
        "worst_slippage_pts": round(max(slips), 4) if slips else None,
        "total_slippage_inr": round(sum(slip_inr), 2) if slip_inr else None,
        "median_quote_age_ms": statistics.median(ages) if ages else None, "worst_quote_age_ms": max(ages) if ages else None,
        "stale_fills": sum(1 for f in fills if f["stale"]), "fast_market_fills": sum(1 for f in fills if f["fast_market"]),
        "basis": {"orders": "per order (entry and exit orders)", "fill_rate": "orders fully FILLED ÷ all orders",
                  "slippage": "per fill: BUY fill - quote mid, SELL quote mid - fill (per unit; ₹ = × qty)",
                  "quote_age": "per fill: fill time - time the quote was received"},
    }
    return {"orders": orders, "kpi": kpi, "limit_ms": limit_ms, "no_evidence": no_evidence,
            "note": "The fill model never cancels or rejects an order: an order ends FILLED, PARTIAL or UNFILLED and any "
                    "unfilled quantity is shown as remaining. The quote-age limit is a monitoring reference, not proof "
                    "that a quote was valid."}


CATEGORIES = ["ENTERED", "AUTHORISED_NOT_FILLED", "REJECTED_RISK", "REJECTED_ENTRY", "BLOCKED_REENTRY", "BLOCKED_SUPERVISOR",
              "WAITING", "NO_SETUP"]
CATEGORY_TEXT = {
    "ENTERED": "Entered (paper trade opened)", "AUTHORISED_NOT_FILLED": "Authorised, order not filled",
    "REJECTED_RISK": "Rejected by risk", "REJECTED_ENTRY": "Rejected by entry rules (regime, filters)",
    "BLOCKED_REENTRY": "Blocked by re-entry rule", "BLOCKED_SUPERVISOR": "Blocked by supervisor",
    "WAITING": "Waiting for confirmation", "NO_SETUP": "No setup (NO TRADE)"}


def decisions_view(events: list[dict[str, Any]], trades: list[dict[str, Any]]) -> dict[str, Any]:
    by_corr: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.get("kind") == "order":
            continue
        cid = e.get("correlation_id") or e.get("selection_id") or e.get("decision_id")
        g = by_corr.setdefault(cid, {"correlation_id": cid, "selection": None, "decisions": [], "run_key": e.get("run_key"),
                                     "source": e.get("source")})
        if e.get("kind") == "selection":
            g["selection"] = e
        else:
            g["decisions"].append(e)
    trade_by_corr = {t.get("correlation_id"): t for t in trades if t.get("correlation_id")}
    rows = []
    for g in by_corr.values():
        s = g["selection"] or {}
        ds = sorted(g["decisions"], key=lambda d: d.get("ts_ms") or 0)
        t = trade_by_corr.get(g["correlation_id"])
        sup = [d for d in ds if d.get("type") == "SUPERVISOR"]
        ent = next((d for d in ds if d.get("type") == "ENTRY"), None)
        rsk = next((d for d in ds if d.get("type") == "RISK"), None)
        auth = next((d for d in sup if d.get("outcome") == "AUTHORISED_FOR_PAPER"), None)
        reasons: list[str] = []
        if t is not None:
            cat = "ENTERED"
        elif any("SUP_REENTRY_BLOCK" in (d.get("reason_codes") or []) for d in sup):
            cat = "BLOCKED_REENTRY"
        elif sup and auth is None and ent is None and rsk is None:
            cat = "BLOCKED_SUPERVISOR"
        elif ent is not None and ent.get("outcome") != "ENTRY_VALID":
            cat = "REJECTED_ENTRY"
        elif rsk is not None and rsk.get("outcome") not in ("APPROVED", "REDUCED"):
            cat = "REJECTED_RISK"
        elif auth is not None:
            cat = "AUTHORISED_NOT_FILLED"
        elif s.get("decision") == "WAIT_FOR_CONFIRMATION":
            cat = "WAITING"
        else:
            cat = "NO_SETUP"
        for d in ds:
            if d.get("outcome") not in ("ENTRY_VALID", "APPROVED", "AUTHORISED_FOR_PAPER"):
                reasons += d.get("reason_codes") or []
        if cat in ("NO_SETUP", "WAITING"):
            reasons += s.get("no_trade_reasons") or []
        ts = s.get("ts_ms") or (ds[0].get("ts_ms") if ds else None)
        snap = (t or {}).get("entry_snapshot") or {}
        rows.append({
            "correlation_id": g["correlation_id"], "ts_ms": ts, "underlying": s.get("underlying") or (t or {}).get("underlying"),
            "trigger": s.get("trigger") or "5-minute bar close", "regime": s.get("regime_name") or (snap.get("regime") or {}).get("name"),
            "regime_code": s.get("regime_code") if s.get("regime_code") is not None else (snap.get("regime") or {}).get("code"),
            "strategy_id": s.get("strategy_id") or (t or {}).get("strategy_id"), "strategy_name": s.get("strategy_name") or (t or {}).get("strategy_name"),
            "direction": s.get("direction") if s.get("direction") is not None else (t or {}).get("direction"),
            "score": s.get("score") if s.get("score") is not None else (t or {}).get("score"),
            "oracle": snap.get("oracle"), "selection": s.get("decision"), "n_candidates": s.get("n_candidates"),
            "category": cat, "category_text": CATEGORY_TEXT[cat], "reason_codes": sorted(set(reasons)),
            "lots": (rsk or {}).get("lots") or (rsk or {}).get("quantity"),
            "steps": [{"type": d.get("type"), "outcome": d.get("outcome"), "reason_codes": d.get("reason_codes") or [],
                       "ts_ms": d.get("ts_ms"), "decision_id": d.get("decision_id")} for d in ds],
            "trade_id": (t or {}).get("trade_id"), "source": g["source"], "run_key": g["run_key"],
        })
    rows.sort(key=lambda r: r["ts_ms"] or 0, reverse=True)
    counts = {c: sum(1 for r in rows if r["category"] == c) for c in CATEGORIES}
    top: dict[str, int] = {}
    for r in rows:
        if r["category"] != "ENTERED":
            for c in r["reason_codes"]:
                top[c] = top.get(c, 0) + 1
    return {"rows": rows, "counts": counts, "category_text": CATEGORY_TEXT,
            "top_reasons": sorted(top.items(), key=lambda kv: -kv[1])[:12]}


def exit_timeline(t: dict[str, Any]) -> list[dict[str, Any]]:
    """Per trade: entry, initial stop, each ratchet step, the exit condition, the exit order, each exit fill, and the
    final reconciled position. A trigger, a decision and a fill are separate rows."""
    ev: list[dict[str, Any]] = []
    fills = t.get("fills") if isinstance(t.get("fills"), list) else []
    orders = t.get("orders") if isinstance(t.get("orders"), list) else []
    ent_f = [f for f in fills if f.get("purpose") == "ENTRY"]
    ev.append({"ms": t.get("entry_ms"), "event": "Trade opened", "detail": f"entry {t.get('entry_value')} per unit, qty {t.get('qty')}"
               + (f" ({len(ent_f)} entry fill(s))" if ent_f else "")})
    ev.append({"ms": t.get("entry_ms"), "event": "Initial stop", "detail": f"stop {t.get('initial_stop')} · target {t.get('target')} · 1R {t.get('R')}"})
    for i, s in enumerate(t.get("ratchet_steps") or []):
        ev.append({"ms": s.get("ms"), "event": "Ratchet activated" if i == 0 else "Ratchet step",
                   "detail": f"{s.get('from')} → {s.get('to')} · stop {s.get('stop_from')} → {s.get('stop_to')} · value {s.get('value')} · {s.get('reason') or ''}".strip()})
    xe = t.get("exit_event")
    if xe:
        ev.append({"ms": xe.get("ts_ms"), "event": "Exit condition met", "detail": f"{xe.get('reason')} · value {xe.get('reference_value')} · stop {xe.get('stop')}"})
    for o in orders:
        if o.get("purpose") == "EXIT":
            ev.append({"ms": o.get("created_ms"), "event": "Exit decision → paper exit order",
                       "detail": f"order {str(o.get('order_id'))[:8]} · {sum(int(l.get('qty') or 0) for l in o.get('legs') or [])} requested · status {o.get('status')}"})
    for f in fills:
        if f.get("purpose") == "EXIT":
            ev.append({"ms": f.get("fill_ms"), "event": "Exit fill", "detail": f"{f.get('side')} {f.get('qty')} @ {f.get('price')} · fill {str(f.get('fill_id'))[:8]}"})
    if t.get("net_pnl") is not None:
        ev.append({"ms": t.get("exit_ms"), "event": "Position closed", "detail": f"gross {t.get('gross_pnl')} · costs {t.get('costs')} · net {t.get('net_pnl')} · {t.get('exit_reason')}"})
    elif t.get("status") == "INTERRUPTED":
        ev.append({"ms": None, "event": "Interrupted", "detail": "The app stopped while this trade was open; no exit was recorded."})
    if not fills and not orders:
        ev.append({"ms": None, "event": "Execution evidence", "detail": "Orders and fills were not saved for trades before the 9 Dec 2026 build."})
    return sorted(ev, key=lambda e: (e["ms"] is None, e["ms"] or 0))
