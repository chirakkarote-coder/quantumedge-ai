"""Saved trade journal: entry snapshot, file store, metrics, honest statuses (Manoj, 8 Dec 2026)."""
from datetime import date

from qe.config import get_config
from qe.journal_book import metrics as M
from qe.journal_book.rows import ratchet_index, trade_row
from qe.journal_book.service import Book, source_of
from qe.journal_book.store import JournalStore
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession


def _run_day(tmp_path):
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=375)
    p = Platform(get_config(), sim.universe, d, deterministic_seed="t/journal", allow_synthetic=True)
    store = JournalStore(tmp_path / "journal")
    p.on_trade_closed = lambda t: store.save_trade(trade_row(p, t, ratchet_index(p)), "REPLAY_RECORDED", "test", d.isoformat())
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
    p.end_of_session()
    return p, store


def test_closed_trades_are_saved_with_entry_snapshot(tmp_path):
    p, store = _run_day(tmp_path)
    saved = store.trades()
    closed = [t for t in p.trades.values() if t.status == "CLOSED"]
    assert closed and len(saved) == len(closed)
    t = saved[0]
    s = t["entry_snapshot"]
    assert s["version"].startswith("journal-snapshot") and s["decision_use"] is False
    assert s["checklist"] and s["regime"]["name"] and s["market"]["spot"] and s["legs"][0]["delta"] is not None
    assert all(x["entry_snapshot"]["strategy"]["score"] is not None or x["engine_id"] == "SCALPING" for x in saved)
    fii = next(c for c in s["checklist"] if c["key"] == "fii")
    assert fii["status"] == "NO SOURCE" and fii["pass"] is None          # never guessed
    assert (tmp_path / "journal" / "trades.csv").read_text().count("\n") == len(saved) + 1
    assert "feature_evidence" in (tmp_path / "journal" / "trade_signals.csv").read_text()
    assert p.lock.engaged                                                 # live execution stays locked


def test_book_payloads_and_honest_statuses(tmp_path):
    p, store = _run_day(tmp_path)
    cfg = get_config()
    b = Book(store, dict(cfg.risk), dict(cfg.contract))
    ex = b.executive("replay", "2026-12-03", [], [])
    assert ex["kpi_all"]["n"] == len(store.trades())
    assert ex["ratios"]["sharpe"]["status"] == "INSUFFICIENT SAMPLE" and ex["ratios"]["sharpe"]["value"] is None
    assert ex["forecast"]["engines"]["5M"]["status"] == "INSUFFICIENT SAMPLE"
    assert ex["forecast"]["engines"]["3M"]["status"] == "NOT COMPUTED"
    assert ex["forecast"]["regime_accuracy"]["status"] == "NOT COMPUTED"
    an = b.analytics("replay", "all", "2026-12-03", [])
    assert an["attribution"]["status"] == "INSUFFICIENT SAMPLE"
    assert all(s.get("corr_r") is None for s in an["attribution"]["signals"])
    assert an["psychology"]["status"] == "NOT ENTERED"
    assert b.executive("live", "2026-12-03", [], [])["kpi_all"]["n"] == 0   # replay trades stay out of the live view
    tid = store.trades()[0]["trade_id"]
    store.annotate(tid, {"grade": "A", "followed_plan": "yes", "fomo": "N", "confidence": 8, "grade_x": "bad"})
    store.set_daily("2026-12-03", {"sleep": 4, "stress": 2, "focus": 5, "notes": "ok"})
    r = b.trade(tid)
    assert r["annotation"]["grade"] == "A" and r["annotation"]["followed_plan"] == "Y"
    assert r["review"]["label"].startswith("RULE-BASED")
    an2 = b.analytics("replay", "all", "2026-12-03", [])
    assert an2["psychology"]["status"] == "OK" and an2["psychology"]["rule_adherence"] == 100.0
    assert an2["psychology"]["emotional_stability"] == round((4 / 5 + 5 / 5 + 4 / 5) / 3 * 100, 1)


def test_metric_formulas():
    rows = [M.enrich({"trade_id": str(i), "day": "2026-12-0%d" % (1 + i % 3), "entry_ms": 1764732600000 + i, "qty": 10,
                      "R": 10.0, "net_pnl": v, "gross_pnl": v + 20, "costs": 20, "mfe": 30.0, "mae": -5.0}, None)
            for i, v in enumerate([300.0, -100.0, 200.0, -100.0])]
    s = M.stats(rows)
    assert s["win_rate"] == 50.0 and s["profit_factor"] == 2.5 and s["expectancy"] == 75.0
    assert s["avg_r"] == round((3 - 1 + 2 - 1) / 4, 3) and s["sample"] == "SMALL SAMPLE"
    eq = M.equity(rows, 1000.0)
    assert eq["max_dd"] == -100.0 and eq["equity"] == 1300.0
    assert M.stats([rows[0]])["profit_factor"] is None and M.stats([rows[0]])["pf_note"] == "no losing trade yet"
    assert rows[0]["efficiency"] == round(32 / 30, 3)


def test_simulated_runs_are_not_saved():
    assert source_of("simulate", None) is None
    assert source_of("live", None) == "LIVE_PAPER"
    assert source_of("replay", "2026-12-01_HIST_NIFTY") == "REPLAY_HISTORICAL"
    assert source_of("replay", "2026-12-01_093000") == "REPLAY_RECORDED"


def test_open_trades_are_saved_as_they_happen_and_survive_a_restart(tmp_path):
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=375)
    p = Platform(get_config(), sim.universe, d, deterministic_seed="t/journal-open", allow_synthetic=True)
    store = JournalStore(tmp_path / "journal")
    seen_open = []

    def save(t):
        row = trade_row(p, t, ratchet_index(p))
        store.save_trade(row, "LIVE_PAPER", "test", d.isoformat(), "run-1")
        if row["status"] == "OPEN":
            seen_open.append(row["trade_id"])
    p.on_trade_update = p.on_trade_closed = save
    tid = None
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
        # first trade saved twice while still open (does not depend on the ratchet's exit timing)
        tid = next((x for x in seen_open if seen_open.count(x) >= 2 and p.trades[x].status == "OPEN"), None)
        if tid:
            break                                          # "restart" while the trade is still open
    assert tid and store.trade(tid)["status"] == "OPEN" and store.trade(tid)["net_pnl"] is None
    cfg = get_config()
    same = Book(store, dict(cfg.risk), dict(cfg.contract), current_run="run-1").trade(tid)
    assert same["status"] == "OPEN"
    after = Book(store, dict(cfg.risk), dict(cfg.contract), current_run="run-2")
    r = after.trade(tid)
    assert r["status"] == "INTERRUPTED" and r["net_pnl"] is None
    closed = sum(1 for t in p.trades.values() if t.status == "CLOSED")
    assert after.analytics("live", "all", "2026-12-03", [])["kpi"]["n"] == closed  # open P&L never counted as realised
    assert "status" in (tmp_path / "journal" / "trades.csv").read_text().splitlines()[0]
