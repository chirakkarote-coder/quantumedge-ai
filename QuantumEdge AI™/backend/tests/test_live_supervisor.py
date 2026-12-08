"""The app goes live by itself: starts the DhanHQ recorder in market hours and follows it."""
from datetime import datetime

from qe.datalib import live_supervisor as ls
from qe.datalib.market_hours import IST


class FakeProc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


def _app(tmp_path, token=True):
    (tmp_path / "tools").mkdir(parents=True)
    (tmp_path / "tools" / "record.py").write_text("")
    (tmp_path / "recorder" / "src" / "qe_recorder").mkdir(parents=True)
    if token:
        (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    return tmp_path


def make(tmp_path, monkeypatch, when=datetime(2026, 12, 4, 9, 33, tzinfo=IST), token=True, info=None):
    monkeypatch.delenv("QE_AUTO_LIVE", raising=False)
    monkeypatch.delenv("QE_AUTOSTART", raising=False)
    app = _app(tmp_path, token)
    st = {"info": info if info is not None else {"mode": "replay", "state": "FINISHED", "auto": True}, "rec": None,
          "spawned": [], "followed": 0, "t": 1000.0}

    def spawn(root, data, log):
        st["spawned"].append(log.name)
        return FakeProc()

    def follow():
        st["followed"] += 1
        st["info"] = {"mode": "live", "state": "RUNNING", "auto": True}
        return None

    sup = ls.LiveSupervisor(app, app / "data", app / ".env", lambda: st["info"], follow, lambda d: st["rec"],
                            spawn=spawn, now=lambda: when, clock=lambda: st["t"])
    return sup, st


def test_starts_recorder_in_market_hours_and_follows(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch)
    assert sup.tick() == "STARTING" and st["spawned"] == ["recorder_2026-12-04.log"]
    assert sup.tick() == "WAITING" and len(st["spawned"]) == 1           # never a second recorder
    st["rec"] = tmp_path / "data" / "sessions" / "2026-12-04_091500"
    assert sup.tick() == "LIVE" and st["followed"] == 1
    assert sup.tick() == "LIVE" and st["followed"] == 1


def test_leaves_a_session_the_user_picked(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch, info={"mode": "replay", "state": "RUNNING"})
    st["rec"] = tmp_path / "data" / "sessions" / "x"
    assert sup.tick() == "RECORDING" and st["followed"] == 0


def test_closed_market_no_token_and_disabled(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 5, 10, 0, tzinfo=IST))     # Saturday
    assert sup.tick() == "MARKET CLOSED" and not st["spawned"]
    sup2, st2 = make(tmp_path / "b", monkeypatch, token=False)
    assert sup2.tick() == "NO TOKEN" and "Administration" in sup2.reason
    monkeypatch.setenv("QE_AUTO_LIVE", "0")
    assert sup.tick() == "DISABLED"


def test_retries_are_limited(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch)
    sup.spawn = lambda *a: FakeProc(code=1)
    for i in range(3):
        st["t"] += ls.RETRY_S + 1
        assert sup.tick() == "STARTING"
        sup.tick()                       # sees the exit, waits
    st["t"] += ls.RETRY_S + 1
    assert sup.tick() == "FAILED" and "exit code 1" in sup.last_error
    sup.spawn = lambda *a: FakeProc()
    assert sup.manual_start() == "STARTING"


def test_run_bat_option_2_is_not_duplicated(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch)
    monkeypatch.setenv("QE_AUTOSTART", "live")
    assert sup.tick() == "WAITING" and not st["spawned"]


def test_stop_writes_stop_file(tmp_path, monkeypatch):
    sup, st = make(tmp_path, monkeypatch)
    sup.stop_recorder()
    assert (tmp_path / "data" / "recorder.stop").exists()
    st["t"] += 10_000
    assert sup.tick() == "FAILED" and not st["spawned"]       # not restarted by itself after a stop


def test_restarts_recorder_in_fo_extension_until_record_stop(tmp_path, monkeypatch):
    """F&O trades to 15:45 from 7 Dec 2026; the recorder runs to 15:50. A start at 15:38 must go ahead."""
    monkeypatch.delenv("QE_RECORD_UNTIL", raising=False)
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 7, 15, 38, tzinfo=IST))
    assert sup.tick() == "STARTING"


def test_closed_after_record_stop(tmp_path, monkeypatch):
    monkeypatch.delenv("QE_RECORD_UNTIL", raising=False)
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 7, 15, 51, tzinfo=IST))
    assert sup.tick() == "MARKET CLOSED" and not st["spawned"]


def test_option_2_window_that_never_starts_is_replaced_by_the_app(tmp_path, monkeypatch):
    # 7 Dec 2026: run.bat option 2's recorder window did not start, and the app waited for it all morning.
    sup, st = make(tmp_path, monkeypatch)
    monkeypatch.setenv("QE_AUTOSTART", "live")
    assert sup.tick() == "WAITING" and not st["spawned"]
    st["t"] += ls.OPTION2_GRACE_S + 1
    assert sup.tick() == "STARTING" and st["spawned"] == ["recorder_2026-12-04.log"]


def test_replay_picked_the_evening_before_gives_way_to_live(tmp_path, monkeypatch):
    evening = datetime(2026, 12, 3, 21, 0, tzinfo=IST).timestamp()
    sup, st = make(tmp_path, monkeypatch, info={"mode": "replay", "state": "FINISHED", "started_wall": evening})
    st["rec"] = tmp_path / "data" / "sessions" / "2026-12-04_091500"
    assert sup.tick() == "LIVE" and st["followed"] == 1
    # ...but a replay picked during today's session is still left alone
    today = datetime(2026, 12, 4, 9, 20, tzinfo=IST).timestamp()
    sup, st = make(tmp_path / "b", monkeypatch, info={"mode": "replay", "state": "FINISHED", "started_wall": today})
    st["rec"] = tmp_path / "data" / "sessions" / "2026-12-04_091500"
    assert sup.tick() == "RECORDING" and st["followed"] == 0
