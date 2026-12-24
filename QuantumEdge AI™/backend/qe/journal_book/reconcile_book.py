"""Trade reconciliation (Manoj, 9 Dec 2026): Trading › Reconciliation.

The journal is the record; reconciliation checks it independently against the execution evidence. Every paper fill is
saved with its trade (from the 9 Dec build), so for those trades the checks are recomputed from the fills, leg by leg:

  1 Quantity      per leg: entry qty - exit qty = open qty; a closed trade has nothing open
  2 Price         per leg from the fills (BUY: exit - entry, SELL: entry - exit) x qty, summed = saved gross P&L
  3 Costs         gross - costs = net; cost parts add up to the total; costs recomputed from the fills with the
                  same cost model = saved costs (only when the rate version is unchanged)
  4 Ledger        net P&L from the fills = saved journal net P&L
  5 Session total this app run's saved net P&L = the risk book's realised P&L; trades closed in the engine but not
                  saved are listed
  6 Broker        NOT APPLICABLE: paper trading only

Trades saved before the fills were kept get the arithmetic checks on their saved values only and are NOT CHECKABLE
(historical execution ledger unavailable) unless an arithmetic check fails, which is a MISMATCH. Nothing is rebuilt.
"""
from __future__ import annotations

import csv
import io
import time
from typing import Any

COST_KEYS = ("brokerage", "stt", "exchange", "sebi", "stamp", "gst")
PASS, FAIL, NA, NAPP = "PASS", "FAIL", "NOT CHECKABLE", "NOT APPLICABLE"
OPEN_STATES = ("OPEN", "EXITING", "ORDERED")
NO_LEDGER = "Historical execution ledger unavailable: fills were not saved for trades before the 9 Dec 2026 build."
CHECKS = ("Quantity", "Price", "Costs", "Ledger")


