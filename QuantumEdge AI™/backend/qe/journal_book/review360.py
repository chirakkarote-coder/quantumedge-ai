"""360-degree trade review (Manoj, 9 Dec 2026: "a complete log of each trade that helps to analyse the trade
from all 360 degree aspects").

Built only from what the journal already saved for each trade (the trade record, its entry snapshot, its 10-second
marks and its ratchet steps). Nothing is estimated or invented: a value the trade did not record stays None.
The diagnosis tags are RULE-BASED (fixed thresholds listed in TAGS), not AI and not a model. Display / research
only: nothing here changes a trading decision.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))
REVIEW_VERSION = "review360-1.0"

# Rule-based diagnosis tags: (key, plain-language meaning, which way it points).
TAGS: dict[str, tuple[str, str]] = {
    "COSTS_HEAVY": ("Round-trip charges were more than 15% of the money at risk: a small win is eaten by costs.", "bad"),
    "TIGHT_STOP": ("Stop was less than 5% of the option premium away: ordinary 10-second noise can hit it.", "bad"),
    "CHOPPY_REGIME": ("Entered in a Choppy / Whipsaw regime (or whipsaw behaviour).", "bad"),
    "OPTIONS_UNSUITABLE": ("The regime marked options as UNSUITABLE (thin liquidity).", "bad"),
    "LOW_PARTICIPATION": ("Relative volume below 0.6: few participants behind the move.", "bad"),
    "WEAK_TREND": ("ADX below 15: no trend for a momentum or continuation trade.", "bad"),
    "MOMENTUM_WEAKENING": ("The regime's momentum dimension read WEAKENING at entry.", "bad"),
    "AGAINST_ORACLE": ("Most ORACLE horizons pointed the other way.", "bad"),
    "CHECKS_FAILED_2PLUS": ("Two or more entry-checklist items failed.", "bad"),
    "AGAINST_TREND_CHECK": ("The checklist's trend-alignment item failed.", "bad"),
    "QUICK_RE_ENTRY": ("Same underlying and direction entered within 10 minutes of the previous trade.", "bad"),
    "IMMEDIATE_ADVERSE": ("A loser that never got even 0.25R in its favour: the entry timing was wrong.", "bad"),
    "STOP_SLIPPED": ("The loss went past -1.1R: the exit filled beyond the stop.", "bad"),
    "WINNER_CUT_EARLY": ("A winner that reached 1R or more in its favour but kept less than half of that peak.", "bad"),
    "TARGET_REACHED": ("The option reached its target value.", "good"),
    "RAN_TO_PROFIT": ("Closed with a net profit of at least 0.5R.", "good"),
}


def _n(v: Any) -> float | None:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _r(v: float | None, k: int = 2) -> float | None:
    return None if v is None else round(v, k)


def _ist(ms: Any) -> str | None:
    m = _n(ms)
    return datetime.fromtimestamp(m / 1000, IST).strftime("%H:%M:%S") if m else None


def _path(t: dict[str, Any]) -> dict[str, Any]:
    """MFE / MAE timing from the 10-second marks (option value per unit, buyer's view)."""
    marks = [m for m in (t.get("marks") or []) if _n(m.get("value")) is not None and _n(m.get("t"))]
    e = _n(t.get("entry_value"))
    t0 = _n(t.get("entry_ms"))
    out: dict[str, Any] = {"marks": len(marks)}
    if not marks or e is None or t0 is None:
        return out
    best = max(marks, key=lambda m: float(m["value"]))
    worst = min(marks, key=lambda m: float(m["value"]))
    out.update(min_to_mfe=_r((float(best["t"]) - t0) / 60000, 1), min_to_mae=_r((float(worst["t"]) - t0) / 60000, 1))
    first = marks[: max(1, min(6, len(marks)))]  # first minute
    out["first_min_change"] = _r(float(first[-1]["value"]) - e)
    return out


def review_trade(t: dict[str, Any], prev_same_dir_ms: float | None = None) -> dict[str, Any]:
    """One trade, every angle. `prev_same_dir_ms`: entry time of the previous trade on the same underlying and
    direction (for the quick re-entry tag), when known."""
    s = t.get("entry_snapshot") or {}
    rg, mk = s.get("regime") or {}, s.get("market") or {}
    dims = rg.get("dimensions") or {}
    leg = (s.get("legs") or [{}])[0] if s.get("legs") else {}
    d = int(t.get("direction") or s.get("direction") or 0)
    qty = _n(t.get("qty")) or 0
    entry, R = _n(t.get("entry_value")), _n(t.get("R"))
    risk = _n(t.get("risk_rupees"))
    costs, gross, net = _n(t.get("costs")), _n(t.get("gross_pnl")), _n(t.get("net_pnl"))
    mfe, mae = _n(t.get("mfe")), _n(t.get("mae"))
    tgt, stop = _n(t.get("target")), _n(t.get("initial_stop"))
    delta = _n(leg.get("delta"))
    lot = _n(leg.get("lot_size"))
    closed = t.get("status") == "CLOSED" and net is not None

    # plan
    r_pct_prem = 100 * R / entry if R and entry else None
    r_spot = R / abs(delta) if R and delta else None
    planned_rr = (tgt - entry) / R if tgt is not None and entry is not None and R else None
    cost_unit = costs / qty if costs is not None and qty else None
    cost_pct_risk = 100 * costs / risk if costs is not None and risk else None
    # outcome
    gross_unit = gross / qty if gross is not None and qty else None
    net_r = net / risk if net is not None and risk else _n(t.get("r_multiple"))
    mfe_r = mfe / R if mfe is not None and R else None
    # share of the peak favourable move that was kept (winners and flat trades that got at least 0.25R in favour)
    capture = gross_unit / mfe if gross_unit is not None and gross_unit >= 0 and mfe and mfe_r is not None and mfe_r >= 0.25 else None
    giveback = (mfe - gross_unit) if mfe is not None and gross_unit is not None else None
    mae_r = mae / R if mae is not None and R else None

    # checklist and ORACLE
    checks = s.get("checklist") or []
    failed = [c.get("label") or c.get("key") for c in checks if c.get("pass") is False]
    ora = s.get("oracle") or {}
    want = "UP" if d > 0 else "DOWN"
    o_with = sum(1 for v in ora.values() if (v or {}).get("direction") == want)
    o_against = sum(1 for v in ora.values() if (v or {}).get("direction") in ("UP", "DOWN") and (v or {}).get("direction") != want)
    fams = {k: v for k, v in (s.get("families") or {}).items() if v is not None}
    fam_with = sorted([k for k, v in fams.items() if v * d > 0.5])
    fam_against = sorted([k for k, v in fams.items() if v * d < -0.5])

    # expiry
    exp = leg.get("expiry")
    dte = None
    try:
        if exp and t.get("day"):
            dte = (datetime.fromisoformat(exp).date() - datetime.fromisoformat(t["day"]).date()).days
    except ValueError:
        dte = None
    ent_ms = _n(t.get("entry_ms"))
    mins_open = None
    if ent_ms:
        dt = datetime.fromtimestamp(ent_ms / 1000, IST)
        mins_open = (dt.hour * 60 + dt.minute) - (9 * 60 + 15)

    tags: list[str] = []
    if cost_pct_risk is not None and cost_pct_risk > 15:
        tags.append("COSTS_HEAVY")
    if r_pct_prem is not None and r_pct_prem < 5:
        tags.append("TIGHT_STOP")
    if rg.get("code") == 20 or dims.get("behaviour") == "WHIPSAW":
        tags.append("CHOPPY_REGIME")
    if dims.get("options_suitability") == "UNSUITABLE":
        tags.append("OPTIONS_UNSUITABLE")
    if _n(mk.get("rvol")) is not None and _n(mk.get("rvol")) < 0.6:
        tags.append("LOW_PARTICIPATION")
    if _n(mk.get("adx")) is not None and _n(mk.get("adx")) < 15:
        tags.append("WEAK_TREND")
    if dims.get("momentum") == "WEAKENING":
        tags.append("MOMENTUM_WEAKENING")
    if o_against > o_with:
        tags.append("AGAINST_ORACLE")
    if len(failed) >= 2:
        tags.append("CHECKS_FAILED_2PLUS")
    if any(c.get("key") == "trend" and c.get("pass") is False for c in checks):
        tags.append("AGAINST_TREND_CHECK")
    if prev_same_dir_ms and ent_ms and 0 <= ent_ms - prev_same_dir_ms <= 10 * 60_000:
        tags.append("QUICK_RE_ENTRY")
    if closed and net < 0 and mfe_r is not None and mfe_r < 0.25:
        tags.append("IMMEDIATE_ADVERSE")
    if closed and net_r is not None and net_r < -1.1:
        tags.append("STOP_SLIPPED")
    if closed and net > 0 and mfe_r is not None and mfe_r >= 1 and capture is not None and capture < 0.5:
        tags.append("WINNER_CUT_EARLY")
    if tgt is not None and mfe is not None and entry is not None and entry + mfe >= tgt:
        tags.append("TARGET_REACHED")
    if closed and net_r is not None and net_r >= 0.5:
        tags.append("RAN_TO_PROFIT")

    result = "OPEN" if not closed else ("WIN" if net > 0 else "LOSS" if net < 0 else "FLAT")
    bad = [k for k in tags if TAGS[k][1] == "bad"]
    verdict = _verdict(result, net, net_r, t.get("exit_reason"), bad, cost_pct_risk, mfe_r, capture)

    return {
        "version": REVIEW_VERSION, "rule_based": True,
        "id": {"trade_id": t.get("trade_id"), "day": t.get("day"), "source": t.get("source"), "status": t.get("status"),
               "underlying": t.get("underlying"), "strategy_id": t.get("strategy_id"), "strategy_name": t.get("strategy_name"),
               "engine": t.get("engine_id"), "entry_path": t.get("entry_trigger"), "structure": t.get("structure"),
               "direction": "BULLISH" if d > 0 else "BEARISH" if d < 0 else None, "legs": t.get("legs"),
               "qty": t.get("qty"), "lots": int(qty / lot) if qty and lot else None, "validation": t.get("validation"),
               "provenance": t.get("provenance")},
        "timing": {"entry": _ist(t.get("entry_ms")), "exit": _ist(t.get("exit_ms")), "held_min": _n(t.get("held_min")),
                   "minutes_after_open": mins_open, "decision_to_fill_s": _n(t.get("entry_delay_s")),
                   "exit_delay_s": _n(t.get("exit_delay_s")), "expiry": exp, "days_to_expiry": dte,
                   "expiry_day": dte == 0 if dte is not None else None},
        "market": {k: mk.get(k) for k in ("spot", "vwap", "pcr", "max_pain", "atm_iv", "adx", "rvol", "chop", "buildup",
                                          "liquidity", "structure_trend", "atr_pct_percentile")} |
                  {"spot_vs_vwap": _r(_n(mk.get("spot")) - _n(mk.get("vwap"))) if _n(mk.get("spot")) is not None and _n(mk.get("vwap")) is not None else None,
                   "iv_rank": (s.get("iv_rank") or {}).get("status"), "no_source": sorted((s.get("no_source") or {}).keys())},
        "regime": {"name": rg.get("name"), "code": rg.get("code"), "family": rg.get("family"), "status": rg.get("status"),
                   "confidence": rg.get("confidence"), "band": rg.get("band"), "composite_D": rg.get("composite_D"),
                   "dimensions": dims},
        "signal": {"score": t.get("score"), "families": fams, "families_with_trade": fam_with,
                   "families_against_trade": fam_against, "sub_scores": (s.get("strategy") or {}).get("sub_scores") or {},
                   "oracle": {h: {"direction": (v or {}).get("direction"), "p_max": (v or {}).get("p_max")} for h, v in ora.items()},
                   "oracle_with": o_with, "oracle_against": o_against,
                   "checks_passed": sum(1 for c in checks if c.get("pass") is True), "checks_total": len(checks),
                   "checks_failed": failed},
        "option": {"instrument": leg.get("instrument_id"), "strike": leg.get("strike"), "premium": entry,
                   "delta": delta, "gamma": leg.get("gamma"), "theta": leg.get("theta"), "vega": leg.get("vega"),
                   "iv": leg.get("iv"), "oi": leg.get("oi"), "volume": leg.get("volume"),
                   "spread_abs": (s.get("spread_at_decision") or {}).get("abs"),
                   "spread_pct": (s.get("spread_at_decision") or {}).get("pct"), "slippage": _n(t.get("entry_slippage"))},
        "plan": {"entry": entry, "initial_stop": stop, "target": tgt, "R_points": R, "R_pct_of_premium": _r(r_pct_prem, 1),
                 "R_in_index_points": _r(r_spot, 1), "planned_reward_to_risk": _r(planned_rr), "risk_rupees": risk,
                 "costs_rupees": costs, "costs_per_unit": _r(cost_unit), "costs_pct_of_risk": _r(cost_pct_risk, 1),
                 "breakeven_move_R": _r(cost_unit / R if cost_unit is not None and R else None)},
        "path": {"mfe_points": mfe, "mae_points": mae, "mfe_R": _r(mfe_r), "mae_R": _r(mae_r),
                 "ratchet_steps": len(t.get("ratchet_steps") or []), "ratchet_final": t.get("ratchet_final"),
                 "final_stop": _n(t.get("final_stop"))} | _path(t),
        "outcome": {"result": result, "exit_reason": t.get("exit_reason"), "exit_value": _n(t.get("exit_value")),
                    "gross_pnl": gross, "costs": costs, "net_pnl": net, "net_R": _r(net_r),
                    "costs_pct_of_gross": _r(100 * costs / abs(gross), 1) if costs is not None and gross else None,
                    "capture_of_peak": _r(capture), "giveback_points": _r(giveback)},
        "tags": tags, "tag_text": {k: TAGS[k][0] for k in tags}, "verdict": verdict,
    }


def _verdict(result: str, net: float | None, net_r: float | None, exit_reason: Any, bad: list[str],
             cost_pct: float | None, mfe_r: float | None, capture: float | None) -> str:
    if result == "OPEN":
        return "Still open."
    parts = [f"{result} {net:+,.0f} ({net_r:+.2f}R)" if net is not None and net_r is not None else result,
             f"exit {str(exit_reason or '').replace('EXIT_', '').replace('_', ' ').lower()}"]
    if result == "LOSS":
        if "IMMEDIATE_ADVERSE" in bad:
            parts.append("went against the trade at once")
        why = [k for k in ("CHOPPY_REGIME", "OPTIONS_UNSUITABLE", "WEAK_TREND", "LOW_PARTICIPATION", "TIGHT_STOP",
                           "QUICK_RE_ENTRY", "AGAINST_ORACLE", "COSTS_HEAVY") if k in bad]
        if why:
            parts.append("warning signs at entry: " + ", ".join(w.replace("_", " ").lower() for w in why))
    else:
        if "WINNER_CUT_EARLY" in bad and mfe_r is not None and capture is not None:
            parts.append(f"peaked at {mfe_r:.1f}R but kept {capture:.0%} of it")
        if cost_pct is not None and cost_pct > 15:
            parts.append(f"charges were {cost_pct:.0f}% of the risk")
    return "; ".join(parts) + "."


def review_all(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(rows, key=lambda r: _n(r.get("entry_ms")) or 0)
    last: dict[tuple, float] = {}
    out = []
    for t in rows:
        k = (t.get("source"), t.get("day"), t.get("underlying"), int(t.get("direction") or 0))
        out.append(review_trade(t, last.get(k)))
        if _n(t.get("entry_ms")):
            last[k] = float(t["entry_ms"])
    return {"version": REVIEW_VERSION, "trades": out, "summary": summary(out),
            "tags": {k: {"text": v[0], "kind": v[1]} for k, v in TAGS.items()}}


def summary(rev: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in rev if r["outcome"]["result"] in ("WIN", "LOSS", "FLAT")]
    wins = [r for r in done if r["outcome"]["result"] == "WIN"]
    losses = [r for r in done if r["outcome"]["result"] == "LOSS"]
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    aw = avg([r["outcome"]["net_pnl"] for r in wins])
    al = avg([r["outcome"]["net_pnl"] for r in losses])
    awr = avg([r["outcome"]["net_R"] for r in wins if r["outcome"]["net_R"] is not None])
    alr = avg([r["outcome"]["net_R"] for r in losses if r["outcome"]["net_R"] is not None])
    payoff = round(aw / abs(al), 2) if aw and al else None
    tag_w: dict[str, int] = {}
    tag_l: dict[str, int] = {}
    for r in wins:
        for k in r["tags"]:
            tag_w[k] = tag_w.get(k, 0) + 1
    for r in losses:
        for k in r["tags"]:
            tag_l[k] = tag_l.get(k, 0) + 1
    n = len(done)
    return {
        "closed": n, "wins": len(wins), "losses": len(losses),
        "win_rate": round(len(wins) / n, 3) if n else None,
        "net_total": round(sum(r["outcome"]["net_pnl"] for r in done), 2) if done else 0,
        "gross_total": round(sum(r["outcome"]["gross_pnl"] or 0 for r in done), 2),
        "costs_total": round(sum(r["outcome"]["costs"] or 0 for r in done), 2),
        "avg_win": aw, "avg_loss": al, "avg_win_R": awr, "avg_loss_R": alr, "payoff_ratio": payoff,
        "breakeven_win_rate": round(1 / (1 + payoff), 3) if payoff else None,
        "tags_in_wins": tag_w, "tags_in_losses": tag_l,
        "sample": "SMALL SAMPLE" if n < 30 else "OK",
    }


CSV_COLS = [
    ("trade_id", "id.trade_id"), ("day", "id.day"), ("source", "id.source"), ("underlying", "id.underlying"),
    ("strategy", "id.strategy_id"), ("strategy_name", "id.strategy_name"), ("entry_path", "id.entry_path"),
    ("direction", "id.direction"), ("legs", "id.legs"), ("qty", "id.qty"), ("lots", "id.lots"),
    ("entry", "timing.entry"), ("exit", "timing.exit"), ("held_min", "timing.held_min"),
    ("min_after_open", "timing.minutes_after_open"), ("days_to_expiry", "timing.days_to_expiry"),
    ("spot", "market.spot"), ("spot_vs_vwap", "market.spot_vs_vwap"), ("pcr", "market.pcr"), ("atm_iv", "market.atm_iv"),
    ("adx", "market.adx"), ("rvol", "market.rvol"), ("chop", "market.chop"), ("buildup", "market.buildup"),
    ("liquidity", "market.liquidity"), ("structure_trend", "market.structure_trend"),
    ("regime", "regime.name"), ("regime_code", "regime.code"), ("regime_status", "regime.status"),
    ("regime_conf", "regime.confidence"), ("trend_strength", "regime.dimensions.trend_strength"),
    ("momentum", "regime.dimensions.momentum"), ("participation", "regime.dimensions.participation"),
    ("structure", "regime.dimensions.structure"), ("behaviour", "regime.dimensions.behaviour"),
    ("options_suitability", "regime.dimensions.options_suitability"),
    ("score", "signal.score"), ("families_with", "signal.families_with_trade"),
    ("families_against", "signal.families_against_trade"), ("oracle_with", "signal.oracle_with"),
    ("oracle_against", "signal.oracle_against"), ("checks_passed", "signal.checks_passed"),
    ("checks_total", "signal.checks_total"), ("checks_failed", "signal.checks_failed"),
    ("strike", "option.strike"), ("premium", "option.premium"), ("delta", "option.delta"), ("theta", "option.theta"),
    ("iv", "option.iv"), ("spread_pct", "option.spread_pct"), ("slippage", "option.slippage"),
    ("initial_stop", "plan.initial_stop"), ("target", "plan.target"), ("R_points", "plan.R_points"),
    ("R_pct_premium", "plan.R_pct_of_premium"), ("R_index_points", "plan.R_in_index_points"),
    ("planned_rr", "plan.planned_reward_to_risk"), ("risk_rupees", "plan.risk_rupees"),
    ("costs_pct_risk", "plan.costs_pct_of_risk"), ("breakeven_move_R", "plan.breakeven_move_R"),
    ("mfe_R", "path.mfe_R"), ("mae_R", "path.mae_R"), ("min_to_mfe", "path.min_to_mfe"), ("min_to_mae", "path.min_to_mae"),
    ("ratchet_steps", "path.ratchet_steps"), ("result", "outcome.result"), ("exit_reason", "outcome.exit_reason"),
    ("gross", "outcome.gross_pnl"), ("costs", "outcome.costs"), ("net", "outcome.net_pnl"), ("net_R", "outcome.net_R"),
    ("capture_of_peak", "outcome.capture_of_peak"), ("tags", "tags"), ("verdict", "verdict"),
]


def _get(d: dict, path: str) -> Any:
    for p in path.split("."):
        d = d.get(p) if isinstance(d, dict) else None
    return d


def to_csv(rev: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c for c, _ in CSV_COLS])
    for r in rev:
        row = []
        for _, p in CSV_COLS:
            v = _get(r, p)
            row.append(" | ".join(map(str, v)) if isinstance(v, list) else v)
        w.writerow(row)
    return buf.getvalue()


# ---------------------------------------------------------------- daily report (9 Dec 2026)
def _group(rev: list[dict[str, Any]], key) -> list[dict[str, Any]]:
    out: dict[str, list] = {}
    for r in rev:
        out.setdefault(str(key(r) or "—"), []).append(r)
    rows = []
    for k, rs in out.items():
        done = [r for r in rs if r["outcome"]["result"] in ("WIN", "LOSS", "FLAT")]
        net = sum(r["outcome"]["net_pnl"] or 0 for r in done)
        rows.append({"key": k, "trades": len(rs), "wins": sum(1 for r in done if r["outcome"]["result"] == "WIN"),
                     "losses": sum(1 for r in done if r["outcome"]["result"] == "LOSS"), "net": round(net, 2),
                     "avg_net_R": _r(sum(r["outcome"]["net_R"] or 0 for r in done) / len(done)) if done else None})
    return sorted(rows, key=lambda x: x["net"])


def _ratchet_stats(rev: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in rev if r["outcome"]["result"] in ("WIN", "LOSS", "FLAT")]
    act = [r for r in done if (r["path"].get("ratchet_steps") or 0) > 0]
    caps = [r["outcome"]["capture_of_peak"] for r in done if r["outcome"]["capture_of_peak"] is not None]
    reached_1r = [r for r in done if (r["path"].get("mfe_R") or 0) >= 1]
    return {
        "closed": len(done), "ratchet_activated": len(act),
        "exits": {k: sum(1 for r in done if r["outcome"]["exit_reason"] == k)
                  for k in sorted({r["outcome"]["exit_reason"] for r in done if r["outcome"]["exit_reason"]})},
        "avg_capture_of_peak": _r(sum(caps) / len(caps)) if caps else None,
        "reached_1R": len(reached_1r),
        "reached_1R_but_lost": sum(1 for r in reached_1r if r["outcome"]["result"] == "LOSS"),
        "never_in_favour": sum(1 for r in done if (r["path"].get("mfe_R") or 0) < 0.25),
        "avg_given_back_R": _r(sum(((r["path"].get("mfe_R") or 0) - (r["outcome"]["net_R"] or 0)) for r in done
                                   if r["outcome"]["result"] == "WIN") / max(1, sum(1 for r in done if r["outcome"]["result"] == "WIN"))),
    }


def daily_report(rows: list[dict[str, Any]], day: str | None = None) -> dict[str, Any]:
    """Consolidated report for each trading day: a table of every day, and for the chosen day (default the latest)
    the summary, breakdowns, ratchet behaviour, warning tags and every trade. Rule-based; nothing estimated."""
    allrev = review_all(rows)
    rev = allrev["trades"]
    days: dict[str, list] = {}
    for r in rev:
        days.setdefault(r["id"]["day"] or "—", []).append(r)
    table = []
    for d in sorted(days):
        s = summary(days[d])
        table.append({"day": d, "trades": len(days[d]), "closed": s["closed"], "wins": s["wins"], "losses": s["losses"],
                      "win_rate": s["win_rate"], "net": s["net_total"], "gross": s["gross_total"], "costs": s["costs_total"],
                      "avg_win": s["avg_win"], "avg_loss": s["avg_loss"], "payoff": s["payoff_ratio"],
                      "sources": sorted({r["id"]["source"] for r in days[d] if r["id"]["source"]})})
    cum = 0.0
    for t in table:
        cum += t["net"] or 0
        t["cumulative_net"] = round(cum, 2)
    day = day if day in days else (table[-1]["day"] if table else None)
    out: dict[str, Any] = {"version": REVIEW_VERSION, "rule_based": True, "days": table, "day": day,
                           "all_days": summary(rev) if rev else None, "tags": allrev["tags"]}
    if day:
        dr = sorted(days[day], key=lambda r: r["timing"]["entry"] or "")
        curve, run = [], 0.0
        for r in sorted([r for r in dr if r["outcome"]["net_pnl"] is not None], key=lambda r: r["timing"]["exit"] or ""):
            run += r["outcome"]["net_pnl"]
            curve.append({"time": r["timing"]["exit"], "net": round(run, 2), "trade_id": r["id"]["trade_id"]})
        done = [r for r in dr if r["outcome"]["net_pnl"] is not None]
        out["report"] = {
            "summary": summary(dr), "by_strategy": _group(dr, lambda r: f'{r["id"]["strategy_id"]} {r["id"]["strategy_name"] or ""}'.strip()),
            "by_underlying": _group(dr, lambda r: r["id"]["underlying"]), "by_entry_path": _group(dr, lambda r: r["id"]["entry_path"]),
            "by_exit": _group(dr, lambda r: r["outcome"]["exit_reason"]), "by_regime": _group(dr, lambda r: r["regime"]["name"]),
            "ratchet": _ratchet_stats(dr), "pnl_curve": curve,
            "best": max(done, key=lambda r: r["outcome"]["net_pnl"])["id"]["trade_id"] if done else None,
            "worst": min(done, key=lambda r: r["outcome"]["net_pnl"])["id"]["trade_id"] if done else None,
            "trades": dr,
        }
    return out
