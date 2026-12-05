"""Statutory rates in the charges table that have a published source."""
from qe.config import load_config
from qe.p07_strategy.costs import order_cost


def test_option_stt_is_015_pct_from_april_2026():
    cfg = load_config()
    assert cfg.costs["stt_sell_pct"] == 0.15
    b = order_cost(cfg, "SELL", 100.0, 65)          # 6,500 premium turnover
    assert round(b.stt, 4) == 9.75
    assert order_cost(cfg, "BUY", 100.0, 65).stt == 0.0
