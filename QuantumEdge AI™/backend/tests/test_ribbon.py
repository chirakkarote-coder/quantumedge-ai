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
