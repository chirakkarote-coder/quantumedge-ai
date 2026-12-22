"""22 Dec 2026: saved trades must be complete and must survive a locked file, a full disk or a damaged file."""
import json
from datetime import date

import pytest

from qe.config import get_config, load_config
from qe.journal_book.reconcile_book import check_trade, from_fills
from qe.journal_book.rows import ratchet_index, trade_row
from qe.journal_book.store import JournalStore
from qe.p07_strategy.costs import order_cost
from qe.p09_execution.paper import FillLedger
from qe.p10_reconciliation.reconcile import reconcile
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession
from tests.test_reconcile_book import COSTF, VER, _fill, _with_fills

DAY = "2026-12-22"


def _row(tid="t1", status="CLOSED", net=100.0, **kw):
    return {"trade_id": tid, "status": status, "net_pnl": net, "entry_ms": 1, "qty": 65, "R": 5.0, "legs": ["BUY X × 65"], **kw}


def _save(store, row):
    return store.save_trade(row, "LIVE_PAPER", "test", DAY, "run")


# ---- brokerage is charged per order, not per slice of a fill (15 Dec 11:55 trade was charged 23.60 too much)
def _ledger():
    led = FillLedger()
    for i, f in enumerate([_fill("ENTRY", "BUY", 65, 50.0), _fill("ENTRY", "BUY", 65, 50.0), _fill("EXIT", "SELL", 130, 55.0)]):
        led.add({**f, "fill_id": str(i)})
    return led


def test_an_order_filled_in_two_slices_pays_brokerage_once():
    cfg = load_config()
    r = reconcile(cfg, "a", _ledger(), [{"instrument_id": "NSE_OPT_X", "side": "BUY"}])
    one = order_cost(cfg, "BUY", 50.0, 130) + order_cost(cfg, "SELL", 55.0, 130)
    assert r["costs"]["brokerage"] == 2 * cfg.costs["brokerage_per_order"]
    assert r["costs"]["total"] == pytest.approx(one.total, abs=0.02)


def test_reconciliation_screen_agrees_and_still_matches_trades_saved_under_the_old_rule():
    cfg = load_config()
    led = _ledger()
    r = reconcile(cfg, "a", led, [{"instrument_id": "NSE_OPT_X", "side": "BUY"}])
    kw = dict(fills=led.fills, qty=130, entry_value=50.0, exit_value=55.0, gross_pnl=650.0)
    new = _with_fills(**kw, cost_detail=r["costs"], costs=r["costs"]["total"], net_pnl=r["net_pnl"])
    assert check_trade(new, COSTF, VER)["overall"] == "MATCHED"
    old_costs = from_fills(led.fills, COSTF, per_order=False)["costs"]
    old = _with_fills(**kw, cost_detail={**old_costs, "version": VER}, costs=old_costs["total"], net_pnl=round(650 - old_costs["total"], 2))
    assert old_costs["brokerage"] == 60 and check_trade(old, COSTF, VER)["overall"] == "MATCHED"


# ---- files
def test_a_locked_csv_does_not_lose_the_trade_and_is_rebuilt_later(tmp_path):
    store = JournalStore(tmp_path)
    (tmp_path / "trades.csv").mkdir()                       # cannot be written, like a CSV open in Excel
    _save(store, _row())
    assert store.trade("t1")["net_pnl"] == 100.0
    assert "trades.csv" in store.health()["csv_pending"]
    (tmp_path / "trades.csv").rmdir()
    store.retry_csvs()
    assert "t1" in (tmp_path / "trades.csv").read_text() and store.health()["ok"]


def test_a_damaged_trade_file_is_read_from_the_backup_and_reported(tmp_path):
    store = JournalStore(tmp_path)
    _save(store, _row(net=100.0))
    f = _save(store, _row(net=120.0))
    _save(store, _row("t2", status="OPEN", net=None))
    f.write_text("")
    fresh = JournalStore(tmp_path)
    assert {t["trade_id"]: t["net_pnl"] for t in fresh.trades()} == {"t1": 120.0, "t2": None}
    h = fresh.health()
    assert h["restored_from_backup"] == ["t1.json"] and h["unreadable"] == []
    f.with_name("t2.json").write_text("{")
    assert [t["trade_id"] for t in fresh.trades()] == ["t1"]
    assert fresh.health()["unreadable"] == ["t2.json"] and not fresh.health()["ok"]


# ---- the engine keeps trying
@pytest.fixture(scope="module")
def flaky_day(tmp_path_factory):
    """A simulated day on which every trade's first closing save fails (as with a locked file)."""
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=375)
    p = Platform(get_config(), sim.universe, d, deterministic_seed="t/saving", allow_synthetic=True)
    store = JournalStore(tmp_path_factory.mktemp("j"))
    failed, events = set(), []

    def save(t):
        if t.status == "CLOSED" and t.trade_id not in failed:
            failed.add(t.trade_id)
            raise PermissionError("file in use")
        store.save_trade(trade_row(p, t, ratchet_index(p)), "REPLAY_RECORDED", "test", d.isoformat())
    p.on_trade_closed = p.on_trade_update = save
    p.on_event = lambda kind, rec: events.append((kind, rec))
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
    p.end_of_session()
    return p, store, failed, events


def test_a_failed_closing_save_is_retried_until_the_trade_is_on_disk(flaky_day):
    p, store, failed, _ = flaky_day
    assert failed and {t["status"] for t in store.trades()} == {"CLOSED"} and len(store.trades()) == len(failed)
    codes = [a["code"] for a in p.alerts]
    assert "JOURNAL_SAVE_FAILED" in codes and "JOURNAL_SAVE_RECOVERED" in codes
    assert not p.journal_unsaved


def test_saved_trade_holds_setup_exit_rules_and_index_on_each_mark(flaky_day):
    p, store, _, _ = flaky_day
    for t in store.trades():
        pos = p.trades[t["trade_id"]].position
        assert t["exit_rules"]["max_hold_min"] == pos.max_hold_min
        assert t["exit_rules"]["invalidation_level"] == pos.invalidation_level
        assert t["config_hash"] == p.cfg.hash and t["risk_decision"]["outcome"] in ("APPROVED", "REDUCED")
        assert t["economics"] and "scalp_setup" in t
        for m in t["marks"]:
            assert m["spot"] and "pnl" in m and "quote_age_ms" in m
    json.dumps(store.trades())


def test_every_scalp_attempt_is_saved_with_its_reasons(flaky_day):
    p, _, _, events = flaky_day
    saved = [r for k, r in events if k == "scalp_attempt"]
    assert p.scalp_log and saved[-100:] == p.scalp_log


def test_trades_saved_before_the_backup_existed_are_added_to_it_once(tmp_path):
    store = JournalStore(tmp_path)
    _save(store, _row())
    _save(store, _row("t2", status="OPEN", net=None))
    b = tmp_path / "backup" / f"{DAY}.jsonl"
    b.unlink()
    (tmp_path / "trades.csv").unlink()
    store.refresh()
    store.refresh()
    assert [json.loads(x)["trade_id"] for x in b.read_text().splitlines()] == ["t1"]
    assert "t1" in (tmp_path / "trades.csv").read_text()


def test_a_backup_line_cut_by_a_power_loss_does_not_spoil_the_next_one(tmp_path):
    store = JournalStore(tmp_path)
    b = tmp_path / "backup" / f"{DAY}.jsonl"
    b.parent.mkdir()
    b.write_text('{"trade_id": "t0", "net')
    _save(store, _row()).write_text("")
    assert JournalStore(tmp_path).trade("t1")["net_pnl"] == 100.0
