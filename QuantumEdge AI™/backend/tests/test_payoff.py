from qe.p07_strategy.payoff import payoff_profile

NOW = 1796280000000  # 2026-12-03 during the session


def test_long_call_payoff_breakeven_and_max_loss():
    legs = [{"side": "BUY", "kind": "CE", "strike": 24000, "expiry": "2026-12-09",
             "entry": 100.0, "mid": 99.5, "iv": 12.0}]
    pf = payoff_profile(legs, qty=75, spot=24000, now_ms=NOW, costs=75.0)
    assert pf["max_loss"] == -(100 * 75 + 75)
    assert pf["max_profit"] is None                       # unlimited
    assert abs(pf["breakevens"][0] - (24000 + 100 + 1)) < 5
    # The model curve is calibrated: at spot it shows only the spread and costs.
    at = min(pf["points"], key=lambda p: abs(p["S"] - 24000))
    assert -200 < at["now"] < 0


def test_bull_call_spread_is_capped():
    legs = [{"side": "BUY", "kind": "CE", "strike": 24000, "expiry": "2026-12-09", "entry": 120.0, "mid": 119.5, "iv": 12.0},
            {"side": "SELL", "kind": "CE", "strike": 24100, "expiry": "2026-12-09", "entry": 70.0, "mid": 70.5, "iv": 12.0}]
    pf = payoff_profile(legs, qty=75, spot=24000, now_ms=NOW)
    assert pf["max_loss"] == -50 * 75
    assert pf["max_profit"] == 50 * 75                     # width 100 - debit 50
