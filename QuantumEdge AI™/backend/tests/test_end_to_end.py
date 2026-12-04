"""End-to-end runs of the whole decision chain (spec 14.2 acceptance scenarios,
on SYNTHETIC data; the real acceptance needs 20 recorded sessions)."""
from datetime import date

import pytest

from qe.config import get_config
from qe.p11_learning.journal import learning_eligibility
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession


def run(script, minutes=375, seed=7):
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=seed, script=script, minutes=minutes)
    p = Platform(get_config(), sim.universe, d, deterministic_seed=f"t/{script}/{seed}", allow_synthetic=True)
    p.run(sim.events())
    return p


@pytest.fixture(scope="module")
def staircase():
    return run("staircase")


def test_full_lifecycle_runs_and_reconciles(staircase):
    p = staircase
    assert p.lock.engaged
    assert len(p.selections) > 100
    assert p.trades, "expected at least one paper trade on the staircase day"
    for t in p.trades.values():
        assert t.status in ("CLOSED", "UNFILLED")
        if t.status == "CLOSED":
            rec = t.record["reconciliation"]
            assert rec["invariant_ok"] and all(l["open_qty"] == 0 for l in rec["legs"])
            assert t.record["net_pnl"] is not None
            # Synthetic data can never become verified learning (scenario I).
            assert t.record["learning"]["eligible"] is False
            kinds = [s["stage"] for s in p.journal.lifecycle(t.record["correlation_id"])]
            # A scalping-trigger trade starts from the 1-minute setup; it references the 5-minute regime and
            # forecasts by id (selection.regime_ts / forecast_ids) instead of re-publishing them.
            pre = () if t.record.get("entry_trigger") == "SCALP_TRIGGER" else ("feature", "regime", "forecast")
            for stage in pre + ("candidate", "selection", "decision",
                                "authorisation", "order", "fill", "position", "exit", "reconciled"):
                assert stage in kinds, stage


def test_no_trade_is_explained(staircase):
    for nt in staircase.no_trades:
        assert nt["no_trade_reasons"], nt


def test_choppy_day_trades_nothing_scenario_d():
    p = run("choppy", minutes=180)
    assert not [t for t in p.trades.values() if t.status == "CLOSED"]
    reasons = {r for nt in p.no_trades for r in nt["no_trade_reasons"]}
    assert reasons


def test_replay_is_deterministic():
    a = run("mixed", minutes=150, seed=3)
    b = run("mixed", minutes=150, seed=3)
    assert a.journal.fingerprint() == b.journal.fingerprint()


def test_learning_eligibility_rules():
    good = {"status": "CLOSED", "provenance": "REAL", "snapshot_refs": {"regime_ts": 1}}
    assert learning_eligibility(good)["eligible"]
    assert not learning_eligibility({**good, "exit_label": "ESTIMATED_EXIT"})["eligible"]
    assert not learning_eligibility({**good, "status": "PARTIALLY_RECONCILED"})["eligible"]
