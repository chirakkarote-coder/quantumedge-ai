"""Summary ribbons (Master UI Spec v2.0): every scope resolves, missing sources are UNAVAILABLE, never zero."""
from datetime import date

import pytest

from qe.api import kpis as K
from qe.config import get_config
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession

STATUSES = {"REAL", "DERIVED", "ESTIMATED", "PROXY", "STATIC", "SYNTHETIC", "UNAVAILABLE", "NOT COMPUTED"}


@pytest.fixture(scope="module")
def plat():
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=90)
    p = Platform(get_config(), sim.universe, d, deterministic_seed="t/ribbon", allow_synthetic=True)
    p.run(sim.events())
    return p


def test_every_tab_scope_has_kpis_and_valid_status(plat):
    for tab in K.TAB:
        r = K.ribbon(plat, {"mode": "simulate"}, f"tab:{tab}", "NIFTY")
        assert r["decision_use"] is False
        assert 4 <= len(r["items"]) <= 12, tab
        for it in r["items"]:
            assert it["status"] in STATUSES, (tab, it)
            assert it["label"] and "key" in it
            if it["status"] in ("UNAVAILABLE", "NOT COMPUTED"):
                assert it["value"] is None                         # never a made-up number
            assert it["stale"] is False                            # stale only applies to live data


def test_global_ribbon_prices_and_missing_sources(plat):
    r = K.ribbon(plat, {"mode": "simulate"}, "global", "NIFTY",
                 breadth=lambda: {"breadth": {"priced": 0}}, backtest=lambda: None, context=lambda: {"rows": []})
    by = {i["key"]: i for i in r["items"]}
    assert by["px:NIFTY"]["status"] == "SYNTHETIC" and by["px:NIFTY"]["value"]
    assert len(by["px:NIFTY"]["spark"]) > 10
    assert K.KpiContext(plat, {}, "NIFTY").get("iv_rank")["status"] == "NOT COMPUTED"
    assert K.KpiContext(plat, {}, "NIFTY").get("no_such_kpi")["status"] == "NOT COMPUTED"


def test_subtab_rules_substitute_focus():
    keys = K.ribbon_keys("sub:Option Chain Pro", "BANKNIFTY")
    assert keys and all("{u}" not in k for k in keys)
    assert K.ribbon_keys("nonsense", "NIFTY") == []


def test_stale_flag_only_in_live_mode(plat):
    live = K.KpiContext(plat, {"mode": "live"}, "NIFTY")
    assert live.stale(plat.now_ms - K.STALE_MS - 1) is True
    assert live.stale(plat.now_ms) is False
    assert K.KpiContext(plat, {"mode": "replay"}, "NIFTY").stale(1) is False


def test_dashboard_panels_and_new_kpis(plat):
    for name in K.PANEL:
        r = K.ribbon(plat, {"mode": "simulate"}, f"panel:{name}", "BANKNIFTY")
        assert r["items"] and all(it["status"] in STATUSES for it in r["items"])
    by = {i["key"]: i for i in K.ribbon(plat, {"mode": "simulate"}, "panel:advanced", "NIFTY")["items"]}
    assert by["gex"]["status"] in ("ESTIMATED", "UNAVAILABLE")          # never shown as REAL: dealer side is assumed
    by = {i["key"]: i for i in K.ribbon(plat, {"mode": "simulate"}, "panel:options", "NIFTY")["items"]}
    assert by["iv_rank"]["status"] == "NOT COMPUTED"
    assert K.KpiContext(plat, {}, "NIFTY").get("pop")["status"] == "NOT COMPUTED"
    ctx = K.KpiContext(plat, {}, "NIFTY", news=lambda: {"items": [{"tone_score": 1}, {"tone_score": -1}, {"tone_score": 2}]})
    assert ctx.get("sentiment")["value"] == "Bullish" and ctx.get("margin")["status"] == "DERIVED"


def test_last_available_chain_is_used_and_stamped(plat):
    class P:                       # a platform view with no option chain in the session
        def __getattr__(self, k):
            return getattr(plat, k)
    p = P()
    p.cvmd = type("C", (), {"chains": {}})()
    v = {"pcr_oi": 0.91, "last_available": True, "as_of_ms": 1, "as_of": "04 Dec 2026 15:29:59 IST", "source": "DhanHQ option chain API"}
    k = K.KpiContext(p, {}, "NIFTY", last_chain=lambda u: v).get("pcr")
    assert k["value"] == "0.91" and k["last_available"] is True and "last available 04 Dec" in k["sub"]
    assert K.KpiContext(p, {}, "NIFTY").get("pcr")["status"] == "UNAVAILABLE"


def test_iv_rank_after_enough_history(tmp_path):
    from qe.datalib.iv_history import IvHistory
    h = IvHistory(tmp_path)
    for i in range(25):
        h.record("NIFTY", 1_760_000_000_000 + i * 86_400_000, 10 + i, "2026-12-30", "test")
    r = IvHistory(tmp_path).rank("NIFTY", 22.0)
    assert r["status"] == "DERIVED" and r["days"] == 25 and r["iv_rank"] == 50.0 and r["iv_percentile"] == 48.0


def test_blocked_data_line_explains_why(plat):
    from qe.api.live_commentary import _data_text
    h = plat.cvmd.health(plat.now_ms)
    assert h["NIFTY"]["ticks_accepted"] > 0 and "reject_reasons" in h["NIFTY"]
    t = _data_text("BANKNIFTY", {"result": "BLOCKED", "reasons": ["DQ_NO_DATA"], "ticks_accepted": 0, "ticks_rejected": 12,
                                 "reject_reasons": {"DQ_OFF_TICK_LTP": 12}})
    assert "no valid index tick" in t and "DQ_OFF_TICK_LTP 12" in t


def test_volatility_state_from_history_while_the_classifier_warms_up(plat, monkeypatch):
    """11 Dec 2026: VOLATILITY STATE read Unknown until 14 five-minute bars existed."""
    from datetime import timedelta
    from qe.p06_oracle.validation import Day
    s = plat.candles.get("NSE_IDX_NIFTY", 1)
    n = len(s.closed)
    days = []
    for i, scale in enumerate([0.5, 0.6, 0.7, 0.8, 0.9, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7]):
        c = [24000.0] * 375
        days.append(Day(plat.session_date - timedelta(days=20 - i), c, [x + scale for x in c], [x - scale for x in c], c))
    monkeypatch.setattr(plat.ofv, "history", lambda u: days, raising=False)
    monkeypatch.setitem(plat.latest_regime, "NIFTY", {**plat.latest_regime["NIFTY"],
                        "dimensions": {**plat.latest_regime["NIFTY"]["dimensions"], "volatility": "UNKNOWN"}})
    k = K.KpiContext(plat, {"mode": "simulate"}, "NIFTY").get("vol_state")
    assert n >= 10 and k["status"] == "DERIVED" and k["value"] in ("Low", "Normal", "High", "Abnormal")
    assert "percentile" in k["hint"] and "12 trading days" in k["hint"]
