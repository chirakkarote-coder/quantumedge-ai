import math
import random

from qe.p06_oracle.oracle import CAL_MIN, Oracle


def _run(true_scale: float, n: int = 400, seed: int = 1):
    """Feed forecasts whose real moves are `true_scale` times the model's sigma; return the oracle."""
    rnd = random.Random(seed)
    ids = iter(range(10**9))
    o = Oracle(lambda ms: f"f{next(ids)}")
    closes = [100 * math.exp(0.001 * math.sin(i)) for i in range(40)]
    spot, t = 100.0, 0
    for _ in range(n):
        fcs = o.forecast("NIFTY", t, spot, closes, 12.0, 300)
        v1 = next(v for v in fcs if v.horizon == "1")
        t += 60_000
        spot = spot * math.exp(rnd.gauss(0, v1.sigma_h * true_scale))
        o.mark_to_market("NIFTY", t, spot)
    return o


def test_no_calibration_before_enough_checks():
    o = _run(1.0, n=CAL_MIN - 5)
    v = next(v for v in o.latest("NIFTY") if v.horizon == "1")
    assert v.calibrated["status"] == "COLLECTING" and "p10" not in v.calibrated


def test_calibration_narrows_an_over_wide_band_and_keeps_coverage():
    o = _run(0.5)
    v = next(v for v in o.latest("NIFTY") if v.horizon == "1")
    c = v.calibrated
    assert c["status"] == "CALIBRATED_IN_SESSION" and 0.35 <= c["k"] < 0.7
    assert c["p90"] - c["p10"] < v.p90 - v.p10           # narrower than raw
    s = o.tracker.summary()["1"]
    assert s["coverage_80"] > 0.95                         # raw band was too wide
    assert 0.7 <= s["coverage_80_cal"] <= 0.9              # calibrated band catches about 80%
    assert 0.4 <= s["coverage_50_cal"] <= 0.6
    assert s["width_80_cal"] < s["width_80_raw_same"]


def test_calibration_widens_an_over_confident_band():
    o = _run(1.6, seed=3)
    v = next(v for v in o.latest("NIFTY") if v.horizon == "1")
    assert v.calibrated["k"] > 1.3
    assert v.calibrated["p90"] - v.calibrated["p10"] > v.p90 - v.p10


def test_raw_quantiles_unchanged_for_strategies():
    o = _run(0.5, n=60)
    v = next(v for v in o.latest("NIFTY") if v.horizon == "1")
    z = math.log(v.p90 / v.spot) / v.sigma_h
    assert abs(z - 1.2816) < 0.01
