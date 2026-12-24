"""Formula reference and data schema for the trade journal screens (Manoj, 8 Dec 2026).

Each entry names the screen it feeds, the formula exactly as metrics.py computes it, the minimum sample, and where
the inputs come from. Shown on Trading › Trading Journal › Formulas and › Schema.
"""
from __future__ import annotations

from .metrics import CONF_BUCKETS, HOURS, MIN
from .snapshot import NO_SOURCE, REGIME_FAMILY
from .store import ANNOT_COLS, DAILY_COLS, GRADES, SHOT_KINDS, TRADE_COLS

F = lambda group, name, formula, note="", need=None, source="saved paper trades": {  # noqa: E731
    "group": group, "name": name, "formula": formula, "note": note, "min_sample": need, "source": source}

FORMULAS = [
    # --- KPI row
    F("KPI", "Net P&L", "net_pnl = Σ (gross_pnl − costs) over closed trades",
      "costs = brokerage + STT + exchange + SEBI + GST + stamp from the app's cost model (some rates are placeholders)"),
    F("KPI", "Win rate", "win_rate = winning_trades ÷ closed_trades × 100", "a win is net P&L > 0 (after costs)",
      MIN["reliable"]),
    F("KPI", "Profit factor", "PF = Σ net of winners ÷ |Σ net of losers|", "shown as 'no losing trade yet' when there is no loss",
      MIN["reliable"]),
    F("KPI", "Expectancy (₹)", "E = win_rate × avg_win − (1 − win_rate) × avg_loss", "", MIN["reliable"]),
    F("KPI", "R-multiple", "R = net_pnl ÷ initial_risk;  initial_risk = (entry − initial stop) × quantity",
      "initial stop is the engine's first stop, before any ratchet step"),
    F("KPI", "Expectancy (R) / Average R", "avg_R = mean(R of each closed trade)", "", MIN["reliable"]),
    F("KPI", "Equity", "equity_t = paper_capital + Σ net_pnl up to trade t (ordered by exit time)",
      "paper_capital from config risk.paper_capital", source="config + saved trades"),
    F("KPI", "Max drawdown", "DD_t = equity_t − max(equity_0..t);  Max DD = min DD_t  (₹ and % of the running peak)"),
    F("KPI", "Sharpe ratio (annualised)", "Sharpe = mean(r_d − rf_d) ÷ stdev(r_d) × √252;  r_d = day net ÷ equity at day start",
      "rf = 0 (paper trading); uses only days with closed trades", MIN["ratio_days"]),
    F("KPI", "Sortino ratio", "Sortino = mean(r_d − rf_d) ÷ √(mean(min(r_d − rf_d, 0)²)) × √252", "", MIN["ratio_days"]),
    F("KPI", "Calmar ratio", "Calmar = (mean(r_d) × 252 × 100) ÷ |Max DD %|", "annualised from daily returns", MIN["calmar_days"]),
    F("KPI", "Rolling Sharpe (30/60/120 trades)", "per window: mean(net/capital) ÷ stdev(net/capital), not annualised",
      "a line appears only once the window is full", 30),
    # --- risk
    F("Risk", "Daily loss limit", "limit = paper_capital × risk.daily_loss_limit_pct ÷ 100", source="config"),
    F("Risk", "Daily risk used", "used % = max(0, −(net today + open loss)) ÷ limit × 100", source="saved trades + open positions"),
    F("Risk", "Portfolio heat", "heat % = Σ (entry − stop) × qty of open positions ÷ paper_capital × 100", source="open positions"),
    F("Risk", "Consecutive losses", "count of the latest closed trades today with net ≤ 0, newest first, until a win"),
    # --- execution
    F("Execution", "MFE", "MFE = max(position value − entry value) while open, per unit (10-second marks at the bid)",
      source="paper engine marks"),
    F("Execution", "MAE", "MAE = min(position value − entry value) while open, per unit", source="paper engine marks"),
    F("Execution", "Capture efficiency", "efficiency = (gross_pnl ÷ qty) ÷ MFE   (only when MFE > 0)"),
    F("Execution", "Captured / missed profit", "captured % = Σ max(gross per unit, 0) ÷ Σ MFE;  missed % = 100 − captured %"),
    F("Execution", "Potential profit", "potential = MFE × quantity (best value seen, before costs)"),
    F("Execution", "Improvement opportunity", "(potential − actual gross) ÷ actual gross × 100  (winners only)"),
    F("Execution", "Entry slippage", "BUY: fill price − ask at decision;  SELL: bid at decision − fill price (per unit)"),
    F("Execution", "Entry / exit delay", "entry: first entry fill − decision time;  exit: last exit fill − exit order time (s)"),
    F("Execution", "Spread paid", "half spread = (ask − bid) ÷ 2 of the first leg at the decision"),
    F("Execution", "Fill efficiency", "filled qty ÷ ordered qty × 100"),
    F("Execution", "Entry quality (v1, uncalibrated)", "mean(signal = score ÷ 100, timing = 1 − |slippage| ÷ R, spread = 1 − spread% ÷ max_spread%)"),
    F("Execution", "Exit quality", "exit quality = capture efficiency, clipped to 0..1"),
    F("Execution", "Management score", "1 − |min(MAE, 0)| ÷ R, clipped at 0"),
    F("Execution", "Execution score", "mean(entry quality, exit quality, management score)"),
    # --- forecast
    F("Forecast", "Directional accuracy", "accuracy = correct ÷ validated forecasts × 100 (classes UP / DOWN / SIDEWAYS)",
      "SIDEWAYS when |log return| < 0.5 × median |return| of history (fixed before testing)", MIN["forecast"],
      "ORACLE validation records <data>/oracle/<day>/<index>/"),
    F("Forecast", "Precision", "precision_c = TP_c ÷ (TP_c + FP_c); shown as the mean over classes", "", MIN["forecast"], "ORACLE validation"),
    F("Forecast", "Recall", "recall_c = TP_c ÷ (TP_c + FN_c); mean over classes", "", MIN["forecast"], "ORACLE validation"),
    F("Forecast", "F1 score", "F1_c = 2 × precision × recall ÷ (precision + recall); mean over classes", "", MIN["forecast"], "ORACLE validation"),
    F("Forecast", "Baseline", "accuracy of always predicting the most common class in history", "", MIN["forecast"], "ORACLE validation"),
    F("Forecast", "Forecast stability index", "stability = 1 − direction changes ÷ (forecasts − 1), per index per day",
      "", None, "ORACLE validation"),
    F("Forecast", "Regime detection accuracy", "NOT COMPUTED: needs after-the-fact regime labels to score against", source="none yet"),
    # --- regime / attribution
    F("Regime", "Regime family", "Trend {1,2,3,7,8,9} · Reversal {4,6,10,12} · Breakout {5,11} · Range {13,14,15,17} · "
      "Volatile {16,18,19} · Choppy {20}", "groups of the app's 20-regime taxonomy, regime at entry", source="regime engine"),
    F("Regime", "Regime × strategy matrix", "each cell = stats(trades with that setup AND regime family at entry)"),
    F("Attribution", "Signal association", "corr = Pearson(signal value at entry, R-multiple);  win% when signal > median vs ≤ median",
      "feature evidence is signed in the trade's direction; association, not causation", MIN["attribution"],
      "entry snapshot (trade_signals.csv)"),
    F("Attribution", "Contribution share", "share_s = max(corr_s, 0) ÷ Σ max(corr, 0) × 100", "", MIN["attribution"]),
    F("Attribution", "Forecast-confidence buckets", "stats per ORACLE 5M confidence at entry: " +
      ", ".join(b[0] for b in CONF_BUCKETS), "", MIN["bucket"], "entry snapshot"),
    # --- psychology
    F("Psychology", "Discipline score (per day)", "discipline = max(0, 100 − 5 × rule violations − 5 × FOMO − 10 × revenge)",
      "average of the days with your entries", source="your manual entries"),
    F("Psychology", "Rule adherence", "trades marked 'followed plan' ÷ trades where you answered × 100", source="your manual entries"),
    F("Psychology", "Emotional stability", "mean(sleep ÷ 5, focus ÷ 5, (6 − stress) ÷ 5) × 100", "1-5 scales", source="your daily entries"),
    # --- context
    F("Context", "PCR", "PCR = Σ put OI ÷ Σ call OI (nearest expiry chain)", source="DhanHQ option chain"),
    F("Context", "IV Rank", "IV Rank = (IV now − min IV) ÷ (max IV − min IV) × 100 over up to 252 stored days",
      "needs 20 stored days; never uses VIX", 20, "data/iv_history/<INDEX>.csv"),
    F("Context", "Time-of-day buckets", ", ".join(h[0] for h in HOURS), "by entry time, IST"),
    F("Context", "Entry checklist", "Regime CLASSIFIED and eligible · trend agrees · relative volume > 1 · index on the trade's side of VWAP · "
      "PCR ≥ 1 (bull) / < 1 (bear) · OI build-up agrees · ORACLE alignment ≥ 0.6 · FII: NO SOURCE",
      "evaluated automatically at entry from the engine's own numbers", source="entry snapshot"),
    F("Context", "GEX / DEX / VEX", "shown only as 'OI-Derived Gross ... Exposure — ESTIMATED' on the analytics pages; not stored per trade "
      "and never a trade driver", source="option chain (dealer sign assumed)"),
    F("Context", "POP", "NOT COMPUTED until a calibrated model exists", source="none"),
]

