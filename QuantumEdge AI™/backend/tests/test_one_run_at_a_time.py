"""23 Dec 2026: a second start 18 s after the first left two live engines running in one app, each saving decisions
(also on 17 Dec). Two engines could each open and save the same trade."""
import threading
import time

import pytest

from qe.api import main as m


@pytest.fixture
def slow_runner(monkeypatch):
    """A runner whose engine loop is busy inside one long step (as in the morning catch-up) when it is asked to stop."""
    r = m.Runner()
    gate, steps = threading.Event(), []

    class P:
        catching_up = False

        def __init__(self, name): self.name = name

        def step(self, *a):
            steps.append(self.name)
            if self.name == "old":
                gate.wait(10)

        def end_of_session(self): steps.append(self.name + "-ended")

    def events():
        while True:
            time.sleep(0.01)
            yield 1, "obs", None
    return r, P, events, gate, steps


def test_a_replaced_run_stops_even_when_it_did_not_stop_in_time(slow_runner):
    r, P, events, gate, steps = slow_runner
    r.stop_wait_s = 0.1
    r._launch(P("old"), events(), 0.0, {"state": "RUNNING", "label": "old"})
    old = r.thread
    while not steps:
        time.sleep(0.01)
    r.stop()                                    # times out: the old engine is still inside its step
    r._launch(P("new"), events(), 0.0, {"state": "RUNNING", "label": "new"})
    gate.set()
    old.join(5)
    assert not old.is_alive(), "two engines are running"
    n = steps.count("old")
    time.sleep(0.1)
    assert steps.count("old") == n and r.thread.is_alive()
    assert r.info == {"state": "RUNNING", "label": "new"}       # the old run's end does not change the new run's state
    r.stop()


def test_two_starts_at_the_same_time_run_one_after_the_other(monkeypatch):
    r = m.Runner()
    inside, most = [], []

    def body(req):
        inside.append(1)
        most.append(len(inside))
        time.sleep(0.05)
        inside.pop()
        return {}
    monkeypatch.setattr(r, "_start", body, raising=False)
    ts = [threading.Thread(target=r.start, args=(m.RunRequest(mode="live"),)) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert most == [1, 1, 1]


def test_following_the_recording_already_followed_does_not_restart_it(tmp_path, monkeypatch):
    rec = tmp_path / "2026-12-23_134428"
    starts = []
    monkeypatch.setattr(m, "_latest_recording", lambda d: rec)
    monkeypatch.setattr(m.runner, "start", lambda req: starts.append(req) or {})
    monkeypatch.setattr(m.runner, "info", {"mode": "live", "state": "RUNNING"})
    monkeypatch.setattr(m.runner, "session_dir", rec)
    assert m._follow_live() is None and starts == []
    monkeypatch.setattr(m.runner, "session_dir", tmp_path / "2026-12-23_091500")
    assert m._follow_live() is None and len(starts) == 1


def test_the_option_2_start_leaves_a_live_run_that_the_supervisor_already_started(monkeypatch):
    starts = []

    def start(req):
        starts.append(req)
        if len(starts) == 1:                     # nothing to follow yet; meanwhile the supervisor starts the live run
            monkeypatch.setattr(m.runner, "info", {"mode": "live", "state": "RUNNING"})
            raise m.HTTPException(409, "no recording yet")
        return {}
    monkeypatch.setattr(m.runner, "info", {})
    monkeypatch.setattr(m.runner, "start", start)
    assert m._autostart_live(sleep=lambda s: None, in_window=lambda: True) is True
    assert len(starts) == 1
