"""Trading rework (9 Dec 2026): reconciliation recomputes from saved fills; Orders & Fills and Decisions read saved
records; nothing is guessed for trades saved before fills were kept."""
from datetime import date

from qe.config import get_config
from qe.journal_book.reconcile_book import check_trade, from_fills, reconcile_all, to_csv
from qe.journal_book.rows import ratchet_index, trade_row
from qe.journal_book.store import JournalStore
from qe.journal_book.trading import decisions_view, exit_timeline, orders_view
from qe.p07_strategy.costs import order_cost
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession

CFG = get_config()
COSTF = lambda side, px, q: order_cost(CFG, side, px, q).to_dict()  # noqa: E731
VER = CFG.costs["version"]


def _fill(purpose, side, qty, px, iid="NSE_OPT_X", fid="f"):
    return {"fill_id": fid, "order_id": "o-" + purpose, "trade_id": "a", "purpose": purpose, "instrument_id": iid, "side": side,
            "qty": qty, "price": px, "fill_ms": 1, "quote": {"bid": px - 0.5, "ask": px + 0.5, "provenance": "REAL"}, "quote_age_ms": 800}


def _with_fills(**kw):
    fills = [_fill("ENTRY", "BUY", 65, 150.0, fid="f1"), _fill("EXIT", "SELL", 65, 160.0, fid="f2")]
    led = from_fills(fills, COSTF)
    c = led["costs"]
    t = {"trade_id": "a", "day": "2026-12-09", "source": "LIVE_PAPER", "status": "CLOSED", "qty": 65, "entry_value": 150.0,
         "exit_value": 160.0, "gross_pnl": 650.0, "costs": c["total"], "net_pnl": round(650 - c["total"], 2),
         "cost_detail": {**c, "version": VER}, "fills": fills, "run_key": "r1",
         "orders": [{"order_id": "o-ENTRY", "purpose": "ENTRY", "status": "FILLED", "created_ms": 0, "legs": [{"instrument_id": "NSE_OPT_X", "side": "BUY", "qty": 65, "filled": 65}]},
                    {"order_id": "o-EXIT", "purpose": "EXIT", "status": "FILLED", "created_ms": 1, "legs": [{"instrument_id": "NSE_OPT_X", "side": "SELL", "qty": 65, "filled": 65}]}]}
    t.update(kw)
    return t


def test_fills_based_trade_is_matched_and_mismatch_shows_difference():
    r = check_trade(_with_fills(), COSTF, VER)
    assert r["overall"] == "MATCHED", r["checks"]
    assert {c["check"]: c["status"] for c in r["checks"]} == {"Quantity": "PASS", "Price": "PASS", "Costs": "PASS", "Ledger": "PASS"}
    bad = check_trade(_with_fills(gross_pnl=700.0), COSTF, VER)
    assert bad["overall"] == "MISMATCH" and bad["difference"] and "Price" in bad["failure_reason"]


def test_short_leg_sign_and_open_quantity():
    fills = [_fill("ENTRY", "SELL", 30, 100.0, "B"), _fill("EXIT", "BUY", 30, 90.0, "B")]
    assert from_fills(fills)["gross_pnl"] == 300.0
    led = from_fills(fills[:1])
    assert led["any_open"] and led["net_pnl"] is None
    r = check_trade(_with_fills(fills=[_fill("ENTRY", "BUY", 65, 150.0)]), COSTF, VER)
    assert r["overall"] == "MISMATCH" and next(c for c in r["checks"] if c["check"] == "Quantity")["status"] == "FAIL"


def test_old_trade_without_fills_is_not_checkable_but_arithmetic_still_runs():
    t = _with_fills()
    t.pop("fills")
    r = check_trade(t, COSTF, VER)
    assert r["overall"] == "NOT CHECKABLE" and "ledger unavailable" in r["failure_reason"]
    assert next(c for c in r["checks"] if c["check"] == "Price")["status"] == "PASS"
    t["net_pnl"] = 1.0
    assert check_trade(t, COSTF, VER)["overall"] == "MISMATCH"


def test_open_interrupted_session_total_and_csv():
    out = reconcile_all([_with_fills(), _with_fills(trade_id="o", status="OPEN", net_pnl=None),
                         _with_fills(trade_id="i", status="INTERRUPTED", net_pnl=None, day="2026-12-08")],
                        "r1", round(650 - from_fills(_with_fills()["fills"], COSTF)["costs"]["total"], 2), "2026-12-09",
                        COSTF, VER, engine_closed=["a"])
    assert out["counts"] == {"MATCHED": 1, "OPEN": 1, "INTERRUPTED": 1}
    assert out["session_check"]["status"] == "PASS"
    assert [d["status"] for d in out["days"]] == ["OPEN", "INCOMPLETE"]
    assert out["broker"]["status"] == "NOT APPLICABLE"
    miss = reconcile_all([_with_fills()], "r1", 0.0, "2026-12-09", COSTF, VER, engine_closed=["a", "zzz"])
    assert miss["session_check"]["status"] == "FAIL" and miss["missing_from_journal"] == ["zzz"]
    head = to_csv(out).splitlines()[0]
    assert head.startswith("trade_id,session,day") and "Broker" in head and "failure_reason" in head


