"""Live follow mode: tail a session the recorder is still writing, then finish
when the recorder gzips the files and writes the closed manifest."""
import gzip
import json
import threading
import time

from qe.p01_acquisition.live_source import follow_session, is_recording, latest_recording


def _obs(i, ms):
    return {"seq": i, "instrument_id": "NSE_IDX_NIFTY", "exchange_ms": ms, "receive_ms": ms, "process_ms": ms,
            "ltp": 24000 + i, "provenance": "REAL"}


def test_follow_reads_growing_files_then_gz_and_stops(tmp_path):
    d = tmp_path / "sessions" / "2026-12-03_091000"
    d.mkdir(parents=True)
    (d / "universe.json").write_text(json.dumps({"instruments": [
        {"instrument_id": "NSE_IDX_NIFTY", "underlying": "NIFTY", "kind": "INDEX", "segment": "IDX_I", "security_id": "13"}]}))
    obs = d / "observations.jsonl"
    obs.write_text("")
    assert is_recording(d) and latest_recording(tmp_path) == d
    clock = {"ms": 1_000_000}

    def writer():
        with open(obs, "a") as f:
            for i in range(5):
                f.write(json.dumps(_obs(i, 1_000_000 + i * 100)) + "\n")
                f.flush()
                time.sleep(0.05)
            f.write('{"seq": 99, "instrument_id": "NSE_IDX_NI')   # partial line, completed later
            f.flush()
        time.sleep(0.1)
        with open(obs, "a") as f:
            f.write('FTY", "receive_ms": 1000600, "ltp": 1}\n' + json.dumps(_obs(6, 1_000_700)) + "\n")
        time.sleep(0.1)
        with open(obs, "rb") as src, gzip.open(d / "observations.jsonl.gz", "wb") as dst:   # recorder close()
            dst.write(src.read())
        obs.unlink()
        (d / "manifest.json").write_text(json.dumps({"closed": "2026-12-03T15:35:00+05:30"}))

    t = threading.Thread(target=writer)
    t.start()
    out = list(follow_session(d, poll_s=0.02, hold_ms=0, now_ms=lambda: clock["ms"] + 10_000))
    t.join()
    assert out[0][1] == "universe"
    seqs = [item.seq for _, kind, item in out if kind == "obs"]
    assert seqs == [0, 1, 2, 3, 4, 99, 6]               # every record once, in order, partial line kept
    assert not is_recording(d)


def test_follow_stops_on_request(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    (d / "universe.json").write_text(json.dumps([]))
    (d / "observations.jsonl").write_text("")
    flag = {"stop": False}
    gen = follow_session(d, stop=lambda: flag["stop"], poll_s=0.01)
    assert next(gen)[1] == "universe"
    flag["stop"] = True
    assert list(gen) == []
