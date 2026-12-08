"""Risk sizing and supervision (spec 6.2, 6.3); acceptance scenario F."""
from qe.p05_regime.classifier import RegimeState
from qe.p07_strategy.engine import Candidate, Leg
from qe.p08_authorisation.authorise import RiskService, Supervisor
from tests.helpers import ms


def cand(cid, engine, direction, score, loss_per_lot=1000.0):
    c = Candidate(cid, engine, "S01" if direction > 0 else "S06", "x", "LONG_CE", "NIFTY", direction, 0, 2, [])
    c.legs = [Leg("NSE_OPT_NIFTY_2026-12-09_24500_CE", "BUY", "CE", 24500, "2026-12-09", 75, 20.0, 20.5)]
    c.economics = {"max_loss_per_lot": loss_per_lot, "net_rr": 2.0}
    c.score = score
    return c


def regime(band_name):
    return RegimeState("NIFTY", 0, 2, "Bullish", "CLASSIFIED", {}, 30, 0.9, band_name, 1, 1, 1)


def test_sizing_uses_risk_budget_not_confidence(cfg):
    rs = RiskService(cfg, lambda *_: "id")
    d = rs.approve(cand("a", "REGIME_COMMANDER", 1, 80), regime("HIGH"), ms(10, 0))
    assert d["lots"] == 5                                    # floor(5000 / 1000)
    d = rs.approve(cand("a", "REGIME_COMMANDER", 1, 80), regime("MODERATE"), ms(10, 0))
    assert d["lots"] == 3                                    # floor(0.75 * 5000 / 1000)
    d = rs.approve(cand("a", "REGIME_COMMANDER", 1, 80), regime("WEAK"), ms(10, 0))
    assert d["outcome"] == "REJECTED" and d["lots"] == 0


def test_daily_loss_limit_halts_entries(cfg):
    rs = RiskService(cfg, lambda *_: "id")
    rs.book.realised_today = -15000
    ok, why = rs.precheck("NIFTY")
    assert not ok and why == "RSK_DAILY_LIMIT"


def test_three_losses_trigger_cooldown(cfg):
    rs = RiskService(cfg, lambda *_: "id")
    t = ms(10, 0)
    for i in range(3):
        rs.on_close(f"t{i}", -100, t)
    ok, why = rs.precheck("NIFTY", t + 60_000)
    assert not ok and why == "RSK_COOLDOWN"


def test_directional_conflict_scenario_f(cfg):
    sup = Supervisor(cfg, lambda *_: "id")
    ps = [cand("a", "REGIME_COMMANDER", 1, 80), cand("b", "ADAPTIVE_EDGE", 1, 75), cand("c", "MARKET_MATRIX", -1, 70)]
    recs, keep = sup.coordinate(ps, ms(10, 0), True, {}, {})
    assert keep is None and recs[0]["outcome"] == "CONFLICT_REVIEW"
    assert len(recs[0]["inputs"]["proposals"]) == 3          # all engines' evidence preserved
    recs, keep = sup.coordinate(ps[:2], ms(10, 3), True, {}, {})
    assert keep is None and recs[0]["reason_codes"] == ["SUP_CONFLICT_COOLDOWN"]


def test_duplicate_suppressed_keeps_highest(cfg):
    sup = Supervisor(cfg, lambda *_: "id")
    ps = [cand("a", "REGIME_COMMANDER", 1, 70), cand("b", "ADAPTIVE_EDGE", 1, 85)]
    recs, keep = sup.coordinate(ps, ms(10, 0), True, {}, {})
    assert keep.candidate_id == "b" and recs[0]["outcome"] == "DUPLICATE_SUPPRESSED"


def test_supervisor_refuses_when_lock_failed(cfg):
    sup = Supervisor(cfg, lambda *_: "id")
    recs, keep = sup.coordinate([cand("a", "REGIME_COMMANDER", 1, 80)], ms(10, 0), False, {}, {})
    assert keep is None and recs[0]["reason_codes"] == ["SUP_LIVE_LOCK_FAILED"]


def test_no_pyramiding(cfg):
    sup = Supervisor(cfg, lambda *_: "id")
    recs, keep = sup.coordinate([cand("a", "REGIME_COMMANDER", 1, 80)], ms(10, 0), True, {"NIFTY": 1}, {})
    assert keep is None and recs[0]["reason_codes"] == ["SUP_NO_PYRAMIDING"]


def test_aggregate_premium_cap_reduces_size(cfg):
    rs = RiskService(cfg, lambda *_: "id")
    c = cand("a", "REGIME_COMMANDER", 1, 80)
    c.legs[0].ref_ask = 100.5                                # 5 lots x 75 x 100.5 > 2% of capital
    d = rs.approve(c, regime("HIGH"), ms(10, 0))
    assert d["lots"] == 2 and d["premium_at_risk"] <= 20000
