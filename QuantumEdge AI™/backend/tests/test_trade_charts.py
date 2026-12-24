"""Payoff chart of a saved trade: built only from what the trade saved, withheld when something is missing."""
import pytest

from qe.journal_book.trade_charts import trade_payoff

T0 = 1797923460000   # 22 Dec 2026, 12:41 IST


def _trade(**kw):
    t = {"trade_id": "a", "qty": 65, "entry_value": 36.0, "entry_ms": T0 + 267, "exit_ms": T0 + 900_000, "costs": 51.02,
         "net_pnl": -941.52, "marks": [{"t": T0 + 895_000, "value": 21.95, "stop": 20.89}],
         "entry_snapshot": {"ts_ms": T0, "market": {"spot": 25280.6},
                            "legs": [{"side": "BUY", "kind": "PE", "strike": 25250.0, "expiry": "2026-12-22",
                                      "ref_bid": 35.85, "ref_ask": 36.0, "iv": 13.6172}]}}
    return {**t, **kw}


def _at(pf, S, k):
    return min(pf["points"], key=lambda p: abs(p["S"] - S))[k]


def test_long_put_uses_the_filled_price_and_the_trades_own_costs():
    pf = trade_payoff(_trade())
    assert pf["status"] == "OK"
    assert pf["max_loss"] == pytest.approx(-(36.0 * 65 + 51.02), abs=0.01)
    assert pf["breakevens"][0] == pytest.approx(25250 - 36 - 51.02 / 65, abs=0.1)
    # at the entry index level the model curve shows about the half-spread plus costs, not a made-up profit
    assert _at(pf, 25280.6, "now") == pytest.approx(-(0.075 * 65 + 51.02), abs=80)


def test_spread_adds_up_to_the_price_paid():
    s = {"ts_ms": T0, "market": {"spot": 64423.6}, "legs": [
        {"side": "BUY", "kind": "CE", "strike": 64500.0, "expiry": "2026-12-29", "ref_bid": 900.0, "ref_ask": 905.0, "iv": 15.9},
        {"side": "SELL", "kind": "CE", "strike": 65300.0, "expiry": "2026-12-29", "ref_bid": 515.0, "ref_ask": 520.0, "iv": 15.7}]}
    pf = trade_payoff(_trade(qty=30, entry_value=392.3, costs=0.0, entry_snapshot=s))
    assert pf["max_loss"] == pytest.approx(-392.3 * 30, abs=0.1)
    assert pf["max_profit"] == pytest.approx((800 - 392.3) * 30, abs=0.1)


def test_exit_index_level_only_when_it_was_saved():
    assert trade_payoff(_trade())["actual"] == {"net_pnl": -941.52, "spot": None}
    marks = [{"t": T0 + 895_000, "value": 21.95, "stop": 20.89, "spot": 25300.0}]
    assert trade_payoff(_trade(marks=marks))["actual"]["spot"] == 25300.0
    marks[0]["t"] = T0 + 100_000                              # too old to be the level at the exit
    assert trade_payoff(_trade(marks=marks))["actual"]["spot"] is None


def test_open_trade_has_no_result_and_says_costs_are_unknown():
    pf = trade_payoff(_trade(net_pnl=None, costs=None, exit_ms=None))
    assert pf["actual"] is None and pf["costs_known"] is False


def test_missing_data_withholds_the_payoff_with_a_reason():
    assert trade_payoff(_trade(entry_snapshot=None))["status"] == "NOT AVAILABLE"
    t = _trade()
    t["entry_snapshot"]["market"]["spot"] = None
    assert "not saved" in trade_payoff(t)["why"]
    t = _trade()
    t["entry_snapshot"]["legs"][0].update(ref_bid=None)        # no quote to match: expiry line stays, model line is left out
    pf = trade_payoff(t)
    assert pf["status"] == "OK" and all(p["now"] is None for p in pf["points"])


def test_model_curve_slope_agrees_with_the_saved_delta():
    """At entry the model must move with the index as the feed's own delta said (0.45 here), on expiry day too."""
    pf = trade_payoff(_trade())
    a, b = min(pf["points"], key=lambda p: abs(p["S"] - 25260)), min(pf["points"], key=lambda p: abs(p["S"] - 25300))
    assert (b["now"] - a["now"]) / (b["S"] - a["S"]) / 65 == pytest.approx(-0.45, abs=0.06)