def _num(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _chk(name: str, status: str, detail: str, diff: float | None = None) -> dict[str, Any]:
    return {"check": name, "status": status, "detail": detail, "diff": None if diff is None else round(diff, 2)}


def from_fills(fills: list[dict[str, Any]], cost_fn: Any = None, per_order: bool = True) -> dict[str, Any]:
    """per_order=False charges brokerage on every fill slice, the rule used for trades saved before 22 Dec 2026.
    Per-leg quantities, gross P&L and (with cost_fn(side, price, qty) -> dict) costs, from fills alone."""
    legs: dict[str, dict[str, Any]] = {}
    for f in fills:
        L = legs.setdefault(f["instrument_id"], {"instrument_id": f["instrument_id"], "entry_qty": 0, "exit_qty": 0,
                                                 "in_val": 0.0, "out_val": 0.0, "side": None})
        q, px = int(f.get("qty") or 0), float(f.get("price") or 0)
        if f.get("purpose") == "ENTRY":
            L["entry_qty"] += q
            L["in_val"] += px * q
            L["side"] = L["side"] or f.get("side")
        else:
            L["exit_qty"] += q
            L["out_val"] += px * q
    gross, out = 0.0, []
    for L in legs.values():
        ai = L["in_val"] / L["entry_qty"] if L["entry_qty"] else None
        ao = L["out_val"] / L["exit_qty"] if L["exit_qty"] else None
        rq = min(L["entry_qty"], L["exit_qty"])
        sgn = 1 if (L["side"] or "BUY") == "BUY" else -1
        g = sgn * ((ao or 0) - (ai or 0)) * rq if rq else 0.0
        gross += g
        out.append({"instrument_id": L["instrument_id"], "side": L["side"], "entry_qty": L["entry_qty"], "exit_qty": L["exit_qty"],
                    "open_qty": L["entry_qty"] - L["exit_qty"], "avg_entry": None if ai is None else round(ai, 4),
                    "avg_exit": None if ao is None else round(ao, 4), "gross_pnl": round(g, 2)})
    costs = None
    if cost_fn is not None:
        costs = {k: 0.0 for k in COST_KEYS}
        groups: dict[Any, list[float]] = {}
        for i, f in enumerate(fills):
            g = groups.setdefault((f.get("order_id") or i, f["instrument_id"], f.get("side")) if per_order else (i, None, f.get("side")), [0.0, 0])
            g[0] += float(f.get("price") or 0) * int(f.get("qty") or 0)
            g[1] += int(f.get("qty") or 0)
        for (_, _, side), (val, q) in groups.items():
            c = cost_fn(side, val / q if q else 0.0, q)
            for k in COST_KEYS:
                costs[k] += c.get(k) or 0.0
        costs = {k: round(v, 2) for k, v in costs.items()} | {"total": round(sum(costs.values()), 2)}
    any_open = any(l["open_qty"] for l in out)
    return {"legs": out, "gross_pnl": round(gross, 2), "costs": costs, "any_open": any_open,
            "net_pnl": None if any_open or costs is None else round(gross - costs["total"], 2), "n_fills": len(fills)}


def check_trade(t: dict[str, Any], cost_fn: Any = None, cost_version: str | None = None) -> dict[str, Any]:
    status = t.get("status") or "?"
    qty, ev, xv = _num(t.get("qty")), _num(t.get("entry_value")), _num(t.get("exit_value"))
    gross, costs, net = _num(t.get("gross_pnl")), _num(t.get("costs")), _num(t.get("net_pnl"))
    detail = t.get("cost_detail") if isinstance(t.get("cost_detail"), dict) else None
    fills = t.get("fills") if isinstance(t.get("fills"), list) else None
    has_fills = bool(fills)
    same_rates = detail is not None and cost_version is not None and detail.get("version") == cost_version
    led = from_fills(fills, cost_fn if same_rates else None, per_order=(detail or {}).get("brokerage_basis") == "ORDER") if has_fills else None
    closed = net is not None and status not in OPEN_STATES and status != "INTERRUPTED"
    checks: list[dict[str, Any]] = []

    # 1 quantity
    if led is None:
        checks.append(_chk("Quantity", NA, NO_LEDGER))
    else:
        txt = "; ".join(f"{l['instrument_id'].replace('NSE_OPT_', '')} in {l['entry_qty']} out {l['exit_qty']} open {l['open_qty']}" for l in led["legs"])
        bad = any(l["open_qty"] < 0 for l in led["legs"]) or (closed and led["any_open"])
        checks.append(_chk("Quantity", FAIL if bad else PASS, txt + (" · closed trade still has open quantity" if closed and led["any_open"] else "")))

    # 2 price
    if not closed:
        checks.append(_chk("Price", NA, "Trade not closed."))
    elif led is not None and gross is not None:
        d = gross - led["gross_pnl"]
        legs = " + ".join(f"{'+' if l['side'] == 'BUY' else '-'}({fmt2(l['avg_exit'])} - {fmt2(l['avg_entry'])}) x {min(l['entry_qty'], l['exit_qty'])}" for l in led["legs"])
        checks.append(_chk("Price", PASS if abs(d) <= 1.0 else FAIL, f"from fills: {legs} = {led['gross_pnl']:,.2f}; saved gross {gross:,.2f}", d))
    elif None not in (qty, ev, xv, gross):
        exp = (xv - ev) * qty
        d = gross - exp
        tol = max(1.0, 0.01 * qty * max(1, len(t.get("legs") or [])))
        checks.append(_chk("Price", PASS if abs(d) <= tol else FAIL,
                           f"from saved per-unit values (no fills saved): ({xv:.2f} - {ev:.2f}) x {qty:g} = {exp:,.2f}; saved gross {gross:,.2f}", d))
    else:
        checks.append(_chk("Price", NA, "Fills, entry/exit values or gross P&L not saved."))

    # 3 costs
    if not closed:
        checks.append(_chk("Costs", NA, "Trade not closed."))
    elif gross is None or costs is None:
        checks.append(_chk("Costs", NA, "Gross P&L or costs not saved."))
    else:
        parts = []
        d_net = net - (gross - costs)
        parts.append(f"{gross:,.2f} - {costs:,.2f} = {gross - costs:,.2f} (saved net {net:,.2f})")
        d_parts = 0.0
        if detail is not None:
            s = sum(_num(detail.get(k)) or 0.0 for k in COST_KEYS)
            d_parts = costs - s
            parts.append(f"parts add to {s:,.2f}")
        d_model = 0.0
        if led is not None and led["costs"] is not None:
            d_model = costs - led["costs"]["total"]
            parts.append(f"cost model on the fills {led['costs']['total']:,.2f}")
        elif detail is not None and not same_rates:
            parts.append(f"rates {detail.get('version') or '?'} differ from today's, model not re-run")
        worst = max((abs(d_net), d_net), (abs(d_parts), d_parts), (abs(d_model), d_model))[1]
        ok = abs(d_net) <= 1.0 and abs(d_parts) <= 0.6 and abs(d_model) <= 1.0
        checks.append(_chk("Costs", PASS if ok else FAIL, "; ".join(parts), None if ok else worst))

    # 4 ledger vs journal
    if led is None:
        checks.append(_chk("Ledger", NA, NO_LEDGER))
    elif not closed:
        checks.append(_chk("Ledger", NA, "Trade not closed."))
    elif led["any_open"]:
        checks.append(_chk("Ledger", FAIL, "Fills leave quantity open but the trade is saved as closed."))
    elif led["net_pnl"] is None:
        checks.append(_chk("Ledger", NA, "Cost rates changed since the trade, so net P&L from the fills cannot be recomputed."))
    else:
        d = net - led["net_pnl"]
        checks.append(_chk("Ledger", PASS if abs(d) <= 1.0 else FAIL, f"net from {led['n_fills']} fills {led['net_pnl']:,.2f}; journal {net:,.2f}", d))

    by = {c["check"]: c["status"] for c in checks}
    fails = [c for c in checks if c["status"] == FAIL]
    if status == "INTERRUPTED":
        overall = "INTERRUPTED"
    elif status in OPEN_STATES:
        overall = "OPEN" if not fails else "MISMATCH"
    elif fails:
        overall = "MISMATCH"
    elif all(by[k] == PASS for k in CHECKS):
        overall = "MATCHED"
    else:
        overall = "NOT CHECKABLE"
    reason = "; ".join(f"{c['check']}: {c['detail']}" for c in fails) if fails else (
        NO_LEDGER if overall == "NOT CHECKABLE" and led is None else next((f"{c['check']}: {c['detail']}" for c in checks if c["status"] == NA), "") if overall == "NOT CHECKABLE" else "")
    return {
        "trade_id": t.get("trade_id"), "correlation_id": t.get("correlation_id"), "day": t.get("day"), "source": t.get("source"),
        "session": t.get("session"), "underlying": t.get("underlying"),
        "strategy": t.get("strategy") or f"{t.get('strategy_id', '')} · {t.get('engine_id', '')}",
        "entry_ms": t.get("entry_ms"), "entry_ist": t.get("entry_ist"), "exit_ist": t.get("exit_ist"), "status": status, "qty": qty,
        "entry_qty": sum(l["entry_qty"] for l in led["legs"]) if led else None,
        "exit_qty": sum(l["exit_qty"] for l in led["legs"]) if led else None,
        "open_qty": sum(l["open_qty"] for l in led["legs"]) if led else None,
        "entry_value": ev, "exit_value": xv, "gross_pnl": gross, "costs": costs, "net_pnl": net,
        "cost_detail": {k: _num(detail.get(k)) for k in COST_KEYS} if detail else None,
        "cost_share_pct": round(costs / gross * 100, 1) if costs is not None and gross is not None and gross > 0 else None,
        "exit_reason": t.get("exit_reason"), "run_key": t.get("run_key"), "fills_saved": has_fills,
        "legs_from_fills": led["legs"] if led else None,
        "overall": overall, "checks": checks, "failure_reason": reason,
        "difference": round(sum(abs(c["diff"] or 0) for c in fails), 2) if fails else None,
    }


def fmt2(v: Any) -> str:
    return "—" if v is None else f"{float(v):.2f}"


def reconcile_all(rows: list[dict[str, Any]], current_run: str | None, realised_now: float | None, today: str | None,
                  cost_fn: Any = None, cost_version: str | None = None, engine_closed: list[str] | None = None) -> dict[str, Any]:
    """rows = saved journal trades (live rows for the running app); engine_closed = trade ids the running engine
    has closed, to find trades missing from the journal."""
    trades = [check_trade(t, cost_fn, cost_version) for t in rows]
    trades.sort(key=lambda r: (r.get("day") or "", r.get("entry_ms") or 0), reverse=True)
    counts: dict[str, int] = {}
    for r in trades:
        counts[r["overall"]] = counts.get(r["overall"], 0) + 1
    closed = [r for r in trades if r["net_pnl"] is not None and r["status"] not in OPEN_STATES and r["status"] != "INTERRUPTED"]
    tot = {"gross": round(sum(r["gross_pnl"] or 0 for r in closed), 2), "costs": round(sum(r["costs"] or 0 for r in closed), 2),
           "net": round(sum(r["net_pnl"] or 0 for r in closed), 2), "n": len(closed)}
    parts = {k: round(sum((r["cost_detail"] or {}).get(k) or 0 for r in closed), 2) for k in COST_KEYS}
    days: dict[str, dict[str, Any]] = {}
    for r in trades:
        d = days.setdefault(r["day"] or "?", {"day": r["day"] or "?", "n": 0, "matched": 0, "mismatch": 0, "open": 0,
                                               "not_checkable": 0, "interrupted": 0, "gross": 0.0, "costs": 0.0, "net": 0.0})
        d["n"] += 1
        d[{"MATCHED": "matched", "MISMATCH": "mismatch", "OPEN": "open", "INTERRUPTED": "interrupted"}.get(r["overall"], "not_checkable")] += 1
        if r in closed:
            for k, src in (("gross", "gross_pnl"), ("costs", "costs"), ("net", "net_pnl")):
                d[k] += r[src] or 0
    for d in days.values():
        for k in ("gross", "costs", "net"):
            d[k] = round(d[k], 2)
        d["status"] = ("MISMATCH" if d["mismatch"] else "OPEN" if d["open"] else "INCOMPLETE" if d["interrupted"]
                       else "MATCHED" if d["matched"] == d["n"] else "NOT CHECKABLE" if not d["matched"] else "INCOMPLETE")
    # 5 session total
    run_rows = [r for r in closed if current_run and r["run_key"] == current_run]
    saved_ids = {r["trade_id"] for r in trades}
    missing = [x for x in (engine_closed or []) if x not in saved_ids]
    if realised_now is None or not current_run:
        day_check = _chk("Session total", NA, "No running app session for the trades shown.")
    else:
        s = round(sum(r["net_pnl"] or 0 for r in run_rows), 2)
        d = s - realised_now
        txt = f"{len(run_rows)} closed trade(s) of this app run sum to {s:,.2f}; risk book realised today {realised_now:,.2f}"
        if missing:
            txt += f"; {len(missing)} closed in the engine but not in the journal: {', '.join(m[:8] for m in missing)}"
        day_check = _chk("Session total", PASS if abs(d) <= 1.0 and not missing else FAIL, txt, d)
    return {"today": today, "current_run": current_run, "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "trades": trades, "counts": counts, "totals": tot,
            "cost_parts": parts, "days": sorted(days.values(), key=lambda d: d["day"], reverse=True), "session_check": day_check,
            "missing_from_journal": missing, "cost_version": cost_version,
            "broker": {"status": NAPP, "why": "Paper trading only: there are no broker orders or contract notes to match. This is not a successful broker reconciliation."},
            "checks_text": [
                "Quantity: per leg, entry qty - exit qty = open qty; a closed trade has nothing open (saved fills).",
                "Price: per leg from the fills, BUY (exit - entry) x qty, SELL (entry - exit) x qty, summed = saved gross P&L (within Rs 1).",
                "Costs: gross - costs = net; cost parts add up to the total; the cost model re-run on the fills = saved costs (same rate version).",
                "Ledger: net P&L from the fills = journal net P&L (within Rs 1).",
                "Session total: this app run's saved net P&L = the risk book's realised P&L; trades closed in the engine but not saved are listed.",
                "Broker: NOT APPLICABLE, paper trading only."]}


CSV_COLS = ["trade_id", "session", "day", "source", "underlying", "strategy", "entry_ist", "exit_ist", "status", "entry_qty", "exit_qty",
            "open_qty", "entry_value", "exit_value", "gross_pnl", *COST_KEYS, "costs", "net_pnl", "Quantity", "Price", "Costs",
            "Ledger", "Session total", "Broker", "difference", "overall", "reconciled_at", "failure_reason"]


def to_csv(out: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLS, extrasaction="ignore")
    w.writeheader()
    sess = out.get("session_check") or {}
    for r in out["trades"]:
        row = {k: ("" if r.get(k) is None else r.get(k)) for k in CSV_COLS}
        row.update({k: ("" if (r.get("cost_detail") or {}).get(k) is None else r["cost_detail"][k]) for k in COST_KEYS})
        row.update({c["check"]: c["status"] for c in r["checks"]})
        row["Session total"] = sess.get("status", NA) if r.get("run_key") and out.get("current_run") == r.get("run_key") else NA
        row["Broker"] = NAPP
        row["reconciled_at"] = out.get("generated")
        w.writerow(row)
    return buf.getvalue()
