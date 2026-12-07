"""A new build extracted into a new folder finds the token and the data of the previous build."""
import os
import time

from qe.datalib import install_carry as ic


def _build(root, name, env=None, sessions=False):
    d = root / name
    d.mkdir(parents=True)
    (d / "BUILD_INFO.json").write_text("{}")
    if env:
        (d / ".env").write_text(env)
    if sessions:
        (d / "data" / "sessions" / "2026-12-07_101125").mkdir(parents=True)
    return d


def test_copies_env_and_moves_data_from_previous_build(tmp_path):
    old = _build(tmp_path, "QuantumEdge-AI-latest-2026-12-07-live", env="DHAN_CLIENT_ID=1\n", sessions=True)
    past = time.time() - 100
    os.utime(old, (past, past))
    new = _build(tmp_path, "QuantumEdge-AI-latest-2026-12-07-timezone")
    notes = ic.carry_over(new)
    assert (new / ".env").read_text() == "DHAN_CLIENT_ID=1\n"
    assert (tmp_path / "QuantumEdge-data" / "sessions" / "2026-12-07_101125").is_dir()
    assert not (old / "data").exists() and (old / ".env").exists()      # moved, nothing deleted
    assert len(notes) == 2
    assert ic.carry_over(new) == []                                    # second start: nothing to do


def test_leaves_existing_env_and_data_alone(tmp_path):
    _build(tmp_path, "QuantumEdge-AI-a", env="A=1\n", sessions=True)
    new = _build(tmp_path, "QuantumEdge-AI-b", env="B=2\n", sessions=True)
    assert ic.carry_over(new) == []
    assert (new / ".env").read_text() == "B=2\n"
    assert not (tmp_path / "QuantumEdge-data").exists()


def test_other_folder_names_untouched(tmp_path):
    _build(tmp_path, "QuantumEdge-AI-a", env="A=1\n", sessions=True)
    dev = _build(tmp_path, "QuantumEdge AI™")
    assert ic.carry_over(dev) == [] and not (dev / ".env").exists()


def test_falls_back_to_previous_data_when_the_move_is_not_possible(tmp_path):
    old = _build(tmp_path, "QuantumEdge-AI-a", sessions=True)
    new = _build(tmp_path, "QuantumEdge-AI-b")
    assert ic.previous_data(new) == old / "data"


def test_finished_backtests_survive_a_restart(tmp_path):
    from qe.research.backtest import BacktestJobs
    b = BacktestJobs(tmp_path)
    job = {"id": "abc", "state": "FINISHED", "started": 1.0, "sessions": ["2026-12-07_114142"], "sims": [], "done": 1,
           "total": 1, "runs": [], "error": None, "_stop": False, "auto": True}
    b._save(job)
    again = BacktestJobs(tmp_path)
    assert again.jobs["abc"]["state"] == "FINISHED" and again.jobs["abc"]["auto"] is True
    assert again.list()[0]["auto"] is True and again.running() is None
