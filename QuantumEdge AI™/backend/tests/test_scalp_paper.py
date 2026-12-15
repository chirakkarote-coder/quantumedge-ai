"""Manoj 4 Dec 2026: scalping triggers may place PAPER trades, labelled UNVALIDATED, through the normal gates."""
import copy
from datetime import date

from qe.config import get_config
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession


def _scalps_any_regime():
    """The synthetic sideways day is Choppy; scalp regime gates (on since 15 Dec 2026) would block every
    scalp, so these mechanics tests switch them off."""
    c = copy.deepcopy(get_config())
    c["entry_filters"]["scalp_regime_gates"] = False
    return c


def test_scalp_triggers_place_unvalidated_paper_trades(monkeypatch):
    monkeypatch.setenv("QE_SCALP_PAPER", "0")
    sim = SimSession(date(2026, 12, 4), seed=4, script="sideways")
    p = Platform(_scalps_any_regime(), sim.universe, date(2026, 12, 4), deterministic_seed="t", allow_synthetic=True)
    assert p.scalp_paper is False
    monkeypatch.setenv("QE_SCALP_PAPER", "1")
    p = Platform(_scalps_any_regime(), sim.universe, date(2026, 12, 4), deterministic_seed="t", allow_synthetic=True)
    assert p.scalp_paper and p.lock.engaged                     # live execution stays locked
    for ts, k, it in sim.events():
        p.step(ts, k, it)
    assert p.scalp_log, "triggers were considered"
    for r in p.scalp_log:
        assert r["outcome"] in ("ORDERED", "NOT_ENTERED") and (r["outcome"] == "ORDERED") == (not r["reasons"])
    scalps = [t for t in p.trade_records() if t.get("entry_trigger") == "SCALP_TRIGGER"]
    assert scalps and len(scalps) == sum(r["outcome"] == "ORDERED" for r in p.scalp_log)
    for t in scalps:
        assert t["validation"].startswith("UNVALIDATED") and t["engine_id"] == "SCALPING"
    # only setups rated ELIGIBLE FOR VALIDATION may trade
    assert all(r["outcome"] != "ORDERED" for r in p.scalp_log if any(x.startswith("SCALP_PERMISSION") for x in r["reasons"]))
