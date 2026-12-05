"""The single launcher (run.bat) and QE_AUTOSTART=live."""
from pathlib import Path

from qe.api import main as M

APP = Path(__file__).resolve().parents[2]


def test_autostart_live_waits_and_never_falls_back_to_simulation(monkeypatch):
    calls = []

    def start(req):
        calls.append(req.mode)
        raise M.HTTPException(409, "no recording")

    monkeypatch.setattr(M.runner, "start", start)
    t = iter(range(0, 1000, 10))
    ok = M._autostart_live(wait_s=25, step_s=0, clock=lambda: next(t), sleep=lambda s: None, in_window=lambda: True)
    assert ok is False and calls and set(calls) == {"live"}
    assert M.runner.info["state"] == "IDLE" and "LIVE" in M.runner.info["label"]


def test_autostart_live_starts_when_recording_appears(monkeypatch):
    seen = []

    def start(req):
        seen.append(req.mode)
        if len(seen) < 3:
            raise M.HTTPException(409, "not yet")
        return {}

    monkeypatch.setattr(M.runner, "start", start)
    assert M._autostart_live(wait_s=1e9, step_s=0, sleep=lambda s: None, in_window=lambda: True) is True and seen == ["live"] * 3


def test_one_launcher_covers_app_live_record_and_tests():
    bat = (APP / "run.bat").read_text(encoding="utf-8")
    for word in (":mode_app", ":mode_live", ":mode_record", ":mode_test", "QE_AUTOSTART=live", "choice "):
        assert word in bat, word
    assert not (APP / "record.bat").exists() and not (APP / "run-tests.bat").exists()
    assert "place_order" not in bat and "/v2/orders" not in bat


def test_live_window_is_market_hours_on_trading_days():
    from datetime import datetime
    from qe.datalib.market_hours import IST
    assert M._live_window(datetime(2026, 12, 4, 10, 0, tzinfo=IST)) is True        # Friday 10:00
    assert M._live_window(datetime(2026, 12, 5, 1, 19, tzinfo=IST)) is False       # Saturday after midnight
    assert M._live_window(datetime(2026, 12, 4, 20, 0, tzinfo=IST)) is False       # Friday evening
