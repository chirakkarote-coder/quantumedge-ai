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


def test_restarts_a_recorder_that_runs_with_an_old_token(tmp_path, monkeypatch):
    """11 Dec 2026: the token was refreshed while a recorder ran with the expired one; it never reconnected."""
    sup, st = make(tmp_path, monkeypatch)
    assert sup.tick() == "STARTING"
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "recorder.token").write_text(ls.token_fingerprint("tok"))
    st["rec"] = data / "sessions" / "2026-12-04_091500"
    assert sup.tick() == "LIVE"
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=newtok\n")      # refreshed token
    assert sup.tick() == "RESTARTING" and (data / "recorder.stop").exists()
    assert sup.tick() == "RESTARTING" and len(st["spawned"]) == 1                     # waits for the old one to save
    sup.proc.code = 0                                                                  # old recorder saved and exited
    st["rec"], st["info"] = None, {"mode": "live", "state": "FINISHED", "auto": True}
    st["t"] += 20
    assert sup.tick() == "STARTING" and len(st["spawned"]) == 2


def test_old_recorder_without_token_file_restarts_when_env_is_newer(tmp_path, monkeypatch):
    import os
    app = _app(tmp_path)
    data = app / "data"
    data.mkdir()
    (data / "recorder.pid").write_text("1")
    os.utime(data / "recorder.pid", (1000, 1000))
    os.utime(app / ".env", (5000, 5000))
    assert ls.recorder_token_stale(data, app / ".env")
    os.utime(app / ".env", (1002, 1002))
    assert not ls.recorder_token_stale(data, app / ".env")
    (data / "recorder.token").write_text(ls.token_fingerprint("tok"))
    os.utime(app / ".env", (9000, 9000))
    assert not ls.recorder_token_stale(data, app / ".env")                            # same token: no restart


def _rec(tmp_path, name, frames=b"", age_s=0.0):
    import os
    import time
    d = tmp_path / "data" / "sessions" / name
    d.mkdir(parents=True)
    (d / "universe.json").write_text("{}")
    (d / "raw_frames.bin").write_bytes(frames)
    t = time.time() - age_s
    for f in ("universe.json", "raw_frames.bin"):
        os.utime(d / f, (t, t))
    return d


def test_recorder_with_no_data_is_stopped_then_killed_and_replaced(tmp_path, monkeypatch):
    """11 Dec 2026: a recorder on an expired token kept reconnecting and wrote nothing; the app showed LIVE."""
    import time
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 4, 10, 20, tzinfo=IST))
    killed = []
    sup.killer = lambda pid: killed.append(pid) or True
    st["t"] = time.time()
    sup.clock = lambda: st["t"]
    assert sup.tick() == "STARTING"
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "recorder.token").write_text(ls.token_fingerprint("tok"))
    st["rec"] = _rec(tmp_path, "2026-12-04_091000", age_s=600)       # nothing received for 10 min
    sup.proc.pid = 4242
    assert sup.tick() == "RESTARTING" and (data / "recorder.stop").exists()
    st["t"] += ls.STOP_GRACE_S + 1
    assert sup.tick() == "RESTARTING" and killed == [4242]               # did not stop when asked: ended
    sup.proc.code = 1
    st["rec"], st["info"] = None, {"mode": "live", "state": "FINISHED", "auto": True}
    assert sup.tick() == "STARTING" and len(st["spawned"]) == 2


def test_dead_recorder_left_an_open_folder_starts_a_new_one(tmp_path, monkeypatch):
    import time
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 4, 10, 20, tzinfo=IST),
                   info={"mode": "live", "state": "RUNNING", "auto": True, "label": "LIVE: following DhanHQ recording 2026-12-04_091000"})
    st["t"] = time.time()
    sup.clock = lambda: st["t"]
    st["rec"] = _rec(tmp_path, "2026-12-04_091000", frames=b"x", age_s=900)  # no recorder process, silent 15 min
    assert sup.tick() == "STARTING" and len(st["spawned"]) == 1
    st["rec"] = tmp_path / "data" / "sessions" / "2026-12-04_102000"         # the new recorder's folder
    sup.proc.code = None
    assert sup.tick() == "LIVE" and st["followed"] == 1                       # switched to the new recording


def test_quiet_before_the_open_is_not_a_dead_recorder(tmp_path, monkeypatch):
    import time
    sup, st = make(tmp_path, monkeypatch, when=datetime(2026, 12, 4, 9, 16, tzinfo=IST),
                   info={"mode": "live", "state": "RUNNING", "auto": True, "label": "LIVE: following DhanHQ recording 2026-12-04_090000"})
    st["t"] = time.time()
    sup.clock = lambda: st["t"]
    st["rec"] = _rec(tmp_path, "2026-12-04_090000", age_s=960)                # started 09:00, open was 1 min ago
    assert sup.tick() == "LIVE" and not st["spawned"]
