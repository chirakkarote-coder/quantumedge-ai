"""Score Data Dictionary decisions of 8 Dec 2026: #2 display values, #8 mandatory inputs, #10 margin switch."""
from qe.common.score_display import candidate_display, regime_display, to_display
from qe.p04_features.features import FeatureSet
from qe.p05_regime.classifier import RegimeClassifier, RegimeState, missing_mandatory_inputs


# ---- decision 2: 0-100 display values -------------------------------------------
def test_display_maps_each_scale():
    assert to_display(-10, "evidence") == 0.0 and to_display(0, "evidence") == 50.0 and to_display(10, "evidence") == 100.0
    assert to_display(-100, "composite") == 0.0 and to_display(34.5, "composite") == 67.2
    assert to_display(0.74, "unit") == 74.0
    assert to_display(72.5, "percent") == 72.5
    assert to_display(None, "unit") is None          # null stays null, never 0
    assert to_display(1.4, "unit") == 100.0           # clipped


def test_regime_and_candidate_dicts_carry_display():
    d = {"composite_D": 20.0, "confidence": 0.7, "agreement": 1.0, "coverage": 0.5,
         "drivers": [{"family": "trend", "F": 5.0}]}
    disp = regime_display(d)
    assert disp == {"composite_D": 60.0, "confidence": 70.0, "agreement": 100.0, "coverage": 50.0,
                    "families": {"trend": 75.0}}
    c = candidate_display({"score": 66.0, "sub_scores": {"momentum": 0.5, "option_suitability": 0.8, "x": None}})
    assert c["score"] == 66.0 and c["sub_scores"]["x"] is None and c["contract_score"] == 80.0


def test_regime_state_to_dict_has_display_but_native_values_unchanged():
    s = RegimeState("NIFTY", 0, 2, "Bullish", "CLASSIFIED", {}, 34.5, 0.74, "MODERATE", 1.0, 1.0, 1.0)
    d = s.to_dict()
    assert d["confidence"] == 0.74 and d["composite_D"] == 34.5
    assert d["display"]["confidence"] == 74.0


# ---- decision 8: extended mandatory inputs ---------------------------------------
def test_missing_mandatory_inputs_lists_each_gap():
    fs = FeatureSet("NIFTY", 0)
    assert missing_mandatory_inputs(fs) == ["FUT_VOLUME", "FUT_OI", "ATM_QUOTES"]
    fs.ctx.update(fut_volumes=[100.0, 250.0], fut_oi=1_000_000, straddle=210.0)
    assert missing_mandatory_inputs(fs) == []


def test_extended_mandatory_is_off_by_default(cfg):
    assert cfg.regime["mandatory_inputs_extended"] is False


# ---- decision 10: margin switch --------------------------------------------------
def _fs(D):
    fs = FeatureSet("NIFTY", 0)
    fs.D = D
    return fs


def test_rule_margin_scales_direction_bands(cfg):
    rc = RegimeClassifier(cfg)
    assert rc.rule_margin(1, {}, _fs(75)) == 0.5     # strong bull: (75-50)/50
    assert rc.rule_margin(2, {}, _fs(20)) == 0.0     # bullish at its threshold
    assert rc.rule_margin(8, {}, _fs(-35)) == 0.5    # bearish: (35-20)/30
    assert rc.rule_margin(13, {}, _fs(0)) == 1.0     # sideways: fully neutral
    assert rc.rule_margin(1, {}, _fs(None)) is None


def _run(rc, D, monkeypatch, code):
    """Evaluate with the label forced to `code` and D set, bypassing the dimension rules."""
    monkeypatch.setattr(rc, "label", lambda *a, **k: code)
    fs = _fs(D)
    return rc.evaluate(fs, minutes_left=200, days_to_expiry=2, mandatory_blocked=False, any_degraded=False)


def test_margin_switch_off_by_default_keeps_two_bar_persistence(cfg, monkeypatch):
    assert cfg.regime["margin_switch_enabled"] is False
    rc = RegimeClassifier(cfg)
    _run(rc, 0, monkeypatch, 13)                     # incumbent Sideways
    s = _run(rc, 90, monkeypatch, 1)                 # strong bull, far clearer than Sideways
    assert s.regime_code == 13 and s.status == "TRANSITIONAL"
    assert s.candidate_margin == 0.8 and s.incumbent_margin == 0.0
    s = _run(rc, 90, monkeypatch, 1)
    assert s.regime_code == 1 and s.switch_rule == "PERSISTENCE"


def test_margin_switch_on_switches_at_once_when_margin_beats_incumbent(cfg, monkeypatch):
    cfg["regime"]["margin_switch_enabled"] = True
    rc = RegimeClassifier(cfg)
    _run(rc, 0, monkeypatch, 13)
    s = _run(rc, 90, monkeypatch, 1)
    assert s.regime_code == 1 and s.switch_rule == "MARGIN"


def test_margin_switch_on_still_waits_when_margin_too_small(cfg, monkeypatch):
    cfg["regime"]["margin_switch_enabled"] = True
    rc = RegimeClassifier(cfg)
    _run(rc, 60, monkeypatch, 2)                     # incumbent Bullish: (60-20)/30 -> 1.0
    s = _run(rc, 60, monkeypatch, 1)                 # Strong Bullish: (60-50)/50 = 0.2, does not beat by 0.15
    assert s.regime_code == 2 and s.status == "TRANSITIONAL"
