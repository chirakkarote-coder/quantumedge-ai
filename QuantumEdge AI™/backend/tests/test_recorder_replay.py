"""Replay a session written by the DhanHQ recorder (repo root recorder/,
package qe_recorder). Skipped when the recorder package is not installed."""
from datetime import date

import pytest

qe_recorder = pytest.importorskip("qe_recorder.simulate")


def test_replay_recorder_session(tmp_path):
    from qe.config import get_config
    from qe.p01_acquisition.recorder_source import iter_session, load_manifest, load_universe
    from qe.pipeline import Platform

    qe_recorder.generate_session(tmp_path, date(2026, 12, 3), step_s=30.0)
    session = next((tmp_path / "sessions").iterdir())
    manifest = load_manifest(session)
    p = Platform(get_config(), load_universe(session), date(2026, 12, 3),
                 deterministic_seed="rec", allow_synthetic=bool(manifest.get("simulated")))
    p.run(iter_session(session))
    assert p.selections, "decision cycles should run on recorder data"
    # A simulated recorder session must be labelled SYNTHETIC, never REAL.
    assert p.status()["provenance_seen"] == ["SYNTHETIC"]
