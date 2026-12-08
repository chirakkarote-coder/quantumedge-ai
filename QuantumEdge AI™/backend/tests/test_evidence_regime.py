from qe.p04_features.candles import CandleBook
from qe.p04_features.features import FeatureEngine, FeatureSet, FeatureValue
from qe.p05_regime.classifier import RegimeClassifier, band, direction_state


def _fs(fam_scores):
    from qe.p04_features.features import FAMILY_MEMBERS
    fs = FeatureSet("NIFTY", 0)
    for fam, members in fam_scores.items():
        for name, s in zip(FAMILY_MEMBERS[fam], members):
            fs.add(FeatureValue(name, fam, s, s))
    return fs


def test_missing_family_is_null_not_zero(cfg):
    eng = FeatureEngine(cfg, CandleBook())
    fs = FeatureSet("NIFTY", 0)
    eng._families(fs)
    assert fs.families["trend"]["F"] is None
    assert fs.D is None


def test_optional_context_excluded_from_coverage(cfg):
    from qe.p04_features.features import FAMILY_MEMBERS
    eng = FeatureEngine(cfg, CandleBook())
    fs = FeatureSet("NIFTY", 0)
    for fam in ("trend", "momentum", "participation", "options"):
        for m in FAMILY_MEMBERS[fam]:
            fs.add(FeatureValue(m, fam, 1.0, 5.0))
    eng._families(fs)
    assert fs.coverage == 1.0          # global/institutional absent and optional
    assert fs.D == 50.0                # all families +5 -> D = +50


def test_direction_bands(cfg):
    assert direction_state(55, cfg) == "STRONG_BULL"
    assert direction_state(20, cfg) == "BULL"
    assert direction_state(0, cfg) == "NEUTRAL"
    assert direction_state(-8, cfg) == "WEAK_BEAR"
    assert band(0.81, cfg) == "HIGH" and band(0.70, cfg) == "MODERATE" and band(0.4, cfg) == "UNRELIABLE"


def test_choppy_has_top_priority(cfg):
    rc = RegimeClassifier(cfg)
    fs = FeatureSet("NIFTY", 0)
    fs.D = 60
    dims = {"direction": "STRONG_BULL", "volatility": "HIGH", "behaviour": "WHIPSAW", "participation": "EXPANDING",
            "exhaustion": "LOW", "momentum": "POSITIVE", "trend_strength": "STRONG"}
    assert rc.label(dims, fs, None, None) == 20


def test_volatile_bullish_before_breakout(cfg):
    rc = RegimeClassifier(cfg)
    fs = FeatureSet("NIFTY", 0)
    dims = {"direction": "BULL", "volatility": "HIGH_EXPANDING", "behaviour": "SMOOTH", "participation": "EXPANDING",
            "exhaustion": "LOW", "momentum": "POSITIVE", "trend_strength": "STRONG"}
    assert rc.label(dims, fs, None, None) == 18


def test_confidence_zero_when_mandatory_blocked(cfg):
    rc = RegimeClassifier(cfg)
    fs = _fs({"trend": [5, 5], "momentum": [4]})
    FeatureEngine(cfg, CandleBook())._families(fs)
    c, a = rc.confidence(fs, mandatory_blocked=True, any_degraded=False)
    assert c == 0.0 and a == 1.0
