"""ORACLE error intelligence, independent models, ensemble, calibration and Meta-ORACLE (v2.0 Parts XIV-XVIII)."""
import math
import random
from datetime import date, timedelta

from qe.p06_oracle import ensemble as E
from qe.p06_oracle.validation import Day, classify_error
from test_oracle_replay import mk


def test_classify_error_rules():
    base = {"threshold_pct": 0.02, "spot": 100.0, "predicted_low": 99.9, "predicted_high": 100.1,
            "inputs": {"bucket_samples": 200}, "regime": 2}
    ok = classify_error({**base, "actual": 100.05, "actual_high": 100.06, "actual_low": 99.99,
                         "predicted_direction": "UP", "actual_direction": "UP", "p": {"UP": .5, "SIDEWAYS": .3, "DOWN": .2}}, 2)
    assert ok["verdict"] == "CORRECT" and ok["classes"] == []
    rev = classify_error({**base, "actual": 99.5, "actual_high": 100.0, "actual_low": 99.5,
                          "predicted_direction": "UP", "actual_direction": "DOWN", "p": {"UP": .7, "SIDEWAYS": .2, "DOWN": .1}}, 2)
    assert {"DIRECTION", "REVERSAL", "MAGNITUDE", "VOLATILITY", "PROBABILITY_CALIBRATION"} <= set(rev["classes"])
    assert rev["verdict"].startswith("POORLY CALIBRATED")
    reg = classify_error({**base, "actual": 99.95, "actual_high": 100.0, "actual_low": 99.95,
                          "predicted_direction": "UP", "actual_direction": "DOWN", "p": {"UP": .4, "SIDEWAYS": .3, "DOWN": .3}}, 8)
    assert "REGIME" in reg["classes"] and reg["verdict"].startswith("REGIME CHANGE")
    tim = classify_error({**base, "actual": 99.97, "actual_high": 100.05, "actual_low": 99.97,
                          "predicted_direction": "UP", "actual_direction": "DOWN", "p": {"UP": .4, "SIDEWAYS": .3, "DOWN": .3}}, 2)
    assert "TIMING" in tim["classes"]


def test_rows_are_point_in_time():
    d = mk(1)[0]
    for r in E.day_rows(d)[:200]:
        # features never use the target: changing future prices leaves features unchanged
        assert r["m"] + r["H"] <= 375
    d2 = Day(d.day, list(d.o), list(d.h), list(d.lo), list(d.c))
    d2.c[200:] = [x * 1.05 for x in d2.c[200:]]
    a = [r for r in E.day_rows(d) if r["m"] <= 199 - 1 and r["m"] + r["H"] <= 199]
    b = [r for r in E.day_rows(d2) if r["m"] <= 199 - 1 and r["m"] + r["H"] <= 199]
    assert [(x["prev"], x["rv"], x["ropen"]) for x in a] == [(x["prev"], x["rv"], x["ropen"]) for x in b]


def test_pool_and_weights():
    ps = {m: {"UP": .5, "SIDEWAYS": .3, "DOWN": .2} for m in E.MODELS}
    p = E.pool(ps, {"CLIM": .5, "EMP": .5, "VOL": 0, "TREND": 0})
    assert abs(sum(p.values()) - 1) < 1e-9 and abs(p["UP"] - .5) < 1e-9
    assert len(E.WEIGHT_GRID) == 35


def _vol_clustered(n, seed=3):
    """Days whose volatility differs a lot from day to day: the VOL model should find real information."""
    rnd = random.Random(seed)
    out, d, px = [], date(2025, 1, 1), 24000.0
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        sig = rnd.choice((0.0002, 0.0006, 0.0015))
        o, h, lo, c, p = [], [], [], [], px
        for _ in range(375):
            q = p * math.exp(rnd.gauss(0, sig))
            o.append(p); c.append(q); h.append(max(p, q)); lo.append(min(p, q)); p = q
        px = p
        out.append(Day(d, o, h, lo, c))
    return out


def test_vol_model_beats_base_rate_when_volatility_carries_information():
    days = _vol_clustered(60)
    folds = [{"val": (20 + 10 * i, 25 + 10 * i), "test": (25 + 10 * i, 30 + 10 * i)} for i in range(4)]
    res = E.research(days, folds, train_days=20)
    v5 = res["by_horizon"]["5M"]
    assert v5["VOL"]["log_loss"] < v5["CLIM"]["log_loss"]
    assert v5["ENSEMBLE_CAL"]["log_loss"] < v5["CLIM"]["log_loss"]
    assert v5["VOL"].get("beats_baseline") is True