NO_SOURCE_FIELDS = [{"field": k, "why": v} for k, v in NO_SOURCE.items()] + [
    {"field": "pre-market forecast / actual open / global cues", "why": "manual: enter them on the Daily notes tab"},
    {"field": "screenshots", "why": "manual upload per trade (the app's own entry-to-exit chart is drawn automatically)"},
]

SCHEMA = {
    "storage": "Files under ../QuantumEdge-data/journal/ (same folder as all app data). No database server is needed; "
               "the CSV files open in Excel. A PostgreSQL version of the same tables is given below for a later move.",
    "files": [
        {"name": "trades/<day>/<trade_id>.json", "kind": "JSON", "key": "trade_id",
         "about": "full closed paper trade: row below + entry_snapshot + ratchet steps + 10-second marks"},
        {"name": "trades.csv", "kind": "CSV (rebuilt on each save)", "key": "trade_id", "columns": TRADE_COLS},
        {"name": "trade_signals.csv", "kind": "CSV (long format)", "key": "trade_id + signal",
         "columns": ["trade_id", "day", "group", "signal", "value"],
         "about": "every indicator score at entry: strategy sub-scores, feature evidence, family F, market values, ORACLE confidence"},
        {"name": "annotations.csv", "kind": "CSV (manual)", "key": "trade_id", "columns": ANNOT_COLS,
         "about": f"grades {', '.join(GRADES)}; yes/no fields stored as Y / N"},
        {"name": "daily.csv", "kind": "CSV (manual)", "key": "date", "columns": DAILY_COLS, "about": "sleep, stress, focus on 1-5"},
        {"name": "screenshots/<trade_id>/<kind>.png|jpg|webp", "kind": "image", "key": "trade_id + kind",
         "about": "kinds: " + ", ".join(SHOT_KINDS) + "; max 8 MB each"},
        {"name": "../oracle/<day>/<index>/forecasts.jsonl + validations.jsonl", "kind": "JSON lines (existing)",
         "key": "forecast_id", "about": "ORACLE forecast vs actual (written by the live app; read by the journal)"},
    ],
    "regime_families": {str(k): v for k, v in sorted(REGIME_FAMILY.items())},
    "postgres": """-- Same journal as PostgreSQL tables (reference for a later migration; not used by the app today)
CREATE TABLE strategies (strategy_id TEXT PRIMARY KEY, strategy_name TEXT, engine_id TEXT, description TEXT);
CREATE TABLE trades (
  trade_id TEXT PRIMARY KEY, source TEXT NOT NULL,            -- LIVE_PAPER / REPLAY_RECORDED / REPLAY_HISTORICAL
  day DATE NOT NULL, session TEXT, underlying TEXT, strategy_id TEXT REFERENCES strategies,
  option_kind TEXT, direction SMALLINT, legs TEXT, qty INTEGER,
  entry_ts TIMESTAMPTZ, exit_ts TIMESTAMPTZ, held_min NUMERIC,
  entry_value NUMERIC, exit_value NUMERIC, initial_stop NUMERIC, final_stop NUMERIC, target NUMERIC,
  r_per_unit NUMERIC, risk_rupees NUMERIC, gross_pnl NUMERIC, costs NUMERIC, net_pnl NUMERIC, r_multiple NUMERIC,
  mfe NUMERIC, mae NUMERIC, exit_reason TEXT, regime_code SMALLINT, regime_family TEXT, score NUMERIC,
  entry_slippage NUMERIC, entry_delay_s NUMERIC, exit_delay_s NUMERIC, provenance TEXT, validation TEXT);
CREATE TABLE market_regimes (trade_id TEXT REFERENCES trades, regime_code SMALLINT, regime_name TEXT, status TEXT,
  confidence NUMERIC, agreement NUMERIC, composite_d NUMERIC, dimensions JSONB);
CREATE TABLE trade_signals (trade_id TEXT REFERENCES trades, grp TEXT, signal TEXT, value NUMERIC,
  PRIMARY KEY (trade_id, grp, signal));
CREATE TABLE trade_checklist (trade_id TEXT REFERENCES trades, item TEXT, pass BOOLEAN, value TEXT, status TEXT);
CREATE TABLE ratchet_steps (trade_id TEXT REFERENCES trades, ts TIMESTAMPTZ, from_state TEXT, to_state TEXT,
  stop_from NUMERIC, stop_to NUMERIC, value NUMERIC, locked_pnl NUMERIC, reason TEXT);
CREATE TABLE trade_marks (trade_id TEXT REFERENCES trades, ts TIMESTAMPTZ, value NUMERIC, stop NUMERIC, target NUMERIC);
CREATE TABLE oracle_forecasts (forecast_id TEXT PRIMARY KEY, engine TEXT, instrument TEXT, trading_date DATE,
  created_ts TIMESTAMPTZ, target_ts TIMESTAMPTZ, predicted_direction TEXT, p JSONB, confidence NUMERIC,
  actual_direction TEXT, status TEXT, correct BOOLEAN GENERATED ALWAYS AS (predicted_direction = actual_direction) STORED);
CREATE TABLE psychology_journal (trade_id TEXT PRIMARY KEY REFERENCES trades, grade TEXT, setup_tag TEXT,
  emotional_state TEXT, confidence SMALLINT, followed_plan BOOLEAN, revenge BOOLEAN, fomo BOOLEAN, impulsive BOOLEAN,
  rule_violation BOOLEAN, scale_in BOOLEAN, scale_out BOOLEAN, hedge BOOLEAN, mistakes TEXT, lesson TEXT, notes TEXT);
CREATE TABLE daily_journal (day DATE PRIMARY KEY, sleep SMALLINT, stress SMALLINT, focus SMALLINT,
  premarket_forecast TEXT, actual_open TEXT, global_cues TEXT, notes TEXT);
CREATE TABLE trade_screenshots (trade_id TEXT REFERENCES trades, kind TEXT, path TEXT, PRIMARY KEY (trade_id, kind));
""",
}
