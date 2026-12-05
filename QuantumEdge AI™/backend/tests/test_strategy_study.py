"""Per-strategy, per-regime study: runs alongside a backtest, never touches orders."""
from datetime import date

from qe.config import get_config
from qe.research.backtest import _run_one
from qe.research.strategy_study import aggregate, _stats
from qe.sim.synthetic import SimSession


def test_study_runs_in_backtest_and_aggregates():
    d = date(2026, 12, 2)
    sim = SimSession(d, seed=3, script="mixed")
    r = _run_one(get_config(), "t", sim.universe, d, sim.events(), "t/study", True, lambda: False)
    st = r["study"]
    assert st["trades"], "every priced strategy should open hypothetical positions"
    for t in st["trades"]:
        assert t["net"] == round(t["gross"] - t["costs"], 2)
        assert t["costs"] > 0
        assert t["t1"] > t["t0"]
    # non-overlapping: one open position per strategy and underlying at a time
    by = {}
    for t in sorted(st["trades"], key=lambda t: t["t0"]):
        k = (t["sid"], t["u"])
        assert t["t0"] >= by.get(k, 0)
        by[k] = t["t1"]
    # S14/S15 are BANK NIFTY only
    assert all(t["u"] == "BANKNIFTY" for t in st["trades"] if t["sid"] in ("S14", "S15"))
    a = aggregate([st])
    rows = {s["sid"]: s for s in a["strategies"]}
    assert rows["S00"]["testable"] is False and rows["S11"]["testable"] is False
    assert rows["S01"]["testable"] and rows["S01"]["same_trade_as"]
    assert a["label"] == "SYNTHETIC" and a["decision_use"] is False
    assert len(a["scalping"]) == 10


def test_verdict_needs_sample():
    assert _stats([100.0] * 10, {"a"})["verdict"] == "INSUFFICIENT_SAMPLE"
    xs = [100.0 + (i % 3) for i in range(40)]
    assert _stats(xs, {str(i) for i in range(6)})["verdict"].startswith("POSITIVE")
    assert _stats([-x for x in xs], {str(i) for i in range(6)})["verdict"] == "NEGATIVE"


def test_research_variants_are_study_only():
    from qe.p07_strategy.catalogue import CATALOGUE
    from qe.research.strategy_study import VARIANTS
    assert not set(VARIANTS) & set(CATALOGUE)                 # the engine's catalogue is unchanged
    assert all(v.status == "RESEARCH VARIANT" for v in VARIANTS.values())
    d = date(2026, 12, 2)
    sim = SimSession(d, seed=5, script="trend_up")
    r = _run_one(get_config(), "t", sim.universe, d, sim.events(), "t/var", True, lambda: False)
    sids = {t["sid"] for t in r["study"]["trades"]}
    assert "S01-H5" in sids and any(s.startswith("S05-W1") for s in sids)
    w1 = [t for t in r["study"]["trades"] if t["sid"] == "S05-W1"]
    assert all(abs(t["strikes"][1] - t["strikes"][0]) < abs(x["strikes"][1] - x["strikes"][0])
               for t in w1[:1] for x in [t2 for t2 in r["study"]["trades"] if t2["sid"] == "S05"][:1])
    a = aggregate([r["study"]])
    rows = {s["sid"]: s for s in a["strategies"]}
    assert rows["S01-H10"]["variant"] and rows["S01-H10"]["focus"]
    assert {x["sid"]: x for x in a["scalping"]}["SC03"]["focus"]
