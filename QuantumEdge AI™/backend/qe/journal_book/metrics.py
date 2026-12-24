"""Trade journal analytics (Manoj, 8 Dec 2026): every number on the Executive, Analytics and Trade Review screens.

Inputs are the saved paper trades (store.py), Manoj's manual entries and the ORACLE validation records. Each metric
carries a status so a screen never shows a made-up value:

  OK                    computed from enough real trades / records
  SMALL SAMPLE          computed, but fewer than MIN["reliable"] trades: read as a description, not an edge
  INSUFFICIENT SAMPLE   not shown: fewer than the minimum the metric needs (the minimum is given)
  NOT ENTERED           a manual field Manoj has not filled in yet
  NO SOURCE             the app has no data source for it
  NOT COMPUTED          no model / ground truth exists yet (reason given)

The formulas are listed for the screen in formulas.py; this module implements exactly those.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean, median, pstdev
from typing import Any, Iterable

from .snapshot import NO_SOURCE

IST = timezone(timedelta(hours=5, minutes=30))
MIN = {"reliable": 30, "ratio_days": 20, "calmar_days": 60, "attribution": 30, "forecast": 100, "bucket": 5}
HOURS = [("09:15-10:00", 555, 600), ("10:00-11:00", 600, 660), ("11:00-12:00", 660, 720), ("12:00-13:00", 720, 780),
         ("13:00-14:00", 780, 840), ("14:00-15:30", 840, 931)]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
FAMILIES = ["Trend", "Range", "Volatile", "Reversal", "Breakout", "Choppy", "Unclassified"]
GRADES = ["A+", "A", "B", "C", "D", "F", "Ungraded"]
CONF_BUCKETS = [("90+", 90, 101), ("80-90", 80, 90), ("70-80", 70, 80), ("<70", -1, 70)]
SCORE_BUCKETS = [("85+", 85, 101), ("75-85", 75, 85), ("65-75", 65, 75), ("<65", -1, 65)]


def _r(v: Any, d: int = 2) -> Any:
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(v, d)


def ist(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, IST)


def metric(value: Any, status: str = "OK", n: int | None = None, need: int | None = None, why: str | None = None,
           unit: str | None = None) -> dict[str, Any]:
    return {"value": value, "status": status, "n": n, "need": need, "why": why, "unit": unit}


# ---------------------------------------------------------------- enrichment
def enrich(t: dict[str, Any], ann: dict[str, str] | None) -> dict[str, Any]:
    a = ann or {}
    r = dict(t)
    risk = (t.get("R") or 0) * (t.get("qty") or 0)
    net = t.get("net_pnl")
    r["risk_rupees"] = round(risk, 2) if risk else t.get("risk_rupees")
    r["r_multiple"] = _r(net / risk, 3) if net is not None and risk > 0 else None
    r["win"] = None if net is None else net > 0
    em = t.get("entry_ms") or 0
    dt = ist(em) if em else None
    mins = dt.hour * 60 + dt.minute if dt else None
    r["hour_bucket"] = next((h for h, a0, b0 in HOURS if mins is not None and a0 <= mins < b0), "outside session")
    day = t.get("day") or (dt.date().isoformat() if dt else None)
    r["day"] = day
    dd = date.fromisoformat(day) if day else None
    r["weekday"] = WEEKDAYS[dd.weekday()] if dd else None
    iso = dd.isocalendar() if dd else None
    r["week"] = f"{iso[0]}-W{iso[1]:02d}" if iso else None
    r["month"] = day[:7] if day else None
    kind = t.get("option_kind") or ""
    r["side_kind"] = kind if kind in ("CE", "PE") else ("Multi-leg" if kind else "Unknown")
    r["regime_family"] = t.get("regime_family") or "Unclassified"
    r["grade"] = a.get("grade") or "Ungraded"
    r["setup"] = a.get("setup_tag") or t.get("strategy_name") or t.get("strategy_id") or "Unknown"
    snap = t.get("entry_snapshot") or {}
    o5 = (snap.get("oracle") or {}).get("5M") or {}
    r["forecast_conf"] = o5.get("confidence")
    r["entry_score"] = (snap.get("strategy") or {}).get("score", t.get("score"))
    # execution per unit: realised gross move vs best move seen (MFE)
    qty = t.get("qty") or 0
    gross_pu = (t["gross_pnl"] / qty) if t.get("gross_pnl") is not None and qty else None
    mfe = t.get("mfe")
    r["gross_per_unit"] = _r(gross_pu)
    r["efficiency"] = _r(gross_pu / mfe, 3) if gross_pu is not None and mfe and mfe > 0 else None
    r["potential_pnl"] = _r(mfe * qty) if mfe is not None and qty else None
    r["ann"] = {k: v for k, v in a.items() if v not in (None, "")}
    return r


# ---------------------------------------------------------------- group statistics
def stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    closed = [r for r in rows if r.get("net_pnl") is not None]
    n = len(closed)
    wins = [r["net_pnl"] for r in closed if r["net_pnl"] > 0]
    losses = [r["net_pnl"] for r in closed if r["net_pnl"] <= 0]
    gw, gl = sum(wins), sum(losses)
    rs = [r["r_multiple"] for r in closed if r.get("r_multiple") is not None]
    out: dict[str, Any] = {"n": n, "wins": len(wins), "losses": len(losses), "net": _r(sum(r["net_pnl"] for r in closed)),
                           "gross": _r(sum(r.get("gross_pnl") or 0 for r in closed)), "costs": _r(sum(r.get("costs") or 0 for r in closed)),
                           "gross_win": _r(gw), "gross_loss": _r(gl),
                           "sample": "NONE" if not n else ("OK" if n >= MIN["reliable"] else "SMALL SAMPLE")}
    if not n:
        return out
    wr = len(wins) / n
    aw = gw / len(wins) if wins else 0.0
    al = abs(gl) / len(losses) if losses else 0.0
    out.update(win_rate=_r(100 * wr, 1), avg_win=_r(aw), avg_loss=_r(al),
               profit_factor=_r(gw / abs(gl), 2) if gl < 0 else None,
               pf_note=None if gl < 0 else ("no losing trade yet" if gw > 0 else "no winning or losing trade"),
               expectancy=_r(wr * aw - (1 - wr) * al), expectancy_r=_r(mean(rs), 3) if rs else None,
               avg_r=_r(mean(rs), 3) if rs else None, largest_win=_r(max(wins)) if wins else None,
               largest_loss=_r(min(losses)) if losses else None,
               avg_hold=_r(mean([r["held_min"] for r in closed if r.get("held_min") is not None]), 1)
               if any(r.get("held_min") is not None for r in closed) else None)
    return out


def group(rows: list[dict[str, Any]], key: str, order: list[str] | None = None) -> list[dict[str, Any]]:
    g: dict[str, list] = defaultdict(list)
    for r in rows:
        g[str(r.get(key) if r.get(key) is not None else "Unknown")].append(r)
    keys = [k for k in (order or []) if k in g] + sorted(k for k in g if k not in (order or []))
    return [{"key": k, **stats(g[k])} for k in keys]


def bucketed(rows: list[dict[str, Any]], key: str, buckets: list[tuple[str, float, float]]) -> list[dict[str, Any]]:
    out = []
    for name, lo, hi in buckets:
        sel = [r for r in rows if r.get(key) is not None and lo <= r[key] < hi]
        s = stats(sel)
        if s["n"] and s["n"] < MIN["bucket"]:
            s["sample"] = "SMALL SAMPLE"
        out.append({"key": name, **s})
    missing = sum(1 for r in rows if r.get(key) is None and r.get("net_pnl") is not None)
    if missing:
        out.append({"key": "not recorded", **stats([r for r in rows if r.get(key) is None])})
    return out


# ---------------------------------------------------------------- equity, drawdown, ratios
def equity(rows: list[dict[str, Any]], capital: float) -> dict[str, Any]:
    closed = sorted([r for r in rows if r.get("net_pnl") is not None], key=lambda r: r.get("exit_ms") or r.get("entry_ms") or 0)
    eq, peak, mdd, mdd_pct = capital, capital, 0.0, 0.0
    pts, dds = [], []
    for r in closed:
        eq += r["net_pnl"]
        peak = max(peak, eq)
        dd = eq - peak
        mdd = min(mdd, dd)
        mdd_pct = min(mdd_pct, dd / peak * 100 if peak else 0)
        x = r.get("exit_ms") or r.get("entry_ms")
        pts.append({"x": x, "y": round(eq, 2)})
        dds.append({"x": x, "y": round(dd / peak * 100, 3) if peak else 0})
    cur_dd = (eq - peak) / peak * 100 if peak else 0
    return {"points": pts, "drawdown": dds, "equity": round(eq, 2), "peak": round(peak, 2),
            "max_dd": round(mdd, 2), "max_dd_pct": round(mdd_pct, 3), "current_dd_pct": round(cur_dd, 3),
            "return_pct": round((eq - capital) / capital * 100, 3) if capital else None}


def daily_returns(rows: list[dict[str, Any]], capital: float) -> list[tuple[str, float]]:
    by: dict[str, float] = defaultdict(float)
    for r in rows:
        if r.get("net_pnl") is not None and r.get("day"):
            by[r["day"]] += r["net_pnl"]
    eq, out = capital, []
    for d in sorted(by):
        out.append((d, by[d] / eq if eq else 0.0))
        eq += by[d]
    return out


def ratios(rows: list[dict[str, Any]], capital: float, rf_annual: float = 0.0) -> dict[str, Any]:
    dr = [x for _, x in daily_returns(rows, capital)]
    n = len(dr)
    rf = rf_annual / 252
    out: dict[str, Any] = {}
    if n < MIN["ratio_days"]:
        why = f"needs {MIN['ratio_days']} trading days with closed trades; {n} so far"
        out["sharpe"] = metric(None, "INSUFFICIENT SAMPLE", n, MIN["ratio_days"], why)
        out["sortino"] = metric(None, "INSUFFICIENT SAMPLE", n, MIN["ratio_days"], why)
    else:
        ex = [x - rf for x in dr]
        sd = pstdev(dr)
        dd = math.sqrt(sum(min(x, 0) ** 2 for x in ex) / n)
        out["sharpe"] = metric(_r(mean(ex) / sd * math.sqrt(252), 2) if sd > 0 else None, "OK" if sd > 0 else "NOT COMPUTED", n,
                               why=None if sd > 0 else "daily returns have no variation")
        out["sortino"] = metric(_r(mean(ex) / dd * math.sqrt(252), 2) if dd > 0 else None, "OK" if dd > 0 else "NOT COMPUTED", n,
                                why=None if dd > 0 else "no losing day yet, downside deviation is zero")
    eqd = equity(rows, capital)
    if n < MIN["calmar_days"]:
        out["calmar"] = metric(None, "INSUFFICIENT SAMPLE", n, MIN["calmar_days"],
                               f"needs {MIN['calmar_days']} trading days to annualise; {n} so far")
    elif eqd["max_dd_pct"] >= 0:
        out["calmar"] = metric(None, "NOT COMPUTED", n, why="no drawdown yet")
    else:
        ann = mean(dr) * 252 * 100
        out["calmar"] = metric(_r(ann / abs(eqd["max_dd_pct"]), 2), "OK", n)
    out["days"] = n
    return out


def rolling_sharpe(rows: list[dict[str, Any]], capital: float, windows: Iterable[int] = (30, 60, 120)) -> dict[str, Any]:
    closed = sorted([r for r in rows if r.get("net_pnl") is not None], key=lambda r: r.get("exit_ms") or 0)
    rets = [r["net_pnl"] / capital for r in closed]
    out: dict[str, Any] = {}
    for w in windows:
        if len(rets) < w:
            out[str(w)] = {"status": "INSUFFICIENT SAMPLE", "need": w, "n": len(rets), "points": []}
            continue
        pts = []
        for i in range(w, len(rets) + 1):
            win = rets[i - w:i]
            sd = pstdev(win)
            pts.append({"x": closed[i - 1].get("exit_ms"), "y": round(mean(win) / sd, 3) if sd > 0 else None})
        out[str(w)] = {"status": "OK", "n": len(rets), "points": pts}
    return out


# ---------------------------------------------------------------- matrices and special analyses
def regime_matrix(rows: list[dict[str, Any]]) -> dict[str, Any]:
    setups = sorted({r["setup"] for r in rows if r.get("net_pnl") is not None})
    fams = [f for f in FAMILIES if any(r["regime_family"] == f for r in rows)]
    cells = {}
    for s in setups:
        for f in fams:
            st = stats([r for r in rows if r["setup"] == s and r["regime_family"] == f])
            if st["n"]:
                cells[f"{s}|{f}"] = {k: st.get(k) for k in ("n", "net", "win_rate", "profit_factor", "expectancy_r", "sample")}
    return {"rows": setups, "cols": fams, "cells": cells}


def mfe_mae(rows: list[dict[str, Any]]) -> dict[str, Any]:
    c = [r for r in rows if r.get("net_pnl") is not None and r.get("mfe") is not None]
    if not c:
        return {"n": 0}
    mfe = [r["mfe"] for r in c]
    mae = [r["mae"] for r in c]
    cap = [r for r in c if r.get("gross_per_unit") is not None and r["mfe"] > 0]
    captured = sum(max(r["gross_per_unit"], 0) for r in cap) / sum(r["mfe"] for r in cap) if cap else None
    deep = [r for r in c if r.get("R") and r["mae"] <= -r["R"]]
    early = [r for r in c if r.get("efficiency") is not None and r["efficiency"] < 0.5 and r.get("R") and r["mfe"] >= r["R"]]
    return {"n": len(c), "avg_mfe": _r(mean(mfe)), "avg_mae": _r(mean(mae)), "captured_pct": _r(100 * captured, 1) if captured is not None else None,
            "missed_pct": _r(100 * (1 - captured), 1) if captured is not None else None,
            "avg_efficiency": _r(100 * mean([r["efficiency"] for r in c if r.get("efficiency") is not None]), 1)
            if any(r.get("efficiency") is not None for r in c) else None,
            "mae_beyond_1r": len(deep), "gave_back_after_1r": len(early),
            "points": [{"id": r["trade_id"], "mfe": r["mfe"], "mae": r["mae"], "R": r.get("R"), "net": r["net_pnl"],
                        "eff": r.get("efficiency")} for r in c][-300:],
            "sample": "OK" if len(c) >= MIN["reliable"] else "SMALL SAMPLE"}


def r_distribution(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges = [(-99, -2, "≤ -2R"), (-2, -1, "-2R to -1R"), (-1, -0.25, "-1R to 0"), (-0.25, 0.25, "≈ 0R"),
             (0.25, 1, "0 to 1R"), (1, 2, "1R to 2R"), (2, 3, "2R to 3R"), (3, 99, "≥ 3R")]
    rs = [r["r_multiple"] for r in rows if r.get("r_multiple") is not None]
    return [{"label": lab, "count": sum(1 for x in rs if lo <= x < hi)} for lo, hi, lab in edges]


def _pearson(x: list[float], y: list[float]) -> float | None:
    if len(x) < 3:
        return None
    mx, my = mean(x), mean(y)
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy) if sx > 0 and sy > 0 else None


SIGNAL_LABELS = {
    "sub:regime_suitability": "Regime suitability", "sub:forecast_alignment": "ORACLE forecast alignment",
    "sub:market_structure": "Market structure room", "sub:momentum": "Momentum", "sub:participation": "Participation (OI / volume)",
    "sub:remaining_opportunity": "Remaining opportunity", "sub:option_suitability": "Option suitability",
    "sub:execution_feasibility": "Execution feasibility", "sub:net_risk_reward": "Net risk : reward",
    "feat:pcr_oi": "PCR (OI) evidence", "feat:vwap_position": "VWAP position", "feat:futures_buildup": "OI build-up",
    "feat:adx_di": "ADX / DI trend", "feat:rsi": "RSI", "feat:macd_hist": "MACD histogram", "feat:iv_change": "IV change",
    "feat:rvol_direction": "Relative volume", "feat:ema_alignment": "EMA alignment", "feat:supertrend": "Supertrend",
    "mkt:regime_confidence": "Regime confidence", "mkt:oracle_5m_conf": "ORACLE 5M confidence", "mkt:score": "Strategy score",
}


def signal_vector(r: dict[str, Any]) -> dict[str, float]:
    s = r.get("entry_snapshot") or {}
    d = 1 if (r.get("direction") or 0) >= 0 else -1
    v: dict[str, float] = {}
    for k, x in ((s.get("strategy") or {}).get("sub_scores") or {}).items():
        if isinstance(x, (int, float)):
            v[f"sub:{k}"] = float(x)
    for k, x in (s.get("features") or {}).items():
        if isinstance(x, (int, float)):
            v[f"feat:{k}"] = float(x) * d          # evidence signed in the trade's direction
    rc = (s.get("regime") or {}).get("confidence")
    if isinstance(rc, (int, float)):
        v["mkt:regime_confidence"] = float(rc)
    if isinstance(r.get("forecast_conf"), (int, float)):
        v["mkt:oracle_5m_conf"] = float(r["forecast_conf"])
    if isinstance(r.get("entry_score"), (int, float)):
        v["mkt:score"] = float(r["entry_score"])
    return v


def attribution(rows: list[dict[str, Any]]) -> dict[str, Any]:
    c = [r for r in rows if r.get("r_multiple") is not None and r.get("entry_snapshot")]
    n = len(c)
    vecs = [signal_vector(r) for r in c]
    keys = sorted({k for v in vecs for k in v})
    out = {"n": n, "need": MIN["attribution"], "signals": [], "method": "association, not causation"}
    if n < MIN["attribution"]:
        out["status"] = "INSUFFICIENT SAMPLE"
        out["why"] = f"needs {MIN['attribution']} closed trades with an entry snapshot; {n} so far"
        out["signals"] = [{"key": k, "label": SIGNAL_LABELS.get(k, k.split(":", 1)[1].replace("_", " ")),
                           "n": sum(1 for v in vecs if k in v)} for k in keys]
        return out
    res = []
    for k in keys:
        pairs = [(v[k], r) for v, r in zip(vecs, c) if k in v]
        if len(pairs) < MIN["attribution"]:
            res.append({"key": k, "label": SIGNAL_LABELS.get(k, k), "n": len(pairs), "status": "INSUFFICIENT SAMPLE"})
            continue
        xs = [p[0] for p in pairs]
        ys = [p[1]["r_multiple"] for p in pairs]
        med = median(xs)
        hi = [p[1] for p in pairs if p[0] > med]
        lo = [p[1] for p in pairs if p[0] <= med]
        w = [p[0] for p in pairs if p[1]["net_pnl"] > 0]
        lz = [p[0] for p in pairs if p[1]["net_pnl"] <= 0]
        res.append({"key": k, "label": SIGNAL_LABELS.get(k, k.split(":", 1)[1].replace("_", " ")), "n": len(pairs), "status": "OK",
                    "corr_r": _r(_pearson(xs, ys), 3), "mean_winners": _r(mean(w), 3) if w else None,
                    "mean_losers": _r(mean(lz), 3) if lz else None,
                    "wr_high": _r(100 * sum(1 for r in hi if r["net_pnl"] > 0) / len(hi), 1) if hi else None,
                    "wr_low": _r(100 * sum(1 for r in lo if r["net_pnl"] > 0) / len(lo), 1) if lo else None})
    pos = sum(max(x.get("corr_r") or 0, 0) for x in res)
    for x in res:
        x["contribution_pct"] = _r(100 * max(x.get("corr_r") or 0, 0) / pos, 1) if pos > 0 and x.get("status") == "OK" else None
    res.sort(key=lambda x: -(x.get("corr_r") or -9))
    out.update(status="OK", signals=res)
    return out


def execution_quality(rows: list[dict[str, Any]]) -> dict[str, Any]:
    c = [r for r in rows if r.get("net_pnl") is not None]

    def avg(key: str, f=lambda x: x) -> Any:
        xs = [f(r[key]) for r in c if r.get(key) is not None]
        return _r(mean(xs), 2) if xs else None
    spreads = [((r.get("entry_snapshot") or {}).get("spread_at_decision") or {}).get("abs") for r in c]
    spreads = [s / 2 for s in spreads if s is not None]
    fe = [r["qty"] / r["ordered_qty"] for r in c if r.get("ordered_qty") and r.get("qty") is not None]
    gross = sum(abs(r.get("gross_pnl") or 0) for r in c)
    costs = sum(r.get("costs") or 0 for r in c)
    return {"n": len(c), "avg_slippage": avg("entry_slippage"), "avg_entry_delay_s": avg("entry_delay_s"),
            "avg_exit_delay_s": avg("exit_delay_s"), "avg_half_spread": _r(mean(spreads), 2) if spreads else None,
            "fill_efficiency_pct": _r(100 * mean(fe), 1) if fe else None, "avg_costs": _r(costs / len(c), 2) if c else None,
            "cost_share_pct": _r(100 * costs / gross, 1) if gross else None,
            "exit_reasons": group(c, "exit_reason")}


def psychology(rows: list[dict[str, Any]], daily: dict[str, dict[str, str]], days: set[str] | None = None) -> dict[str, Any]:
    c = [r for r in rows if r.get("net_pnl") is not None]
    ann = [r for r in c if r.get("ann")]
    yn = lambda r, k: r["ann"].get(k) == "Y"
    answered = lambda k: [r for r in ann if r["ann"].get(k) in ("Y", "N")]
    viol = sum(1 for r in ann if yn(r, "rule_violation"))
    fomo = sum(1 for r in ann if yn(r, "fomo"))
    rev = sum(1 for r in ann if yn(r, "revenge"))
    imp = sum(1 for r in ann if yn(r, "impulsive"))
    fp = answered("followed_plan")
    by_day: dict[str, dict[str, int]] = defaultdict(lambda: {"v": 0, "f": 0, "r": 0, "n": 0})
    for r in ann:
        b = by_day[r["day"]]
        b["n"] += 1
        b["v"] += yn(r, "rule_violation")
        b["f"] += yn(r, "fomo")
        b["r"] += yn(r, "revenge")
    disc_day = {d: max(0, 100 - 5 * b["v"] - 5 * b["f"] - 10 * b["r"]) for d, b in by_day.items()}
    dsel = {d: v for d, v in daily.items() if days is None or d in days}

    def dscore(k: str) -> Any:
        xs = [int(v[k]) for v in dsel.values() if str(v.get(k) or "").isdigit()]
        return _r(mean(xs), 1) if xs else None
    stab = []
    for v in dsel.values():
        try:
            s, f, st = int(v["sleep"]), int(v["focus"]), int(v["stress"])
            stab.append((s / 5 + f / 5 + (6 - st) / 5) / 3 * 100)
        except (KeyError, ValueError, TypeError):
            continue
    with_plan = stats([r for r in fp if yn(r, "followed_plan")])
    off_plan = stats([r for r in fp if not yn(r, "followed_plan")])
    return {"trades": len(c), "annotated": len(ann),
            "status": "NOT ENTERED" if not ann and not dsel else "OK",
            "rule_violations": viol, "fomo": fomo, "revenge": rev, "impulsive": imp,
            "discipline": _r(mean(disc_day.values()), 1) if disc_day else None, "discipline_by_day": disc_day,
            "rule_adherence": _r(100 * sum(1 for r in fp if yn(r, "followed_plan")) / len(fp), 1) if fp else None,
            "sleep": dscore("sleep"), "stress": dscore("stress"), "focus": dscore("focus"),
            "emotional_stability": _r(mean(stab), 1) if stab else None,
            "confidence": _r(mean([int(r["ann"]["confidence"]) for r in ann if str(r["ann"].get("confidence") or "").isdigit()]), 1)
            if any(str(r["ann"].get("confidence") or "").isdigit() for r in ann) else None,
            "followed_plan": with_plan, "off_plan": off_plan,
            "by_emotion": group([dict(r, emo=r["ann"].get("emotional_state") or "not entered") for r in c], "emo")}


def risk_engine(today_rows: list[dict[str, Any]], week_rows: list[dict[str, Any]], open_rows: list[dict[str, Any]],
                rcfg: dict[str, Any]) -> dict[str, Any]:
    cap = float(rcfg.get("paper_capital") or 0)
    dl = cap * float(rcfg.get("daily_loss_limit_pct") or 0) / 100
    wl = cap * float(rcfg.get("weekly_loss_limit_pct") or 0) / 100
    net_today = sum(r["net_pnl"] for r in today_rows if r.get("net_pnl") is not None)
    open_pnl = sum(r.get("open_pnl") or 0 for r in open_rows)
    loss_today = max(0.0, -(net_today + min(open_pnl, 0)))
    net_week = sum(r["net_pnl"] for r in week_rows if r.get("net_pnl") is not None)
    open_risk = sum((r.get("R") or 0) * (r.get("qty") or 0) for r in open_rows)
    streak = 0
    for r in sorted([r for r in today_rows if r.get("net_pnl") is not None], key=lambda r: r.get("exit_ms") or 0, reverse=True):
        if r["net_pnl"] <= 0:
            streak += 1
        else:
            break
    return {"capital": cap, "daily_limit": round(dl, 2), "loss_today": round(loss_today, 2), "net_today": round(net_today, 2),
            "open_pnl": round(open_pnl, 2),
            "used_pct": _r(100 * loss_today / dl, 1) if dl else None, "remaining": round(max(dl - loss_today, 0), 2),
            "weekly_limit": round(wl, 2), "net_week": round(net_week, 2),
            "weekly_used_pct": _r(100 * max(0, -net_week) / wl, 1) if wl else None,
            "open_trades": len(open_rows), "open_risk": round(open_risk, 2),
            "heat_pct": _r(100 * open_risk / cap, 2) if cap else None,
            "consecutive_losses": streak, "cooldown_after": rcfg.get("consecutive_losses_cooldown"),
            "max_concurrent": rcfg.get("max_concurrent_positions")}


# ---------------------------------------------------------------- ORACLE forecast validation
def forecast_analysis(recs: list[dict[str, Any]], today: str | None) -> dict[str, Any]:
    from ..p06_oracle.validation import CLASSES, metrics as ofv_metrics
    out: dict[str, Any] = {"engines": {}, "need": MIN["forecast"], "today": [], "classes": list(CLASSES)}
    for eng in ("1M", "3M", "5M", "15M"):
        rs = [r for r in recs if r.get("engine") == eng]
        if eng == "3M" and not rs:
            out["engines"][eng] = {"status": "NOT COMPUTED", "why": "No 3M forecasts saved yet: the 3M engine was added to ORACLE validation on 11 Dec 2026 and its first forecasts appear from the next session the app runs", "n": 0}
            continue
        m = ofv_metrics(rs)
        nv = m.get("validated", 0)
        e: dict[str, Any] = {"n": nv, "issued": m.get("count", 0), "pending": m.get("pending", 0)}
        today_v = [r for r in rs if r.get("trading_date") == today and r.get("status") == "VALIDATED"]
        e["today_n"] = len(today_v)
        e["today_accuracy"] = _r(100 * sum(r["predicted_direction"] == r["actual_direction"] for r in today_v) / len(today_v), 1) if today_v else None
        if nv < MIN["forecast"]:
            e.update(status="INSUFFICIENT SAMPLE", why=f"needs {MIN['forecast']} validated forecasts; {nv} so far")
            e["accuracy_descriptive"] = _r(100 * m["directional_accuracy"], 1) if m.get("directional_accuracy") is not None else None
        else:
            pc = m.get("per_class") or {}
            f1s = [v["f1"] for v in pc.values() if v.get("f1") is not None]
            ps = [v["precision"] for v in pc.values() if v.get("precision") is not None]
            rc = [v["recall"] for v in pc.values() if v.get("recall") is not None]
            e.update(status="OK", accuracy=_r(100 * m["directional_accuracy"], 1),
                     baseline=_r(100 * m["baseline_accuracy"], 1), precision=_r(100 * mean(ps), 1) if ps else None,
                     recall=_r(100 * mean(rc), 1) if rc else None, f1=_r(100 * mean(f1s), 1) if f1s else None,
                     brier=_r(m.get("brier"), 3), per_class=pc)
        # stability: share of consecutive forecasts (same index, same day) that did NOT change direction
        seqs: dict[tuple, list] = defaultdict(list)
        for r in sorted(rs, key=lambda r: r.get("created_ms") or 0):
            seqs[(r.get("instrument"), r.get("trading_date"))].append(r.get("predicted_direction"))
        ch = tot = 0
        for s in seqs.values():
            ch += sum(1 for a, b in zip(s, s[1:]) if a != b)
            tot += max(len(s) - 1, 0)
        e["stability"] = _r(100 * (1 - ch / tot), 1) if tot else None
        out["engines"][eng] = e
    tv = sorted([r for r in recs if r.get("trading_date") == today and r.get("status") == "VALIDATED"],
                key=lambda r: r.get("created_ms") or 0)
    out["today"] = [{"t": r.get("created_ms"), "engine": r.get("engine"), "index": r.get("instrument"),
                     "forecast": r.get("predicted_direction"), "actual": r.get("actual_direction"),
                     "ok": r.get("predicted_direction") == r.get("actual_direction"), "conf": r.get("confidence"),
                     "error": r.get("error")} for r in tv][-60:]
    misses = [x for x in out["today"] if not x["ok"]]
    out["failures_today"] = len(misses)
    big = max(misses, key=lambda x: abs(x.get("error") or 0), default=None)
    out["largest_error"] = big
    out["regime_accuracy"] = {"status": "NOT COMPUTED",
                              "why": "no after-the-fact regime labels exist yet to score the regime engine against"}
    return out


# ---------------------------------------------------------------- per-trade review (rule based)
def review(r: dict[str, Any], rcfg_contract: dict[str, Any] | None = None) -> dict[str, Any]:
    s = r.get("entry_snapshot") or {}
    strengths, weaknesses = [], []
    d = 1 if (r.get("direction") or 0) >= 0 else -1
    reg = s.get("regime") or {}
    if reg.get("direction") in (1, -1):
        (strengths if reg["direction"] == d else weaknesses).append(
            f"{'Traded with' if reg['direction'] == d else 'Traded against'} the regime ({reg.get('name')}, confidence {reg.get('confidence')})")
    fa = ((s.get("strategy") or {}).get("sub_scores") or {}).get("forecast_alignment")
    if fa is not None:
        (strengths if fa >= 0.6 else weaknesses).append(f"ORACLE forecast alignment {fa:.2f} at entry")
    ck = s.get("checklist") or []
    passed = [c for c in ck if c.get("pass") is True]
    failed = [c for c in ck if c.get("pass") is False]
    if ck:
        if passed:
            strengths.append("Checklist met: " + ", ".join(c["label"].lower() for c in passed))
        if failed:
            weaknesses.append("Checklist missed: " + ", ".join(c["label"].lower() for c in failed))
    eff = r.get("efficiency")
    R = r.get("R") or 0
    if r.get("r_multiple") is not None and r["r_multiple"] >= 2:
        strengths.append(f"Paid {r['r_multiple']:.1f}R after costs")
    if eff is not None and R and r.get("mfe", 0) >= R and eff < 0.5:
        weaknesses.append(f"Kept only {100 * eff:.0f}% of the best move (+{r['mfe']:.2f} per unit, ≥ 1R): profit given back or booked early")
    elif eff is not None and eff >= 0.7:
        strengths.append(f"Captured {100 * eff:.0f}% of the best move")
    if R and r.get("mae") is not None and r["mae"] <= -R:
        weaknesses.append(f"Went {abs(r['mae']):.2f} per unit against the entry, beyond 1R ({R:.2f})")
    if r.get("gross_pnl") and r.get("costs") and r["gross_pnl"] > 0 and r["costs"] / r["gross_pnl"] > 0.3:
        weaknesses.append(f"Costs took {100 * r['costs'] / r['gross_pnl']:.0f}% of the gross profit")
    a = r.get("ann") or {}
    for k, txt in (("revenge", "Marked as a revenge trade"), ("fomo", "Marked as FOMO"), ("rule_violation", "Rule violation marked"),
                   ("impulsive", "Marked impulsive")):
        if a.get(k) == "Y":
            weaknesses.append(txt)
    if a.get("followed_plan") == "Y":
        strengths.append("Followed the plan (your entry)")
    # quality scores (v1 heuristics, uncalibrated)
    sc = (s.get("strategy") or {}).get("score")
    sig_q = sc / 100 if isinstance(sc, (int, float)) else None
    sp = (s.get("spread_at_decision") or {}).get("pct")
    mx = (rcfg_contract or {}).get("max_spread_pct") or 1.0
    spr_q = max(0.0, 1 - sp / mx) if isinstance(sp, (int, float)) else None
    slip = r.get("entry_slippage")
    tim_q = max(0.0, 1 - abs(slip) / R) if slip is not None and R else None
    parts = [x for x in (sig_q, tim_q, spr_q) if x is not None]
    entry_q = mean(parts) if parts else None
    exit_q = max(0.0, min(1.0, eff)) if eff is not None else None
    mgmt_q = max(0.0, 1 - abs(min(r.get("mae") or 0, 0)) / R) if R else None
    ex = [x for x in (entry_q, exit_q, mgmt_q) if x is not None]
    pot, act = r.get("potential_pnl"), r.get("gross_pnl")
    return {"strengths": strengths, "weaknesses": weaknesses, "label": "RULE-BASED REVIEW (not an AI model)",
            "entry_quality": _r(100 * entry_q, 0) if entry_q is not None else None,
            "entry_parts": {"signal": _r(sig_q, 3), "timing": _r(tim_q, 3), "spread": _r(spr_q, 3)},
            "exit_quality": _r(100 * exit_q, 0) if exit_q is not None else None,
            "management": _r(100 * mgmt_q, 0) if mgmt_q is not None else None,
            "execution_score": _r(100 * mean(ex), 0) if ex else None,
            "potential": pot, "actual": act,
            "improvement_pct": _r(100 * (pot - act) / act, 0) if pot is not None and act and act > 0 and pot > act else None}


# ---------------------------------------------------------------- top-level summary
def period_filter(rows: list[dict[str, Any]], period: str, today: str) -> list[dict[str, Any]]:
    if period == "all":
        return rows
    td = date.fromisoformat(today)
    if period == "today":
        return [r for r in rows if r.get("day") == today]
    if period == "week":
        start = td - timedelta(days=td.weekday())
        return [r for r in rows if r.get("day") and date.fromisoformat(r["day"]) >= start]
    if period == "month":
        return [r for r in rows if (r.get("day") or "")[:7] == today[:7]]
    if period == "30d":
        return [r for r in rows if r.get("day") and date.fromisoformat(r["day"]) > td - timedelta(days=30)]
    return rows


def summary_table(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    return sorted(group(rows, key), key=lambda x: x["key"], reverse=True)


def no_source() -> dict[str, str]:
    return dict(NO_SOURCE)
