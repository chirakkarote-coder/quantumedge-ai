"""ORACLE multi-horizon heads (architecture of 5 Dec): targets, point in time, outputs, walk-forward."""
from __future__ import annotations

import math
import random
from datetime import date, timedelta

from qe.p06_oracle import horizons as hz
from qe.p06_oracle.validation import SESSION_MIN, Day


def make_days(n: int, seed: int = 3, drift_rule: bool = False) -> list[Day]:
    rnd = random.Random(seed)
    out, px, d = [], 20000.0, date(2025, 1, 6)
    while len(out) < n:
        if d.weekday() < 5:
            o, h, lo, c = [], [], [], []
            p = px * math.exp(rnd.gauss(0, 0.003))
            o0, last = p, 0.0
            for m in range(SESSION_MIN):
                mu = 0.6 * last if drift_rule else 0.0        # momentum only when asked (a learnable rule)
                r = rnd.gauss(mu * 0.0005, 0.0005)
                last = 1 if r > 0 else -1
                op = p
                p = p * math.exp(r)
                o.append(op); c.append(p); h.append(max(op, p) * 1.0001); lo.append(min(op, p) * 0.9999)
            o[0] = o0
            out.append(Day(d, o, h, lo, c))
            px = p
        d += timedelta(days=1)
    return out


def test_rows_are_point_in_time_and_non_overlapping():
    d = make_days(1)[0]
    for H in (1, 5, 15, 60):
        rows = hz.session_rows(d, H, prev_close=d.o[0])
        ms = [r["m"] for r in rows]
        assert all(b - a == H for a, b in zip(ms, ms[1:]))            # labels never overlap within a day
        assert ms[-1] + H <= SESSION_MIN                               # no target after 15:30
    # changing the future must not change today's features
    rows_a = hz.session_rows(d, 5, prev_close=d.o[0])
    d.c[200:] = [x * 1.05 for x in d.c[200:]]
    rows_b = hz.session_rows(d, 5, prev_close=d.o[0])
    for a, b in zip(rows_a, rows_b):
        if a["m"] <= 200:
            assert a["f"] == b["f"]


def test_insufficient_evidence_without_volatility_or_training():
    d = make_days(1)[0]
    r0 = hz.session_rows(d, 5, prev_close=None)[0]                     # m = 0: no bars, no history reference
    assert r0["missing"]
    head = hz.Head(5).fit(hz.session_rows(d, 5, prev_close=d.o[0]))    # 75 rows < MIN_TRAIN_ROWS
    f = head.forecast(hz.session_rows(d, 5, prev_close=d.o[0])[3])
    assert f["state"] == "INSUFFICIENT EVIDENCE" and f["p_up"] is None


def test_volatility_adjusted_threshold_and_forecast_record():
    days = make_days(30)
    rows = []
    for i in range(1, 30):
        rows += hz.session_rows(days[i], 5, days[i - 1].c[-1], hz.sigma_reference(days[max(0, i - 20):i]))
    head = hz.Head(5).fit(rows, use_lgbm=False)
    ys = [hz.label(r["r"], r["sigma_h"], head.k) for r in rows if r["sigma_h"] and not r["missing"]]
    assert abs(ys.count("RANGE") / len(ys) - hz.RANGE_SHARE) < 0.05
    f = head.forecast(rows[-5])
    assert f["state"] == "ISSUED"
    assert abs(f["p_up"] + f["p_down"] + f["p_range"] - 1) < 1e-3
    assert f["expected_low"] < f["spot"] < f["expected_high"]
    assert f["invalidation"]["kind"] in ("BELOW", "ABOVE", "OUTSIDE")
    assert f["decision_use"] is False and "NOT a probability" in f["confidence_note"]
    assert head.status["LGBM"].startswith("NOT RUN")
    assert f["regime_probability"].startswith("UNAVAILABLE")


def test_walk_forward_holdout_untouched_and_logit_learns_a_real_rule():
    days = make_days(70, drift_rule=True)
    res = hz.walk_forward(days, horizons=(1,), train_days=20, test_days=10, embargo=1, holdout_frac=0.15, use_lgbm=False)
    assert res["holdout"]["days"] == 10 and res["folds"] == 3
    h = res["by_horizon"]["1M"]
    assert h["LOGIT"]["log_loss"] < h["CLIM"]["log_loss"]               # momentum is learnable at 1 minute
    assert h["grade"] == "INSUFFICIENT EVIDENCE"                        # fewer than 12 test windows
    assert set(h["LOGIT"]["by_session_phase"]) <= {"OPEN (first 60 min)", "MIDDAY", "CLOSE (last 75 min)"}


def test_no_skill_on_a_pure_random_walk():
    days = make_days(60, seed=11)
    res = hz.walk_forward(days, horizons=(5,), train_days=20, test_days=10, embargo=1, holdout_frac=0.0, use_lgbm=False)
    h = res["by_horizon"]["5M"]
    assert not h["LOGIT"].get("beats_baseline")


needs_ml = __import__("pytest").mark.skipif(hz._lgbm() is None or hz._xgb() is None or hz._hmm() is None,
                                            reason="ML libraries not installed")


@needs_ml
def test_hmm_filtered_probabilities_are_point_in_time():
    days = make_days(25, drift_rule=True)
    hmm = hz.RegimeHMM().fit([hz.RegimeHMM.obs(d, None) for d in days[:20]])
    assert hmm.status == "OK"
    seq = hz.RegimeHMM.obs(days[22], None)
    full = hmm.filtered(seq)
    part = hmm.filtered(seq[:30])
    for a, b in zip(part, full[:30]):                          # later blocks never change earlier probabilities
        assert all(abs(a[k] - b[k]) < 1e-9 for k in hz.HMM_FEATURES)
    assert abs(sum(full[10].values()) - 1) < 1e-6


@needs_ml
def test_lightgbm_and_xgboost_heads_with_regime_probabilities():
    days = make_days(60, drift_rule=True)
    res = hz.walk_forward(days, horizons=(5,), train_days=25, test_days=10, embargo=1, holdout_frac=0.0)
    h = res["by_horizon"]["5M"]
    assert h["model_status"]["LGBM"] == "OK" and h["model_status"]["XGB"] == "OK" and h["model_status"]["HMM"] == "OK"
    assert h["LGBM"]["n"] == h["CLIM"]["n"] == h["XGB"]["n"]
    rows = hz.session_rows(days[-1], 5, days[-2].c[-1], hz.sigma_reference(days[-21:-1]))
    hmm = hz.RegimeHMM().fit([hz.RegimeHMM.obs(d, None) for d in days[:40]])
    hz.add_hmm(rows, hmm.filtered(hz.RegimeHMM.obs(days[-1], None)))
    head = hz.Head(5).fit([r for d0, d1 in zip(days[19:58], days[20:59]) for r in hz.session_rows(d1, 5, d0.c[-1], None) if True])
    f = head.forecast(rows[20], model="LGBM")
    assert f["state"] in ("ISSUED", "INSUFFICIENT EVIDENCE")
    if f["state"] == "ISSUED":
        assert set(f["regime_probability"]) == set(hz.HMM_STATES)
