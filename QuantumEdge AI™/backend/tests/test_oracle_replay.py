"""ORACLE replay and walk-forward (ORACLE-TECH-001 v2.0 sections 19-21, 34-37, 53)."""
import csv
import math
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from qe.p06_oracle import replay as R
from qe.p06_oracle.validation import Day, EmpiricalModel, OracleValidator

IST = timezone(timedelta(hours=5, minutes=30))


def mk(n, seed=1):
    rnd = random.Random(seed)
    out, d, px = [], date(2025, 1, 1), 24000.0
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() >= 5:
            continue
        px *= math.exp(rnd.gauss(0, 0.006))
        o, h, lo, c, p = [], [], [], [], px
        for _ in range(375):
            q = p * math.exp(rnd.gauss(0, 0.0006))
            o.append(p); c.append(q); h.append(max(p, q) * 1.0002); lo.append(min(p, q) * 0.9998); p = q
        px = p
        out.append(Day(d, o, h, lo, c))
    return out


DAYS = mk(40)


def test_replay_day_is_point_in_time():
    r = R.replay_day("NIFTY", DAYS[30], DAYS, 20)
    assert r["model_ok"] and r["train_days"] == 20
    val = [x for x in r["records"] if x["status"] == "VALIDATED"]
    assert val and all(x["created_ms"] < x["target_ms"] for x in val)
    assert {x["engine"] for x in r["records"]} == {"1M", "3M", "5M", "15M"}   # 3M rolling engine from 11 Dec 2026
    assert r["open"] is not None


def test_embargo_drops_days_before_the_session():
    a = R.replay_day("NIFTY", DAYS[30], DAYS, 100, embargo=0)
    b = R.replay_day("NIFTY", DAYS[30], DAYS, 100, embargo=3)
    assert a["train_days"] == 30 and b["train_days"] == 27


def test_leakage_guard_catches_future_training(monkeypatch):
    day = DAYS[30]

    class Leaky(OracleValidator):
        def _state(self, und):
            st = super()._state(und)
            st.model = EmpiricalModel(DAYS, day.day + timedelta(days=1), 60)   # includes the session day itself
            return st

    monkeypatch.setattr(R, "OracleValidator", Leaky)
    with pytest.raises(R.LeakageError):
        R.replay_day("NIFTY", day, DAYS, 20)


def test_walk_forward_folds_chronological_and_reproducible(tmp_path):
    cfg = dict(candidates=(5, 10), val_days=5, test_days=5)
    a = R.run_walk_forward("NIFTY", DAYS, tmp_path / "a", **cfg)
    b = R.run_walk_forward("NIFTY", DAYS, tmp_path / "b", **cfg)
    assert a["manifest"]["output_checksum_sha256"] == b["manifest"]["output_checksum_sha256"]
    assert a["manifest"]["dataset"]["checksum_sha256"] == b["manifest"]["dataset"]["checksum_sha256"]
    assert (tmp_path / "a" / "results.json").exists() and (tmp_path / "a" / "manifest.json").exists()
    prev_end = None
    for f in a["folds"]:
        assert f["validation"][1] < f["test"][0]                 # validation strictly before test
        assert prev_end is None or prev_end < f["test"][0]        # test windows never overlap
        prev_end = f["test"][1]
        assert f["chosen_train_days"] in (5, 10)
    assert a["grade"] == "INSUFFICIENT EVIDENCE"                 # fewer than 12 test windows
    assert a["manifest"]["decision_use"] is False


def test_random_walk_shows_no_skill():
    w = R.walk_forward("NIFTY", mk(12 * 5 + 15, seed=4), candidates=(5,), val_days=5, test_days=5)
    assert len(w["folds"]) >= 12
    assert w["grade"] != "EVIDENCE OF SKILL (paper research)"   # no fake skill on a random walk


def test_run_from_csv(tmp_path):
    p = tmp_path / "NIFTY_1min.csv"
    with open(p, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["time_ist", "epoch_s", "open", "high", "low", "close", "volume"])
        for d in DAYS[:15]:
            t0 = datetime(d.day.year, d.day.month, d.day.day, 9, 15, tzinfo=IST)
            for m in range(375):
                t = t0 + timedelta(minutes=m)
                w.writerow([t.strftime("%Y-%m-%d %H:%M:%S"), int(t.timestamp()), d.o[m], d.h[m], d.lo[m], d.c[m], 0])
    r = R.run_from_csv("NIFTY", str(p), str(tmp_path / "out"), {"candidates": (5,), "val_days": 3, "test_days": 3})
    assert r["n_days"] == 15 and r["folds"]
