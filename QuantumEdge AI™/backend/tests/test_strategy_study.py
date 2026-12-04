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
