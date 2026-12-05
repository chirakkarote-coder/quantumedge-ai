"""Regime spec v1.0 advisory engine: normalisation, fail-closed, hysteresis, persistence, transition stages."""
from collections import deque
from types import SimpleNamespace

from qe.p05_regime import intelligence as RI


def obs(bq, aq, bid=100.0, ask=100.5):
    return SimpleNamespace(depth=None, bid_qty=bq, ask_qty=aq, bid=bid, ask=ask)


def feed(eng, n, start_ms=0, step_ms=60_000, close0=20000.0, drift=0.0, oi0=1e6, oi_step=0.0, imb=(100, 100),
         wiggle=True, iv0=15.0, iv_step=0.0, session="2026-12-01"):
    out, c, oi, iv = None, close0, oi0, iv0
    for i in range(n):
        w = (1 if i % 2 else -1) * (3 if wiggle else 0)
        c += drift + w
        oi += oi_step + (500 if i % 3 else -400)
        iv += iv_step + (0.02 if i % 2 else -0.02)
        ctx = {"close": c, "atr": 20.0, "vwap": c - drift * 10, "pcr": 1.0 + (0.01 if i % 2 else -0.01),
               "fut_oi": oi, "atm_iv": iv, "fut_close": c + 50 + (0.5 if i % 2 else -0.5),
               "fut_volumes": [1000.0 + (i % 5) * 10] * 25}
        out = eng.update("NIFTY", start_ms + i * step_ms, ctx, obs(*imb), None, days_to_expiry=3, existing_code=13,
                         session=session)
    return out


def test_past_only_zscore_and_tables():
    h = deque([1.0, 2.0, 3.0] * 10)
    assert RI.zscore(deque([1.0] * 5), 9.0) is None                 # under 20 samples: no score
    s = RI.zscore(h, 10.0)
    assert 0 < s <= 100 and len(h) == 30                             # does not mutate history
    assert RI.depth_table(0.2) == 70 and RI.depth_table(-0.4) == -100 and RI.depth_table(0.1) == 0
    assert RI.vwap_table(0.5) == 50 and RI.vwap_table(-1.2) == -100 and RI.vwap_table(0.49) == 0
    assert [RI.persistence(x) for x in (2.0, 1.6, 1.3, 1.0, 0.7, 0.5, None)] == [2, 3, 4, 5, 7, 10, 5]


def test_level_renormalises_unavailable_weights():
    s, cov = RI.level("micro", {"depth": 100.0, "delta": None, "spread": None, "vwap": 0.0})
    assert abs(cov - 0.5) < 1e-9 and abs(s - 70.0) < 1e-9


def test_fail_closed_while_warming_up():
    eng = RI.RegimeIntelligence()
    o = feed(eng, 5)
    assert o["data_quality"] == "INSUFFICIENT" and o["primary_regime"] == RI.INSUFFICIENT
    assert o["confirmed_regime"] == "RANGE" and o["decision_use"] is False
    assert o["delta_score"] is None and o["breadth_score"] is None


def test_bull_needs_persistence_and_hysteresis_holds():
    eng = RI.RegimeIntelligence()
    feed(eng, 40)                                                     # neutral warm-up
    st = eng.u["NIFTY"]
    assert st.state == "RANGE"
    seen = []
    for i in range(12):                                               # strong bullish evidence, one bar at a time
        o = feed(eng, 1, start_ms=(40 + i) * 60_000, close0=st.prev["close"], drift=30, imb=(300, 100),
                 oi_step=20000, oi0=st.prev["oi"], iv0=st.prev["iv"], iv_step=-0.3)
        seen.append((o["candidate_regime"], o["confirmed_regime"], o["persistence_required"]))
    first_cand = next(i for i, s_ in enumerate(seen) if s_[0] == "BULL")
    confirm = next(i for i, s_ in enumerate(seen) if s_[1] == "BULL")
    assert confirm - first_cand + 1 >= seen[confirm][2] >= 2          # held RANGE until persistence was met
    assert all(s_[1] == "RANGE" for s_ in seen[:confirm])


def test_hysteresis_rules():
    h = RI.hysteresis
    assert h("RANGE", 59) == "RANGE" and h("RANGE", 60) == "BULL" and h("RANGE", -60) == "BEAR"
    assert h("BULL", 45) == "BULL" and h("BULL", 39) == "RANGE" and h("BULL", -60) == "BEAR"
    assert h("BEAR", -45) == "BEAR" and h("BEAR", -39) == "RANGE" and h("BEAR", 60) == "BULL"


def test_transition_fails_after_fifteen_minutes():
    eng = RI.RegimeIntelligence()
    S = RI._U()
    S.tr = {"dir": 1, "from": "RANGE", "first_warning_ms": 0, "status": "POTENTIAL TRANSITION",
            "supporting": [], "conflicting": [], "developing_ms": None}
    eng.u["NIFTY"] = S
    feed(eng, 30, start_ms=16 * 60_000, imb=(100, 100))
    assert any(e["status"] in ("FAILED TRANSITION", "TRANSITION INVALIDATED") for e in S.events)
    assert S.tr is None or S.tr["first_warning_ms"] > 0


def test_session_change_resets_intraday_deltas():
    eng = RI.RegimeIntelligence()
    feed(eng, 3, session="2026-12-01")
    feed(eng, 1, close0=30000, session="2026-12-02")
    assert eng.u["NIFTY"].prev["close"] > 25000
    o = eng.u["NIFTY"].last
    assert o["raw"]["premium_flow_residual"] is None
