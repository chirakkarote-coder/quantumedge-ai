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
    assert not f["scalp_regime_gates"] and not f["move_spent_enabled"]   # Manoj kept regime gates off, 15 Dec 2026
    assert f["oracle_veto"] is True and f["oracle_veto_horizons"] == ["3M", "5M"]  # on since 15 Dec 2026
    assert cfg["session"]["expiry_day_entry_cutoff"] == "12:00"         # was 13:00 until 15 Dec 2026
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


def test_second_review_switches_off_by_default():
    f = load_config()["entry_filters"]
    assert f["block_unsuitable"] is False and f["scalp_min_stop_atr"] == 0
    assert f["max_cost_to_risk_pct"] == 15                             # switched on by Manoj, 9 Dec 2026
    p, _ = _platform()
    bad = SimpleNamespace(dimensions={"options_suitability": "UNSUITABLE"})
    assert p._entry_filter_reasons("NIFTY", -1, bad, 26000.0, 20.0, ms(12, 0)) == []


def test_block_unsuitable():
    p, _ = _platform(_with(block_unsuitable=True))
    bad = SimpleNamespace(dimensions={"options_suitability": "UNSUITABLE"})
    ok = SimpleNamespace(dimensions={"options_suitability": "SUITABLE"})
    assert p._entry_filter_reasons("NIFTY", -1, bad, 26000.0, 20.0, ms(12, 0)) == ["FLT_OPTIONS_UNSUITABLE"]
    assert p._entry_filter_reasons("NIFTY", -1, ok, 26000.0, 20.0, ms(12, 0)) == []


def test_cost_to_risk_gate():
    from qe.p08_authorisation.authorise import RiskService
    from tests.test_authorisation import cand, regime
    off = RiskService(_with(max_cost_to_risk_pct=0), lambda *_: "id").approve(cand("a", "REGIME_COMMANDER", 1, 80, 100.0), regime("HIGH"), ms(10, 0))
    assert off["outcome"] in ("APPROVED", "REDUCED") and off["cost_to_risk_pct"] is None
    rs = RiskService(_with(max_cost_to_risk_pct=15), lambda *_: "id")
    # a Rs 250 option: the premium cap allows one lot, and a 4-point stop risks only Rs 300 on it
    small = cand("a", "REGIME_COMMANDER", 1, 80, 300.0)
    small.legs[0].ref_bid, small.legs[0].ref_ask = 249.5, 250.0
    small.economics["initial_stop_premium"] = 246.0
    d = rs.approve(small, regime("HIGH"), ms(10, 0))
    assert d["outcome"] == "REJECTED" and "RSK_COSTS_VS_RISK" in d["reason_codes"] and d["cost_to_risk_pct"] > 15
    big = cand("b", "REGIME_COMMANDER", 1, 80, 1000.0)
    big.economics["initial_stop_premium"] = 7.0
    d = rs.approve(big, regime("HIGH"), ms(10, 0))
    assert d["outcome"] in ("APPROVED", "REDUCED") and d["cost_to_risk_pct"] < 15


def _forecasts(p, u, recs):
    """Put rolling ORACLE forecasts (engine, created hh:mm, direction) into the validator's state."""
    from qe.p06_oracle.validation import _U
    st = p.ofv.u.setdefault(u, _U())
    for i, (eng, (hh, mm), d) in enumerate(recs):
        fid = f"{u}-{eng}-{i}"
        st.recs[fid] = {"forecast_id": fid, "engine": eng, "created_ms": ms(hh, mm), "predicted_direction": d}
        st.order.append(fid)


def test_oracle_veto_blocks_only_when_all_horizons_disagree():
    p, _ = _platform(_with(oracle_veto=True, move_spent_enabled=False))
    # 15 Dec 12:50 S01 long CE: 5M and 3M both DOWN -> vetoed; a long PE at the same time is not
    _forecasts(p, "NIFTY", [("5M", (12, 50), "DOWN"), ("1M", (12, 50), "UP"), ("3M", (12, 48), "DOWN")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 25950.0, 20.0, ms(12, 50)) == ["FLT_ORACLE_VETO"]
    assert p._entry_filter_reasons("NIFTY", -1, None, 25950.0, 20.0, ms(12, 50)) == []
    # 15 Dec 10:45 SC05 long PE: 3M UP but 5M DOWN -> mixed, no veto
    p, _ = _platform(_with(oracle_veto=True))
    _forecasts(p, "NIFTY", [("5M", (10, 45), "DOWN"), ("3M", (10, 45), "UP")])
    assert p._entry_filter_reasons("NIFTY", -1, None, 25850.0, 20.0, ms(10, 45)) == []
    # SIDEWAYS never vetoes; a missing horizon never vetoes; other underlying unaffected
    p, _ = _platform(_with(oracle_veto=True))
    _forecasts(p, "NIFTY", [("5M", (11, 0), "DOWN"), ("3M", (11, 0), "SIDEWAYS")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 1)) == []
    p, _ = _platform(_with(oracle_veto=True))
    _forecasts(p, "NIFTY", [("5M", (11, 0), "DOWN")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 1)) == []
    assert p._entry_filter_reasons("BANKNIFTY", 1, None, 26000.0, 20.0, ms(11, 1)) == []


def test_oracle_veto_ignores_stale_and_future_forecasts_and_switch_off():
    p, _ = _platform(_with(oracle_veto=True, oracle_veto_max_age_min=10))
    _forecasts(p, "NIFTY", [("5M", (11, 0), "DOWN"), ("3M", (11, 0), "DOWN")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 5)) == ["FLT_ORACLE_VETO"]
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 11)) == []      # older than 10 min
    # the newest forecast issued at or before now is used; a later one is ignored
    _forecasts(p, "NIFTY", [("3M", (11, 3), "UP"), ("5M", (11, 30), "UP")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 4)) == []
    p, _ = _platform(_with(oracle_veto=False))
    _forecasts(p, "NIFTY", [("5M", (11, 0), "DOWN"), ("3M", (11, 0), "DOWN")])
    assert p._entry_filter_reasons("NIFTY", 1, None, 26000.0, 20.0, ms(11, 1)) == []
