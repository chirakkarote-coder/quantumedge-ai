"""23 Dec 2026: with no recording today, the app followed an unfinished recording of 11 Dec and labelled it LIVE."""
import pytest
from fastapi import HTTPException

from qe.api import main as m
from qe.p01_acquisition.live_source import latest_recording


def _rec(root, name):
    d = root / "sessions" / name
    d.mkdir(parents=True)
    (d / "observations.jsonl").write_text("")
    (d / "universe.json").write_text("{}")
    return d


def test_only_a_recording_of_the_given_day_counts_as_live(tmp_path):
    _rec(tmp_path, "2026-12-11_115726")
    assert latest_recording(tmp_path, "2026-12-23") is None
    d = _rec(tmp_path, "2026-12-23_091500")
    _rec(tmp_path, "2026-12-24_091500")
    assert latest_recording(tmp_path, "2026-12-23") == d


def test_the_app_never_follows_an_old_unfinished_recording_as_live(tmp_path, monkeypatch):
    _rec(tmp_path, "2026-12-11_115726")
    monkeypatch.setattr(m, "DATA_DIR", tmp_path)
    monkeypatch.setattr(m, "_today", lambda: "2026-12-23")
    assert m._latest_recording(tmp_path) is None
    r = m.Runner()
    for req in (m.RunRequest(mode="live"), m.RunRequest(mode="live", session="2026-12-11_115726")):
        with pytest.raises(HTTPException) as e:
            r.start(req)
        assert e.value.status_code == 409 and "today" in e.value.detail