def test_orders_view_and_decisions_view():
    ov = orders_view([_with_fills(), {"trade_id": "old"}], {"ENTRY": 10_000, "EXIT": 5_000})
    assert ov["kpi"]["orders"] == 2 and ov["kpi"]["fill_rate"] == 1.0 and ov["kpi"]["fills"] == 2
    assert ov["kpi"]["avg_slippage_pts"] == 0.0 and ov["orders"][0]["fills"][0]["data_label"] == "REAL"
    assert ov["no_evidence"][0]["trade_id"] == "old"
    ev = [{"kind": "selection", "correlation_id": "c1", "decision": "NO_TRADE", "no_trade_reasons": ["STR_NO_CANDIDATE"], "ts_ms": 1, "underlying": "NIFTY"},
          {"kind": "selection", "correlation_id": "c2", "decision": "SELECTED", "ts_ms": 2, "underlying": "NIFTY"},
          {"kind": "decision", "correlation_id": "c2", "type": "SUPERVISOR", "outcome": "NO_TRADE", "reason_codes": ["SUP_REENTRY_BLOCK"], "ts_ms": 2},
          {"kind": "selection", "correlation_id": "c3", "decision": "SELECTED", "ts_ms": 3, "underlying": "NIFTY"},
          {"kind": "decision", "correlation_id": "c3", "type": "ENTRY", "outcome": "ENTRY_VALID", "reason_codes": [], "ts_ms": 3},
          {"kind": "decision", "correlation_id": "c3", "type": "RISK", "outcome": "REJECTED", "reason_codes": ["RSK_DAILY"], "ts_ms": 3},
          {"kind": "selection", "correlation_id": "c4", "decision": "SELECTED", "ts_ms": 4, "underlying": "NIFTY"}]
    dv = decisions_view(ev, [_with_fills(correlation_id="c4")])
    cats = {r["correlation_id"]: r["category"] for r in dv["rows"]}
    assert cats == {"c1": "NO_SETUP", "c2": "BLOCKED_REENTRY", "c3": "REJECTED_RISK", "c4": "ENTERED"}
    assert dict(dv["top_reasons"])["RSK_DAILY"] == 1
    tl = [e["event"] for e in exit_timeline(_with_fills(entry_ms=1, exit_ms=5, exit_event={"ts_ms": 1, "reason": "EXIT_TARGET"}))]
    assert tl.index("Exit condition met") < tl.index("Exit decision → paper exit order") and "Exit fill" in tl and tl[-1] == "Position closed"


def test_engine_trades_saved_with_fills_reconcile_and_decisions_are_logged(tmp_path):
    """Real engine output (synthetic staircase day): rows carry orders and fills, every closed trade reconciles
    against its own fills, the session total matches, and the decision hook logs every evaluation."""
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=375)
    p = Platform(CFG, sim.universe, d, deterministic_seed="t/recon", allow_synthetic=True)
    store = JournalStore(tmp_path)
    p.on_event = lambda kind, rec: store.append_event(d.isoformat(), {**rec, "kind": kind, "run_key": "run", "source": "LIVE_PAPER"})
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
    rat = ratchet_index(p)
    rows = [{**r, "day": d.isoformat(), "source": "LIVE_PAPER", "run_key": "run"} for r in (trade_row(p, t, rat) for t in p.trades.values()) if r]
    closed = [r for r in rows if r["net_pnl"] is not None]
    assert closed and all(r["fills"] and r["orders"] and r["correlation_id"] for r in closed)
    out = reconcile_all(rows, "run", float(p.risk.book.realised_today), d.isoformat(), COSTF, VER,
                        engine_closed=[t for t, x in p.trades.items() if x.status == "CLOSED"])
    for r in out["trades"]:
        if r["status"] == "CLOSED":
            assert r["overall"] == "MATCHED", r["checks"]
    assert out["session_check"]["status"] == "PASS", out["session_check"]
    ev = store.events(d.isoformat())
    assert sum(1 for e in ev if e["kind"] == "selection") >= 50
    dv = decisions_view(ev, rows)
    assert dv["counts"]["ENTERED"] == len({r["correlation_id"] for r in rows})
    assert p.lock.engaged
