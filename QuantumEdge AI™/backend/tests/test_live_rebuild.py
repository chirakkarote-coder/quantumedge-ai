"""A live run started without a DhanHQ token is rebuilt from 09:15 once the token arrives."""
from qe.api import main


def test_backfill_missing_only_for_live_run_without_token(monkeypatch):
    r = main.runner
    monkeypatch.setattr(r, "info", {"mode": "live", "state": "RUNNING"})
    monkeypatch.setattr(r, "feed", {"backfill": {"from_ms": None, "dhan": ["No DhanHQ token in .env, ..."]}})
    assert main._backfill_missing()
    monkeypatch.setattr(r, "feed", {"backfill": {"from_ms": 1, "dhan": ["NSE_IDX_NIFTY: 150 DhanHQ 1-minute candles"]}})
    assert not main._backfill_missing()
    monkeypatch.setattr(r, "info", {"mode": "replay", "state": "RUNNING"})
    monkeypatch.setattr(r, "feed", {"backfill": {"from_ms": None, "dhan": ["No DhanHQ token in .env"]}})
    assert not main._backfill_missing()


def test_rebuild_refused_with_open_paper_position(monkeypatch):
    class T:
        status = "OPEN"

    class P:
        trades = {"x": T()}
    monkeypatch.setattr(main.runner, "platform", P())
    called = []
    monkeypatch.setattr(main, "_follow_live", lambda: called.append(1))
    assert "open" in main._rebuild_live("test")
    assert not called
