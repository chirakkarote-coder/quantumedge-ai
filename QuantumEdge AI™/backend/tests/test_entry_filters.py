"""Optional entry filters (9 Dec 2026): off by default; each switch rejects with its own reason code."""
import copy
from datetime import date
from types import SimpleNamespace

from qe.config import get_config, load_config
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession
from tests.helpers import ms


def _platform(cfg=None):
    sim = SimSession(date(2026, 12, 4), seed=4, script="sideways")
    return Platform(cfg or get_config(), sim.universe, date(2026, 12, 4), deterministic_seed="t", allow_synthetic=True), sim


def _with(**kw):
    c = copy.deepcopy(get_config())
    c["entry_filters"].update(kw)
    return c


def test_filters_off_by_default_and_block_on():
    cfg = load_config()
    f = cfg["entry_filters"]
    assert not f["scalp_regime_gates"] and not f["move_spent_enabled"]
    assert f["scalp_expiry_cutoff"] is True                              # on since 9 Dec 2026
    assert cfg["supervisor"]["reentry_block_enabled"] is True          # switched on by Manoj, 9 Dec 2026
    p, _ = _platform()
    p.supervisor.recent = [{"underlying": "NIFTY", "direction": 1, "ts_ms": ms(11, 28), "expiry": "x", "spot": 26100.0}]
    weak = SimpleNamespace(dimensions={"momentum": "WEAKENING"})
    assert p._entry_filter_reasons("NIFTY", 1, weak, 26200.0, 20.0, ms(11, 32)) == []


def test_move_spent_and_weakening():
    p, _ = _platform(_with(move_spent_enabled=True, move_spent_atr=1.0, move_spent_lookback_min=60))
    p.supervisor.recent = [{"underlying": "NIFTY", "direction": -1, "ts_ms": ms(12, 0), "expiry": "x", "spot": 26100.0}]
    calm = SimpleNamespace(dimensions={"momentum": "NEGATIVE"})
    # moved 30 points down (with the trade) with ATR 20 -> spent
    assert p._entry_filter_reasons("NIFTY", -1, calm, 26070.0, 20.0, ms(12, 25)) == ["FLT_MOVE_SPENT"]
    # moved only 10 points -> fine; opposite direction and other underlying are not affected
    assert p._entry_filter_reasons("NIFTY", -1, calm, 26090.0, 20.0, ms(12, 25)) == []
    assert p._entry_filter_reasons("NIFTY", 1, calm, 26300.0, 20.0, ms(12, 25)) == []
    assert p._entry_filter_reasons("BANKNIFTY", -1, calm, 26070.0, 20.0, ms(12, 25)) == []
    # outside the lookback the earlier entry no longer counts
    assert p._entry_filter_reasons("NIFTY", -1, calm, 26070.0, 20.0, ms(13, 1)) == []
    weak = SimpleNamespace(dimensions={"momentum": "WEAKENING"})
    assert p._entry_filter_reasons("NIFTY", -1, weak, 26090.0, 20.0, ms(12, 25)) == ["FLT_MOMENTUM_WEAKENING"]


def test_authorise_records_spot():
    p, _ = _platform()
    from tests.test_authorisation import cand
    c = cand("a", "REGIME_COMMANDER", 1, 80)
    c.economics["spot"] = 26123.5
    p.supervisor.authorise(c, {"decision_id": "r"}, ms(10, 0))
    assert p.supervisor.recent[-1]["spot"] == 26123.5


def test_scalp_switches_reject_with_reason_codes(monkeypatch):
    """With scalp_regime_gates on, no scalp is ordered in a regime the main engine refuses."""
    monkeypatch.setenv("QE_SCALP_PAPER", "1")
    p, sim = _platform(_with(scalp_regime_gates=True, scalp_expiry_cutoff=True))
    seen = []
    orig = p._scalp_trade

    def spy(u, s, _o=orig):
        r = p.regime.current.get(u)
        _o(u, s)
        if p.scalp_log and p.scalp_log[-1]["outcome"] == "ORDERED":
            seen.append((r.status, r.regime_code, r.confidence))
    p._scalp_trade = spy
    for ts, k, it in sim.events():
        p.step(ts, k, it)
    gate = p.cfg["regime"]["min_confidence_gate"]
    for status, code, conf in seen:
        assert status in ("CLASSIFIED", "CLASSIFIED_WITH_LIMITATIONS") and code != 20 and conf >= gate
    reasons = {x for r in p.scalp_log for x in r["reasons"]}
    assert reasons, "scalp triggers were considered"
