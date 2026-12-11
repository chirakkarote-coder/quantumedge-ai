"""ORACLE validation engine: frozen opening forecast, independent rolling engines, actuals only after the target."""
import json
import math
import random
from datetime import date, datetime, timedelta

from qe.common.clock import IST
from qe.p06_oracle import validation as ov

SESSION = date(2026, 12, 4)


def _day_rows(d, rnd, start):
    rows, p = [], start
    t0 = int(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp())
    for m in range(375):
        o = p
        p = p * math.exp(rnd.gauss(0, 0.0006))
        rows.append((t0 + 60 * m, o, max(o, p) + 1, min(o, p) - 1, p))
    return rows, p


def _history(n=25, seed=1, include_session=True):
    rnd, rows, p = random.Random(seed), [], 25000.0
    d = SESSION - timedelta(days=40)
    while d <= SESSION:
        if d.weekday() < 5 and (include_session or d < SESSION):
            r, p = _day_rows(d, rnd, p * math.exp(rnd.gauss(0, 0.003)))
            rows += r
        d += timedelta(days=1)
    return ov.days_from_rows(rows)


def _session(v, seed=7, skip=()):
    rnd = random.Random(seed)
    o = ov._open_ms(SESSION)
    p = 25100.0
    v.on_open("NIFTY", o + 1000, p, 20, False)
    for m in range(1, 376):
        o_ = p
        p = p * math.exp(rnd.gauss(0, 0.0006))
        if m in skip:
            continue
        v.on_bar("NIFTY", o + m * 60_000, p, max(o_, p) + 1, min(o_, p) - 1, 20, False)
    return v


def test_model_uses_only_days_before_the_session():
    days = _history()
    assert days[-1].day == SESSION                                   # today's rows are in the file...
    m = ov.EmpiricalModel(days, SESSION)
    assert m.ok and all(d.day < SESSION for d in m.days)             # ...but never in the model


def test_open_snapshot_frozen_and_paths_to_close():
    v = ov.OracleValidator(SESSION, history=lambda u: _history())
    _session(v)
    s = v.u["NIFTY"].snapshot
    assert s["status"] == "FROZEN" and s["origin"] == "LIVE"
    assert abs(s["p_up"] + s["p_down"] + s["p_sideways"] - 1) < 1e-6
    assert [len(s["paths"][k]) for k in ("1", "5", "15")] == [375, 75, 25]
    assert abs(sum(x["probability"] for x in s["scenarios"]) - 1) < 1e-3
    view = v.view("NIFTY")
    assert all(r["status"] == "VALIDATED" for r in view["open_paths"]["5"])


def test_rolling_engines_count_targets_and_validation():
    v = _session(ov.OracleValidator(SESSION, history=lambda u: _history()))
    st = v.u["NIFTY"]
    recs = [st.recs[f] for f in st.order]
    by = {e: [r for r in recs if r["engine"] == e] for e in ("1M", "5M", "15M")}
    assert [len(by[e]) for e in by] == [375, 75, 25]                # one per boundary, none past 15:30
    assert all(r["target_ms"] <= v.close_ms for r in recs)
    assert all(r["status"] == "VALIDATED" for r in recs)
    for r in recs:
        assert r["validated_ms"] >= r["target_ms"]                   # actual attached only after the target closed
        assert abs(sum(r["p"].values()) - 1) < 1e-3
    sc = st.scorecard
    assert sc and sc["grade"] == "INSUFFICIENT EVIDENCE" and sc["rolling"]["1M"]["validated"] == 375
    assert 0 <= sc["rolling"]["5M"]["brier"] <= 2


def test_missing_bar_is_not_fabricated():
    v = _session(ov.OracleValidator(SESSION, history=lambda u: _history()), skip=(30,))
    st = v.u["NIFTY"]
    miss = [st.recs[f] for f in st.order if st.recs[f]["target_ms"] == ov._open_ms(SESSION) + 30 * 60_000]
    assert miss and all(r["status"] == "ACTUAL_UNAVAILABLE" and "actual" not in r for r in miss)


def test_restart_keeps_issued_forecasts_unchanged(tmp_path):
    root = lambda u: tmp_path / u  # noqa: E731
    v1 = ov.OracleValidator(SESSION, history=lambda u: _history(), store_root=root)
    o = ov._open_ms(SESSION)
    v1.on_open("NIFTY", o + 1000, 25100.0, 20, False)
    for m in range(1, 31):
        v1.on_bar("NIFTY", o + m * 60_000, 25100.0 + m, 25102.0 + m, 25098.0 + m, 20, False)
    snap1 = json.loads((tmp_path / "NIFTY" / "open_snapshot.json").read_text())
    n1 = len((tmp_path / "NIFTY" / "forecasts.jsonl").read_text().splitlines())
    # restart: a different opening price must not replace the frozen snapshot, and nothing is re-issued
    v2 = ov.OracleValidator(SESSION, history=lambda u: _history(seed=9), store_root=root)
    v2.on_open("NIFTY", o + 1000, 99999.0, 5, True)
    for m in range(1, 31):
        v2.on_bar("NIFTY", o + m * 60_000, 25100.0 + m, 25102.0 + m, 25098.0 + m, 20, True)
    assert v2.u["NIFTY"].snapshot == snap1
    assert len((tmp_path / "NIFTY" / "forecasts.jsonl").read_text().splitlines()) == n1
    assert v2.u["NIFTY"].recs[v1.u["NIFTY"].order[0]]["predicted_price"] == v1.u["NIFTY"].recs[v1.u["NIFTY"].order[0]]["predicted_price"]


def test_unavailable_without_history():
    v = ov.OracleValidator(SESSION, history=lambda u: [])
    v.on_open("NIFTY", ov._open_ms(SESSION) + 1000, 25100.0, None, False)
    view = v.view("NIFTY")
    assert view["open"]["status"] == "UNAVAILABLE" and view["engines"]["1M"]["latest"] is None


def test_3m_engine_issues_and_validates():
    """11 Dec 2026: the scorecard showed 3M NOT COMPUTED; the empirical model now runs a 3M rolling engine."""
    v = _session(ov.OracleValidator(SESSION, history=lambda u: _history()))
    recs = [r for r in v._state("NIFTY").recs.values() if r["engine"] == "3M"]
    assert len(recs) >= 100 and all(r["target_ms"] - r["created_ms"] == 180_000 for r in recs)
    assert any(r["status"] == "VALIDATED" for r in recs)
    assert "3M" in v.view("NIFTY")["engines"]
