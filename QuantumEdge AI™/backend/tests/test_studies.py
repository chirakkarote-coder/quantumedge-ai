"""Indicator Studio studies: hand-checkable cases, and isolation from the pipeline."""
import math
from pathlib import Path

from qe.studies import studies as S


def test_ichimoku_lines_and_shift():
    h = [float(i + 2) for i in range(60)]
    l = [float(i) for i in range(60)]
    c = [float(i + 1) for i in range(60)]
    ich = S.ichimoku(h, l, c)
    # tenkan at i=8: (max h[0..8]=10 + min l[0..8]=0)/2 = 5
    assert ich["tenkan"][7] is None and ich["tenkan"][8] == 5.0
    assert ich["kijun"][25] == (27 + 0) / 2
    assert len(ich["span_a"]) == 86 and ich["span_a"][25 + 26] == (ich["tenkan"][25] + ich["kijun"][25]) / 2
    assert ich["span_b"][51 + 26] == (53 + 0) / 2
    assert ich["chikou"][0] == c[26]


def test_candle_patterns():
    # five falling closes, then a hammer
    o = [110, 108, 106, 104, 102, 100.0]
    c = [108, 106, 104, 102, 100, 100.5]
    h = [111, 109, 107, 105, 103, 100.6]
    l = [107, 105, 103, 101, 99, 97.0]
    names = {p["name"] for p in S.candle_patterns(o, h, l, c) if p["i"] == 5}
    assert "Hammer" in names
    # bullish engulfing
    o2, c2, h2, l2 = [10, 9.0, 8.5], [9, 8.6, 9.8], [10.1, 9.1, 9.9], [8.9, 8.5, 8.4]
    assert any(p["name"] == "Bullish engulfing" and p["i"] == 2 for p in S.candle_patterns(o2, h2, l2, c2))
    # doji
    assert S.candle_patterns([10.0], [11.0], [9.0], [10.05])[0]["name"] == "Doji"


def test_fibonacci_levels():
    piv = [{"i": 0, "price": 100.0, "kind": "L"}, {"i": 5, "price": 200.0, "kind": "H"}]
    f = S.fibonacci(piv)
    lv = {(x["kind"], x["ratio"]): x["price"] for x in f["levels"]}
    assert f["direction"] == "up" and lv[("retracement", 0.618)] == 138.2 and lv[("retracement", 0.5)] == 150.0
    assert lv[("extension", 1.618)] == 261.8


def test_elliott_rules():
    up = [100, 120, 110, 150, 135, 160]
    piv = [{"i": i, "price": float(p), "kind": "L" if i % 2 == 0 else "H"} for i, p in enumerate(up)]
    e = S.elliott(piv)
    assert e["status"].startswith("CANDIDATE") and e["pattern"].startswith("Up impulse") and len(e["waves"]) == 6
    bad = [100, 120, 95, 150, 135, 160]      # wave 2 below the start of wave 1
    piv2 = [{"i": i, "price": float(p), "kind": "L" if i % 2 == 0 else "H"} for i, p in enumerate(bad)]
    e2 = S.elliott(piv2)
    assert not e2["status"].startswith("CANDIDATE (rules met") or e2["pattern"] == "A-B-C correction"
    assert any(not r["pass"] for r in e2["rules"])


def test_gann_fan_and_square_of_nine():
    h = [101.0 + i for i in range(10)]
    l = [99.0 + i for i in range(10)]
    c = [100.0 + i for i in range(10)]
    g = S.gann([{"i": 2, "price": 101.0, "kind": "L"}], h, l, c)
    one = next(f for f in g["fan"] if f["label"] == "1x1")
    assert one["points"][0]["price"] == 101.0 and math.isclose(one["points"][1]["price"], 101.0 + g["scale_per_bar"], abs_tol=0.01)
    assert len(g["square_of_9"]) == 4 and len(g["fan"]) == 7 and "Subjective" in g["method"]


def test_studies_not_imported_by_pipeline():
    root = Path(S.__file__).resolve().parents[1]
    for f in root.rglob("*.py"):
        if "studies" in f.parts or f.parent.name == "api":
            continue
        assert "studies" not in f.read_text(encoding="utf-8"), f


def test_commentary_describes_every_chart():
    from types import SimpleNamespace as NS
    bars = [NS(start_ms=i * 300000, open=100 + i, high=101.5 + i + (i % 3), low=99 + i - (i % 2), close=100.5 + i + (1 if i % 4 == 0 else -0.5))
            for i in range(80)]
    fut = {b.start_ms: NS(volume=1000 + 10 * i, oi=50000 + 100 * i, close=b.close + 20) for i, b in enumerate(bars)}
    out = S.build(bars, fut, 5)
    com = out["commentary"]
    for k in ("Trend", "Momentum", "Volatility", "Participation", "Structure", "bollinger", "ichimoku", "macd",
              "patterns", "fibonacci", "gann", "elliott"):
        assert com[k] and all(isinstance(x, str) and x for x in com[k]), k
    assert "RSI" in " ".join(com["Momentum"]) and "long build-up" in " ".join(com["Participation"])
    assert out["decision_use"] is False
