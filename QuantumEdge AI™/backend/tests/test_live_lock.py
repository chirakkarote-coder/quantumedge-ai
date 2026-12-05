from qe.config import Config
from qe.p00_platform.mode import scan_for_order_routes, verify_live_lock


def test_lock_engaged_by_default(cfg):
    st = verify_live_lock(cfg)
    assert st.engaged and st.mode == "PAPER"


def test_live_mode_in_config_fails_lock(cfg):
    bad = Config({**cfg, "operating_mode": "LIVE"})
    st = verify_live_lock(bad)
    assert not st.engaged and st.problems


def test_live_mode_in_env_fails_lock(cfg, monkeypatch):
    monkeypatch.setenv("QE_OPERATING_MODE", "LIVE")
    assert not verify_live_lock(cfg).engaged


def test_no_order_routes_in_package():
    assert scan_for_order_routes() == []


def test_platform_halts_when_lock_fails(cfg):
    from datetime import date
    from qe.pipeline import Platform
    from tests.helpers import universe
    p = Platform(Config({**cfg, "operating_mode": "LIVE"}), universe(), date(2026, 12, 3))
    assert p.state.state.value == "HALTED"
    assert p.state.new_entries_allowed("NIFTY")[0] is False
