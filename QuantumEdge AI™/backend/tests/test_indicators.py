import pytest

from qe.p04_features import indicators as ind
from qe.p04_features.features import piecewise


def test_ema_of_constant_is_constant():
    assert ind.ema([5.0] * 30, 9)[-1] == pytest.approx(5.0)


def test_rsi_all_gains_is_100():
    assert ind.rsi([float(i) for i in range(1, 40)], 14)[-1] == pytest.approx(100.0)


def test_rsi_warmup_is_none_not_zero():
    r = ind.rsi([1.0, 2.0, 3.0], 14)
    assert r == [None, None, None]


def test_atr_constant_range():
    h = [11.0] * 30
    l = [9.0] * 30
    c = [10.0] * 30
    assert ind.atr(h, l, c, 14)[-1] == pytest.approx(2.0)


def test_efficiency_ratio_straight_line_is_one():
    assert ind.efficiency_ratio([float(i) for i in range(20)], 10)[-1] == pytest.approx(1.0)


def test_piecewise_rsi_rule():
    pts = [(20, -10), (30, -6), (50, 0), (70, 6), (80, 10)]
    assert piecewise(50, pts) == 0
    assert piecewise(60, pts) == pytest.approx(3)
    assert piecewise(95, pts) == 10
