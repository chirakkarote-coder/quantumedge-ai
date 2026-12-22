"""Payloads for the trade journal screens: Executive, Analytics, Trade Review (Manoj, 8 Dec 2026).

Each panel gets plain-language commentary built only from its own numbers, and every metric keeps the status from
metrics.py (no value is filled in where the sample or the source is missing). Paper trading only.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from . import metrics as M
from .trade_charts import trade_payoff

SOURCES = {"live": ("LIVE_PAPER",), "replay": ("REPLAY_RECORDED", "REPLAY_HISTORICAL"),
           "all": ("LIVE_PAPER", "REPLAY_RECORDED", "REPLAY_HISTORICAL")}
SOURCE_TEXT = {"LIVE_PAPER": "live paper trades (real-time DhanHQ data)",
               "REPLAY_RECORDED": "replays of recorded days", "REPLAY_HISTORICAL": "replays of history days (modelled bid/ask)"}


def load_oracle(data_dir: Path, max_days: int = 400) -> list[dict[str, Any]]:
    base = Path(data_dir) / "oracle"
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    days = sorted((d for d in base.iterdir() if d.is_dir() and len(d.name) == 10), key=lambda d: d.name)[-max_days:]
    for d in days:
        for u in d.iterdir():
            if not u.is_dir():
                continue
            recs: dict[str, dict] = {}
            for name in ("forecasts.jsonl", "validations.jsonl"):
                f = u / name
                if not f.exists():
                    continue
                for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    fid = r.get("forecast_id")
                    if not fid:
                        continue
                    if name == "forecasts.jsonl":
                        recs[fid] = r
                    elif fid in recs:
                        recs[fid].update({k: v for k, v in r.items() if k != "forecast_id"})
            out.extend(recs.values())
    return out


def source_of(mode: str | None, session: str | None, modelled: bool = False) -> str | None:
    """Journal source label for a run; None = do not save (simulated / synthetic data)."""
    if mode == "live":
        return "LIVE_PAPER"
    if mode == "replay":
        s = session or ""
        if modelled or "_HIST_" in s or s.endswith(("_DAY", "_INDEX")):
            return "REPLAY_HISTORICAL"
        return "REPLAY_RECORDED"
    return None


class Book:
    def __init__(self, store: Any, rcfg: dict[str, Any], contract_cfg: dict[str, Any] | None = None,
                 current_run: str | None = None) -> None:
        self.store, self.rcfg, self.ccfg, self.current_run = store, rcfg, contract_cfg or {}, current_run

    def _mark(self, t: dict[str, Any]) -> dict[str, Any]:
        """A trade saved OPEN / EXITING by an earlier app run was cut off by a restart or a new session: it is shown
        as INTERRUPTED with its last saved value, and its open P&L is not counted as realised P&L."""
        if t.get("status") in ("OPEN", "EXITING", "ORDERED") and t.get("net_pnl") is None and t.get("run_key") != self.current_run:
            return {**t, "status": "INTERRUPTED", "exit_reason": t.get("exit_reason") or "INTERRUPTED_BY_RESTART"}
        return t

    def rows(self, source: str = "live") -> list[dict[str, Any]]:
        allowed = SOURCES.get(source, SOURCES["live"])
        ann = self.store.annotations()
        return [M.enrich(self._mark(t), ann.get(t["trade_id"])) for t in self.store.trades() if t.get("source") in allowed]

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        for t in self.store.trades():
            c[t.get("source") or "?"] = c.get(t.get("source") or "?", 0) + 1
        return c

    # ------------------------------------------------------------ executive
    def executive(self, source: str, today: str, open_rows: list[dict[str, Any]], oracle: list[dict[str, Any]]) -> dict[str, Any]:
        cap = float(self.rcfg.get("paper_capital") or 0)
        rows = self.rows(source)
        tod = M.period_filter(rows, "today", today)
        wk = M.period_filter(rows, "week", today)
        mth = M.period_filter(rows, "month", today)
        st_all, st_t = M.stats(rows), M.stats(tod)
        eq = M.equity(rows, cap)
        ratios = M.ratios(rows, cap)
        fc = M.forecast_analysis(oracle, today)
        risk = M.risk_engine(tod, wk, open_rows, self.rcfg)
        strat_t = sorted(M.group(tod, "setup"), key=lambda x: -(x.get("net") or 0))
        strat_all = sorted(M.group(rows, "setup"), key=lambda x: -(x.get("net") or 0))
        hours = M.group(rows, "hour_bucket", [h[0] for h in M.HOURS])
        enriched_open = [M.enrich(r, (self.store.annotations() or {}).get(r["trade_id"])) for r in open_rows]
        out = {
            "today": today, "source": source, "counts": self.counts(), "capital": cap,
            "kpi_today": st_t, "kpi_all": st_all, "kpi_week": M.stats(wk), "kpi_month": M.stats(mth),
            "equity": eq, "ratios": ratios, "risk": risk, "forecast": fc,
            "top_strategies_today": strat_t[:5], "top_strategies": strat_all[:5], "hours": hours,
            "open_trades": [self._light(r) for r in enriched_open],
            "recent": [self._light(r) for r in sorted(rows, key=lambda r: r.get("entry_ms") or 0, reverse=True)[:25]],
            "best_strategy_today": strat_t[0]["key"] if strat_t and (strat_t[0].get("net") or 0) > 0 else None,
            "daily": self.store.daily().get(today) or {},
            "psychology_today": M.psychology(tod, self.store.daily(), {today}),
        }
        out["commentary"] = self._exec_commentary(out)
        return out

    @staticmethod
    def _light(r: dict[str, Any]) -> dict[str, Any]:
        drop = {"marks", "entry_snapshot", "ratchet_steps", "cost_detail", "ann"}
        x = {k: v for k, v in r.items() if k not in drop}
        x["grade"] = r.get("grade")
        s = r.get("entry_snapshot") or {}
        x["regime_name"] = (s.get("regime") or {}).get("name")
        x["has_snapshot"] = bool(s)
        x["ratchet_n"] = len(r.get("ratchet_steps") or [])
        return x

    def _exec_commentary(self, o: dict[str, Any]) -> dict[str, list[str]]:
        k, a, r, fc = o["kpi_today"], o["kpi_all"], o["risk"], o["forecast"]
        c: dict[str, list[str]] = {}
        if not a["n"]:
            c["kpi"] = [f"No saved {SOURCE_TEXT.get(SOURCES.get(o['source'], ('LIVE_PAPER',))[0], 'paper trades')} yet. "
                        "From this build, every closed paper trade is saved to the journal with what the engine saw at entry."]
        else:
            t = [f"Today: {k['n']} closed trade{'s' if k['n'] != 1 else ''}, net ₹{k['net']:,.0f}." if k["n"] else "No closed trade today yet."]
            t.append(f"All saved: {a['n']} trades, win rate {a.get('win_rate')}%, net ₹{a['net']:,.0f}"
                     + (f", profit factor {a['profit_factor']}" if a.get("profit_factor") is not None else "") + ".")
            if a["sample"] != "OK":
                t.append(f"Fewer than {M.MIN['reliable']} trades: these describe what happened, they do not prove an edge yet.")
            c["kpi"] = t
        c["risk"] = [f"Daily loss limit ₹{r['daily_limit']:,.0f}; used {r['used_pct'] or 0:.0f}%, ₹{r['remaining']:,.0f} left.",
                     f"{r['open_trades']} open position(s) risking ₹{r['open_risk']:,.0f} ({r['heat_pct'] or 0:.2f}% of capital)."
                     + (f" {r['consecutive_losses']} losses in a row; the engine cools down after {r['cooldown_after']}."
                        if r["consecutive_losses"] else "")]
        e5 = fc["engines"].get("5M", {})
        if e5.get("status") == "OK":
            c["forecast"] = [f"ORACLE 5-minute direction was right {e5['accuracy']}% of {e5['n']} validated forecasts "
                             f"(baseline {e5.get('baseline')}%)."]
        else:
            c["forecast"] = [f"ORACLE accuracy is withheld until {M.MIN['forecast']} validated forecasts per horizon exist "
                             f"(5M has {e5.get('n', 0)}).",
                             "Today's hits and misses are still listed so you can see them."]
        if fc.get("failures_today"):
            c["forecast"].append(f"{fc['failures_today']} forecast(s) missed today.")
        eq = o["equity"]
        c["equity"] = ([f"Equity ₹{eq['equity']:,.0f} from ₹{o['capital']:,.0f} ({eq['return_pct']:+.2f}%); "
                        f"worst drawdown {eq['max_dd_pct']:.2f}%, now {eq['current_dd_pct']:.2f}% below the peak."]
                       if eq["points"] else ["The curve starts with the first saved closed trade."])
        return c

    # ------------------------------------------------------------ analytics
    def analytics(self, source: str, period: str, today: str, oracle: list[dict[str, Any]]) -> dict[str, Any]:
        cap = float(self.rcfg.get("paper_capital") or 0)
        rows = M.period_filter(self.rows(source), period, today)
        days = {r["day"] for r in rows if r.get("day")}
        out = {
            "source": source, "period": period, "today": today, "capital": cap, "n": len([r for r in rows if r.get("net_pnl") is not None]),
            "kpi": M.stats(rows), "equity": M.equity(rows, cap), "ratios": M.ratios(rows, cap),
            "rolling_sharpe": M.rolling_sharpe(rows, cap),
            "by_strategy": sorted(M.group(rows, "setup"), key=lambda x: -(x.get("net") or 0)),
            "by_regime": M.group(rows, "regime_family", M.FAMILIES),
            "matrix": M.regime_matrix(rows),
            "by_hour": M.group(rows, "hour_bucket", [h[0] for h in M.HOURS]),
            "by_weekday": M.group(rows, "weekday", M.WEEKDAYS),
            "by_kind": M.group(rows, "side_kind", ["CE", "PE"]),
            "by_index": M.group(rows, "underlying"),
            "by_grade": M.group(rows, "grade", M.GRADES),
            "by_confidence": M.bucketed(rows, "forecast_conf", M.CONF_BUCKETS),
            "by_score": M.bucketed(rows, "entry_score", M.SCORE_BUCKETS),
            "by_exit": M.group(rows, "exit_reason"),
            "mfe_mae": M.mfe_mae(rows), "r_dist": M.r_distribution(rows),
            "attribution": M.attribution(rows), "execution": M.execution_quality(rows),
            "psychology": M.psychology(rows, self.store.daily(), days if period != "all" else None),
            "forecast": M.forecast_analysis(oracle, today),
            "daily": M.summary_table(rows, "day"), "weekly": M.summary_table(rows, "week"), "monthly": M.summary_table(rows, "month"),
            "min": M.MIN,
        }
        out["commentary"] = self._an_commentary(out)
        return out

    def _an_commentary(self, o: dict[str, Any]) -> dict[str, list[str]]:
        c: dict[str, list[str]] = {}
        small = lambda x: x.get("sample") != "OK"  # noqa: E731

        def best_worst(items: list[dict], what: str) -> list[str]:
            xs = [x for x in items if x.get("n")]
            if not xs:
                return [f"No closed trades to compare by {what} yet."]
            b = max(xs, key=lambda x: x.get("net") or 0)
            w = min(xs, key=lambda x: x.get("net") or 0)
            s = [f"Best {what}: {b['key']} (net ₹{b['net']:,.0f} over {b['n']} trades)."]
            if w["key"] != b["key"]:
                s.append(f"Weakest: {w['key']} (net ₹{w['net']:,.0f} over {w['n']}).")
            if any(small(x) for x in xs):
                s.append(f"Groups with fewer than {M.MIN['reliable']} trades are marked SMALL SAMPLE.")
            return s
        c["strategy"] = best_worst(o["by_strategy"], "setup")
        c["regime"] = best_worst(o["by_regime"], "regime family")
        c["hour"] = best_worst(o["by_hour"], "time window")
        c["weekday"] = best_worst(o["by_weekday"], "weekday")
        c["kind"] = best_worst(o["by_kind"], "option side")
        g = {x["key"]: x for x in o["by_grade"]}
        if any(k != "Ungraded" for k in g):
            c["grade"] = [f"{k}: win rate {v.get('win_rate')}% over {v['n']} trades." for k, v in g.items() if k != "Ungraded" and v["n"]]
        else:
            c["grade"] = ["No trade graded yet. Grade trades on the Trade Review tab to see whether A-grade trades carry the profit."]
        m = o["mfe_mae"]
        c["mfe"] = ([f"On average the best move was +{m['avg_mfe']} and the worst −{abs(m['avg_mae'] or 0)} per unit.",
                     f"You kept {m['captured_pct']}% of the best moves; {m['gave_back_after_1r']} trade(s) gave back most of a 1R gain."]
                    if m.get("n") and m.get("captured_pct") is not None else ["No closed trade with a recorded best move yet."])
        a = o["attribution"]
        if a["status"] == "OK":
            top = [s for s in a["signals"] if s.get("status") == "OK"][:3]
            c["attribution"] = ["Signals most associated with higher R: " + ", ".join(f"{s['label']} (r = {s['corr_r']})" for s in top) + ".",
                                "Association only: it shows what went with winners, not what caused them."]
        else:
            c["attribution"] = [f"Attribution needs {a['need']} closed trades with an entry snapshot; {a['n']} so far. "
                                "Every new trade records its signal scores at entry, so this fills in by itself."]
        x = o["execution"]
        c["execution"] = ([f"Average entry slippage {x['avg_slippage']} per unit; costs took {x['cost_share_pct']}% of the gross P&L moved."]
                          if x["n"] else ["No closed trades to measure execution yet."])
        p = o["psychology"]
        c["psychology"] = (["No psychology entries yet. Fill in the daily check-in and each trade's review; nothing here is guessed."]
                           if p["status"] == "NOT ENTERED" else
                           [f"Discipline {p['discipline']}% · rule adherence {p['rule_adherence']}% · FOMO {p['fomo']} · revenge {p['revenge']}."])
        r = o["ratios"]
        c["ratios"] = [f"Sharpe / Sortino need {M.MIN['ratio_days']} trading days ({r['days']} so far); Calmar needs {M.MIN['calmar_days']}."
                       if r["sharpe"]["status"] != "OK" else f"Sharpe {r['sharpe']['value']}, Sortino {r['sortino']['value']} over {r['days']} days."]
        return c

    # ------------------------------------------------------------ trade review
    def trade(self, trade_id: str, open_row: dict[str, Any] | None = None) -> dict[str, Any] | None:
        t = open_row or self.store.trade(trade_id)
        if t is not None:
            t = self._mark(t)
        if t is None:
            return None
        ann = self.store.annotations().get(trade_id)
        r = M.enrich(t, ann)
        r["review"] = M.review(r, self.ccfg)
        r["annotation"] = ann or {}
        r["shots"] = self.store.shots(trade_id)
        r["daily"] = self.store.daily().get(r.get("day") or "") or {}
        r["saved"] = self.store.trade(trade_id) is not None
        r["payoff"] = trade_payoff(r)
        return r


def week_start(today: str) -> str:
    d = date.fromisoformat(today)
    return (d - timedelta(days=d.weekday())).isoformat()
