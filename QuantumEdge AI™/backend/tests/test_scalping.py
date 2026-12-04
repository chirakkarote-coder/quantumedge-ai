"""Scalping identification: setups found on constructed bars, honest missing-data handling, no orders."""
from dataclasses import dataclass
from datetime import datetime

from qe.common.clock import IST
from qe.p07_strategy.scalping import WEIGHTS, ScalpingEngine


@dataclass
class C:
    start_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    oi: float | None = None


def _t(h, m):
    return int(datetime(2026, 12, 4, h, m, tzinfo=IST).timestamp() * 1000)


def _day(n, start=(9, 15), base=25000.0, step=0.0, vol=1000, oi=100000):
    idx, fut = [], []
    for i in range(n):
        t = _t(*start) + i * 60_000
        p = base + i * step
        idx.append(C(t, p, p + 4, p - 4, p + (1 if i % 2 else -1)))
        fut.append(C(t, p, p + 4, p - 4, p, vol, oi))
    return idx, fut


def test_liquidity_sweep_long_triggers_and_delta_is_never_scored():
    idx, fut = _day(40)
    lo15 = min(c.low for c in idx[15:30])
    t = idx[-1].start_ms + 60_000
    idx.append(C(t, lo15 - 1, lo15, lo15 - 12, lo15 - 8)); fut.append(C(t, 0, 0, 0, 0, 5000, 100000))  # sweep bar, 5x volume
    t += 60_000
    idx.append(C(t, lo15 - 6, lo15 + 6, lo15 - 7, lo15 + 5)); fut.append(C(t, 0, 0, 0, 0, 1500, 100000))  # rejection, bullish
    eng = ScalpingEngine()
    out = eng.on_bar("NIFTY", idx, fut, {"regime_name": "Range"}, None)
    sc1 = next(s for s in out["setups"] if s["sid"] == "SC01")
    assert sc1["state"] == "TRIGGERED" and sc1["direction"] == 1
    assert sc1["stop"] < lo15 < sc1["entry"]
    assert sc1["component_values"]["delta"] is None                 # never awarded
    assert sc1["coverage"] <= sum(WEIGHTS.values()) - WEIGHTS["delta"]
    sc7 = next(s for s in out["setups"] if s["sid"] == "SC07")
    assert sc7["state"] == "UNAVAILABLE" and sc7["permission"] == "UNAVAILABLE"


def test_orb_breakout_and_shadow_outcome():
    idx, fut = _day(20)
    orh = max(c.high for c in idx[:15])
    t = idx[-1].start_ms + 60_000
    idx.append(C(t, orh - 2, orh + 10, orh - 3, orh + 8)); fut.append(C(t, 0, 0, 0, 0, 4000, 101000))
    eng = ScalpingEngine()
    out = eng.on_bar("NIFTY", idx, fut, None, None)
    orb = next(s for s in out["setups"] if s["sid"] == "SC04")
    assert orb["state"] == "TRIGGERED" and orb["direction"] == 1 and orb["or_minutes"] in (5, 15)
    if orb["permission"] == "ELIGIBLE FOR VALIDATION":
        e, st = orb["entry"], orb["stop"]
        t += 60_000
        idx.append(C(t, e, e + 3 * (e - st), e - 1, e + 3 * (e - st))); fut.append(C(t, 0, 0, 0, 0, 1000, 101000))
        eng.on_bar("NIFTY", idx, fut, None, None)
        assert eng.shadow_stats("NIFTY")["closed"][0]["result_r"] == 2.0


def test_without_futures_volume_profile_and_volume_are_unavailable():
    idx, _ = _day(30)
    out = ScalpingEngine().on_bar("NIFTY", idx, [], None, None)
    assert out["data_quality"]["volume_oi"] == "UNAVAILABLE"
    for s in out["setups"]:
        assert s["component_values"]["volume"] is None and s["component_values"]["oi"] is None
        assert s["permission"] != "ELIGIBLE FOR VALIDATION" or s["strategy_coverage"] >= 70


def test_catch_up_bars_are_never_eligible():
    idx, fut = _day(20)
    orh = max(c.high for c in idx[:15])
    t = idx[-1].start_ms + 60_000
    idx.append(C(t, orh - 2, orh + 10, orh - 3, orh + 8)); fut.append(C(t, 0, 0, 0, 0, 4000, 101000))
    out = ScalpingEngine().on_bar("NIFTY", idx, fut, None, None, catching_up=True)
    assert all(s["permission"] != "ELIGIBLE FOR VALIDATION" for s in out["setups"])


def test_trigger_then_invalidation_raise_events_and_view_has_chart_and_commentary():
    idx, fut = _day(40)
    lo15 = min(c.low for c in idx[15:30])
    t = idx[-1].start_ms + 60_000
    idx.append(C(t, lo15 - 1, lo15, lo15 - 12, lo15 - 8)); fut.append(C(t, 0, 0, 0, 0, 5000, 100000))
    t += 60_000
    idx.append(C(t, lo15 - 6, lo15 + 6, lo15 - 7, lo15 + 5)); fut.append(C(t, 0, 0, 0, 0, 1500, 100000))
    eng = ScalpingEngine()
    eng.on_bar("NIFTY", idx[:-1], fut[:-1], None, None)
    out = eng.on_bar("NIFTY", idx, fut, None, None)
    trig = [e for e in out["new_events"] if e["kind"] == "TRIGGERED" and e["sid"] == "SC01"]
    assert trig and "stop" in trig[0]["message"]
    stop = next(s for s in out["setups"] if s["sid"] == "SC01")["stop"]
    t += 60_000
    idx.append(C(t, stop + 2, stop + 3, stop - 5, stop - 4)); fut.append(C(t, 0, 0, 0, 0, 1500, 100000))   # falls through the stop
    out = eng.on_bar("NIFTY", idx, fut, None, None)
    assert any(e["kind"] == "INVALIDATED" and e["sid"] == "SC01" for e in out["new_events"])
    v = eng.view("NIFTY")
    assert len(v["series"]["t"]) == len(idx) and v["series"]["vwap"][-1] is not None
    assert v["commentary"] and any(e["kind"] == "INVALIDATED" for e in v["events"])
    assert "new_events" not in v
    assert len(v["setup_commentary"]) == 10 and v["summary"][0]["label"] == "Summary"
    assert any(l["label"] == "Looks for" for l in v["setup_commentary"]["SC07"])
