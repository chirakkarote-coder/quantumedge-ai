"""Market closed: show the last market day from real 1-minute index history, and replay any past day."""
import csv
import math
import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from qe.datalib import index_day as ID

IST = timezone(timedelta(hours=5, minutes=30))


def write_rolling(root, days=("2026-12-02", "2026-12-03")):
    d = root / "csv" / "history" / "rolling"
    d.mkdir(parents=True, exist_ok=True)
    for u, base in (("NIFTY", 24500.0), ("BANKNIFTY", 52300.0)):
        with open(d / f"{u}_1min.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["time_ist", "epoch_s", "open", "high", "low", "close", "volume"])
            for k, day in enumerate(days):
                t0 = datetime.fromisoformat(day + "T09:15:00").replace(tzinfo=IST)
                px = base + 100 * k
                for i in range(375):
                    t = t0 + timedelta(minutes=i)
                    o, c = px, px + 3 * math.sin(i / 7) + 0.5
                    w.writerow([t.strftime("%Y-%m-%d %H:%M:%S"), int(t.timestamp()), o, max(o, c) + 1, min(o, c) - 1, c, 0])
                    px = c


def test_days_and_build(tmp_path):
    write_rolling(tmp_path)
    days = ID.available_days(tmp_path)
    assert [d["day"] for d in days] == ["2026-12-03", "2026-12-02"] and days[0]["bars"]["NIFTY"] == 375
    sdir = ID.build_index_day(tmp_path, "2026-12-03")
    man = (sdir / "manifest.json").read_text()
    assert '"DHANHQ_HISTORY_INDEX"' in man and '"simulated": false' in man
    assert sum(1 for _ in open(sdir / "observations.jsonl")) == 2 * 375 * 4
    assert ID.build_index_day(tmp_path, "2026-12-03") == sdir          # reused, not rebuilt
    try:
        ID.build_index_day(tmp_path, "2026-11-01")
        raise AssertionError("missing day must fail")
    except ValueError:
        pass


def test_autostart_shows_last_market_day_and_replay_any_day(tmp_path, monkeypatch):
    from qe.api import main as M
    write_rolling(tmp_path)
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    for k, v in (("QE_AUTOMATION", "0"), ("QE_CONTEXT_FEEDS", "0"), ("QE_AUTO_LIVE", "0"), ("QE_HISTORY_AUTO", "0"),
                 ("QE_ORACLE_WEEKLY", "0"), ("QE_CSV_EXPORT", "0")):
        monkeypatch.setenv(k, v)

    def wait():
        for _ in range(600):
            if M.runner.info.get("state") != "RUNNING":
                break
            time.sleep(0.05)

    with TestClient(M.app) as c:
        wait()
        info = c.get("/api/status").json()["run"]
        assert info["mode"] == "replay" and info["replay_day"] == "2026-12-03" and info["last_available"]
        assert info["day_source"] == "INDEX_HISTORY" and "SYNTHETIC" not in info["label"]
        rg = c.get("/api/regime").json()["regime"]
        assert "NIFTY" in rg and "BANKNIFTY" in rg
        days = c.get("/api/replay_days").json()["days"]
        assert [d["day"] for d in days] == ["2026-12-03", "2026-12-02"]
        r = c.post("/api/replay_day", json={"day": "2026-12-02", "speed": 0}).json()
        assert r["replay_day"] == "2026-12-02" and not r["last_available"]
        wait()
        assert c.post("/api/replay_day", json={"day": "2025-01-01"}).status_code == 404
        assert c.post("/api/replay_day", json={"day": "bad"}).status_code == 400
        assert not c.get("/api/execution").json().get("trades")


def test_recorded_day_with_gaps_is_filled_from_open_to_close(tmp_path, monkeypatch):
    import json
    from qe.api import main as M
    write_rolling(tmp_path, days=("2026-12-03",))
    sd = tmp_path / "sessions" / "2026-12-03_110000"
    sd.mkdir(parents=True)
    (sd / "universe.json").write_text(json.dumps({"instruments": [
        {"instrument_id": "NSE_IDX_NIFTY", "security_id": "13", "segment": "IDX_I", "underlying": "NIFTY",
         "kind": "IDX", "lot_size": 1, "tick_size": 0.05}]}))
    (sd / "manifest.json").write_text(json.dumps({"trading_date": "2026-12-03", "closed": True}))
    t0 = int(datetime.fromisoformat("2026-12-03T11:00:00+05:30").timestamp() * 1000)
    with open(sd / "observations.jsonl", "w") as fh:
        for i in range(0, 3600, 5):                      # one recorded hour, 11:00-12:00
            ms = t0 + i * 1000
            fh.write(json.dumps({"instrument_id": "NSE_IDX_NIFTY", "exchange_ms": ms, "receive_ms": ms,
                                 "process_ms": ms, "ltp": 24600 + (i % 50) / 10, "seq": i}) + "\n")
    (sd / "chain_snapshots.jsonl").write_text("")
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    for k, v in (("QE_AUTOMATION", "0"), ("QE_CONTEXT_FEEDS", "0"), ("QE_AUTO_LIVE", "0"), ("QE_HISTORY_AUTO", "0"),
                 ("QE_ORACLE_WEEKLY", "0"), ("QE_CSV_EXPORT", "0")):
        monkeypatch.setenv(k, v)
    with TestClient(M.app) as c:
        for _ in range(600):
            if M.runner.info.get("state") != "RUNNING":
                break
            time.sleep(0.05)
        info = c.get("/api/status").json()["run"]
        assert info["day_source"] == "RECORDED" and info["replay_day"] == "2026-12-03"
        bars = c.get("/api/candles/NIFTY", params={"sec": 60}).json()["bars"]
        hm = sorted({datetime.fromtimestamp(b["start_ms"] / 1000, IST).strftime("%H:%M") for b in bars})
        assert hm[0] <= "09:16" and hm[-1] >= "15:28" and "11:30" in hm


def test_option_history_day_is_merged_with_index_history(tmp_path):
    import json
    write_rolling(tmp_path, days=("2026-12-03",))
    hd = tmp_path / "sessions" / "2026-12-03_HIST_NIFTY"
    hd.mkdir(parents=True)
    (hd / "universe.json").write_text(json.dumps({"instruments": [
        {"instrument_id": "NSE_IDX_NIFTY", "underlying": "NIFTY", "kind": "IDX"},
        {"instrument_id": "OPT1", "underlying": "NIFTY", "kind": "CE", "strike": 24500, "expiry": "2026-12-08"}]}))
    (hd / "manifest.json").write_text(json.dumps({"trading_date": "2026-12-03", "source": "DHANHQ_HISTORY"}))
    (hd / "observations.jsonl").write_text(json.dumps({"instrument_id": "OPT1", "receive_ms": 1, "exchange_ms": 1,
                                                       "process_ms": 1, "ltp": 100}) + "\n")
    (hd / "chain_snapshots.jsonl").write_text(json.dumps({"snapshot_id": "x", "captured_ms": 5}) + "\n")
    assert ID.available_days(tmp_path)[0]["options"] == ["NIFTY"]
    sdir = ID.build_day(tmp_path, "2026-12-03")
    m = json.loads((sdir / "manifest.json").read_text())
    assert m["content"] == {"NIFTY": "OPTION_HISTORY", "BANKNIFTY": "INDEX_ONLY"}
    assert m["source"] == "DHANHQ_HISTORY_DAY" and m["modelled_spreads"] is True
    ids = {json.loads(line)["instrument_id"] for line in open(sdir / "observations.jsonl")}
    assert ids == {"OPT1", "NSE_IDX_BANKNIFTY"}                # NIFTY index comes from the history day itself
