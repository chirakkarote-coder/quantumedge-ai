"""360-degree trade review (9 Dec 2026): numbers come only from the saved trade; tags are fixed rules."""
from qe.journal_book.review360 import review_all, review_trade, to_csv


def _trade(**kw):
    t = {
        "trade_id": "t1", "day": "2026-12-09", "source": "LIVE_PAPER", "status": "CLOSED", "underlying": "NIFTY",
        "strategy_id": "SC05", "engine_id": "SCALPING", "direction": -1, "qty": 130, "entry_ms": 1796798940257,
        "exit_ms": 1796799042269, "held_min": 1.7, "entry_value": 153.15, "exit_value": 148.4, "initial_stop": 148.63,
        "target": 159.94, "R": 4.52, "risk_rupees": 587.6, "gross_pnl": -617.5, "costs": 92.99, "net_pnl": -710.49,
        "mfe": 1.2, "mae": -4.8, "exit_reason": "EXIT_HARD_STOP",
        "marks": [{"t": 1796798950000, "value": 154.0}, {"t": 1796799030000, "value": 148.4}],
        "entry_snapshot": {
            "regime": {"code": 20, "name": "Choppy / Whipsaw", "confidence": 0.77,
                       "dimensions": {"momentum": "WEAKENING", "options_suitability": "UNSUITABLE", "behaviour": "WHIPSAW"}},
            "market": {"spot": 25918.45, "vwap": 25935.68, "adx": 10.4, "rvol": 0.31},
            "legs": [{"expiry": "2026-12-15", "lot_size": 65, "delta": -0.47}],
            "oracle": {"5M": {"direction": "DOWN"}, "15M": {"direction": "DOWN"}},
            "checklist": [{"key": "trend", "label": "Trend alignment", "pass": False},
                          {"key": "volume", "label": "Volume", "pass": False}, {"key": "regime", "pass": True}],
        },
    }
    t.update(kw)
    return t


def test_loser_numbers_and_tags():
    r = review_trade(_trade())
    assert r["outcome"]["result"] == "LOSS"
    assert r["plan"]["R_pct_of_premium"] == 3.0
    assert r["plan"]["costs_pct_of_risk"] == 15.8
    assert r["id"]["lots"] == 2 and r["timing"]["days_to_expiry"] == 6
    for k in ("COSTS_HEAVY", "TIGHT_STOP", "CHOPPY_REGIME", "OPTIONS_UNSUITABLE", "LOW_PARTICIPATION", "WEAK_TREND",
              "MOMENTUM_WEAKENING", "CHECKS_FAILED_2PLUS", "AGAINST_TREND_CHECK", "STOP_SLIPPED"):
        assert k in r["tags"], k
    assert "AGAINST_ORACLE" not in r["tags"]           # ORACLE agreed (DOWN) with the PE
    assert r["outcome"]["capture_of_peak"] is None      # never 0.25R in favour


def test_winner_cut_early_and_summary():
    w = _trade(trade_id="w", entry_ms=1796798000000, net_pnl=271.0, gross_pnl=344.5, costs=73.5, qty=65,
               risk_rupees=551.85, R=8.49, mfe=10.7, exit_reason="EXIT_RATCHET_STOP")
    l = _trade(trade_id="l", entry_ms=1796798300000)
    out = review_all([l, w])
    rw = next(t for t in out["trades"] if t["id"]["trade_id"] == "w")
    assert "WINNER_CUT_EARLY" in rw["tags"]
    rl = next(t for t in out["trades"] if t["id"]["trade_id"] == "l")
    assert "QUICK_RE_ENTRY" in rl["tags"]               # 5 minutes after the earlier same-direction trade
    s = out["summary"]
    assert s["wins"] == 1 and s["losses"] == 1 and s["sample"] == "SMALL SAMPLE"
    assert s["payoff_ratio"] == round(271.0 / 710.49, 2)
    csv = to_csv(out["trades"])
    assert csv.splitlines()[0].startswith("trade_id,day,source") and len(csv.splitlines()) == 3


def test_missing_snapshot_is_not_invented():
    r = review_trade({"trade_id": "x", "status": "OPEN", "direction": 1})
    assert r["outcome"]["result"] == "OPEN" and r["plan"]["R_points"] is None and r["market"]["adx"] is None


def test_daily_report_groups_by_day():
    from qe.journal_book.review360 import daily_report
    a = _trade(trade_id="a")
    b = _trade(trade_id="b", day="2026-12-08", net_pnl=500.0, gross_pnl=590.0)
    r = daily_report([a, b])
    assert [d["day"] for d in r["days"]] == ["2026-12-08", "2026-12-09"]
    assert r["day"] == "2026-12-09" and r["days"][-1]["cumulative_net"] == round(500.0 - 710.49, 2)
    assert r["report"]["summary"]["closed"] == 1 and r["report"]["by_exit"][0]["key"] == "EXIT_HARD_STOP"
    assert daily_report([a, b], "2026-12-08")["report"]["trades"][0]["id"]["trade_id"] == "b"
