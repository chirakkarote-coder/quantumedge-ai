"""Replay session: calendar of replayable days, play / pause / step / jump controls, fidelity badge,
fetch-on-demand from DhanHQ history and MODELLED Greeks on history days."""
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from qe.datalib import replay_calendar as RC
from qe.datalib.market_hours import IST

from test_history_session import fake_post_factory
from test_index_day import write_rolling


def _env(monkeypatch, M, root):
    monkeypatch.setattr(M, "DATA_DIR", root)
    for k, v in (("QE_AUTOMATION", "0"), ("QE_CONTEXT_FEEDS", "0"), ("QE_AUTO_LIVE", "0"), ("QE_HISTORY_AUTO", "0"),
                 ("QE_ORACLE_WEEKLY", "0"), ("QE_CSV_EXPORT", "0"), ("QE_AUTOSTART", "0")):
        monkeypatch.setenv(k, v)


def _until(cond, n=800):
    for _ in range(n):
        if cond():
            return True
        time.sleep(0.025)
    return False


def _hm(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%H:%M")


def test_calendar_statuses(tmp_path):
    write_rolling(tmp_path, days=("2026-12-02", "2026-12-03"))
    m = RC.month(tmp_path, "2026-12", date(2026, 12, 6), {"2026-12-01": "2026-12-01_091000"})
    by = {d["day"]: d for d in m["days"]}
    assert by["2026-12-01"]["status"] == "RECORDED" and by["2026-12-01"]["fidelity"] == "RECORDED"
    assert by["2026-12-02"]["status"] == "INDEX" and by["2026-12-02"]["fidelity"] == "HISTORICAL-RECONSTRUCTED"
    assert by["2026-12-04"]["status"] == "FETCHABLE"
    assert by["2026-12-05"]["status"] == "WEEKEND"
    assert by["2026-12-07"]["status"] == "FUTURE"
    assert by["2026-12-25"]["status"] == "HOLIDAY" and by["2026-12-25"]["holiday"] == "Christmas"
    old = RC.month(tmp_path, "2020-06", date(2026, 12, 6), {})
    assert {d["status"] for d in old["days"]} <= {"TOO_OLD", "WEEKEND", "HOLIDAY"}
    assert len(RC.SOURCES) == 4


def test_play_pause_step_and_jump(tmp_path, monkeypatch):
    from qe.api import main as M
    write_rolling(tmp_path, days=("2026-12-02", "2026-12-03"))
    _env(monkeypatch, M, tmp_path)
    with TestClient(M.app) as c:
        cal = c.get("/api/replay/calendar", params={"month": "2026-12"}).json()
        assert any(d["day"] == "2026-12-03" and d["status"] == "INDEX" for d in cal["days"])
        assert c.post("/api/replay/start", json={"day": "2026-12-05"}).status_code == 422      # Saturday
        assert c.post("/api/replay/start", json={"day": "2099-01-05"}).status_code == 422      # future
        r = c.post("/api/replay/start", json={"day": "2026-12-03", "fetch": False, "paused": True, "speed": 60}).json()
        assert r["started"] and r["run"]["replay_day"] == "2026-12-03"
        st = c.get("/api/replay/state").json()
        assert st["active"] and st["fidelity"] == "HISTORICAL-RECONSTRUCTED" and st["bid_ask"] == "MODELLED"
        assert _until(lambda: c.get("/api/replay/state").json()["paused"])
        assert not c.get("/api/replay/state").json()["clock_ms"]              # nothing played yet

        c.post("/api/replay/control", json={"action": "step"})              # one 1-minute bar
        assert _until(lambda: (s := c.get("/api/replay/state").json())["paused"] and s["clock_ms"])
        assert _hm(c.get("/api/replay/state").json()["clock_ms"]) == "09:15"
        c.post("/api/replay/control", json={"action": "step", "minutes": 5})
        assert _until(lambda: _hm(c.get("/api/replay/state").json()["clock_ms"] or 0) == "09:20"
                      and c.get("/api/replay/state").json()["paused"])

        c.post("/api/replay/control", json={"action": "seek", "time": "12:00"})  # forward jump stays paused
        assert _until(lambda: _hm(c.get("/api/replay/state").json()["clock_ms"] or 0) == "11:59"
                      and c.get("/api/replay/state").json()["paused"])
        clock = c.get("/api/replay/state").json()["clock_ms"]
        time.sleep(0.3)
        assert c.get("/api/replay/state").json()["clock_ms"] == clock          # paused means paused

        c.post("/api/replay/control", json={"action": "seek", "time": "10:00"})  # backward: re-opens the day
        assert _until(lambda: _hm(c.get("/api/replay/state").json()["clock_ms"] or 0) == "09:59"
                      and c.get("/api/replay/state").json()["paused"])

        c.post("/api/replay/control", json={"action": "speed", "speed": 0})
        assert c.get("/api/replay/state").json()["speed"] == 0
        c.post("/api/replay/control", json={"action": "play"})
        assert _until(lambda: c.get("/api/replay/state").json()["state"] == "FINISHED")
        assert _hm(c.get("/api/replay/state").json()["clock_ms"]) == "15:29"
        assert c.post("/api/replay/control", json={"action": "play"}).status_code == 400
        assert c.post("/api/replay/control", json={"action": "bogus"}).status_code == 400
        c.post("/api/replay/control", json={"action": "restart"})
        assert _until(lambda: c.get("/api/replay/state").json()["state"] == "RUNNING")
        c.post("/api/stop")


def test_fetch_on_demand_builds_and_opens_the_day(tmp_path, monkeypatch):
    from qe.api import main as M
    from qe.datalib import history_session as hs
    day = date(2026, 12, 2)
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    post, calls = fake_post_factory(day)
    _env(monkeypatch, M, tmp_path)
    monkeypatch.setattr(M, "history_days", hs.HistorySessions(tmp_path / ".env", tmp_path, post=post, sleep=lambda s: None))
    monkeypatch.setattr(M.csv_exporter, "run_once", lambda *a, **k: [])
    M._replay_pending.clear()
    with TestClient(M.app) as c:
        r = c.post("/api/replay/start", json={"day": day.isoformat(), "underlyings": ["NIFTY"], "paused": False,
                                              "speed": 0, "start_at": "09:30"}).json()
        assert not r["started"] and r["pending"]["state"] == "FETCHING"
        assert _until(lambda: (M._replay_pending.get("state") in ("STARTED", "FAILED")))
        assert M._replay_pending["state"] == "STARTED", M._replay_pending
        assert _until(lambda: c.get("/api/replay/state").json()["state"] == "FINISHED")
        st = c.get("/api/replay/state").json()
        assert st["day"] == "2026-12-02" and st["fidelity"] == "HISTORICAL-RECONSTRUCTED"
        assert st["day_source"] == "OPTION_HISTORY" and st["greeks"].startswith("MODELLED")
        assert "rollingoption" in calls
        opt = c.get("/api/options/NIFTY").json()
        a = opt["chains"][0]
        assert a.get("greeks_source") == "MODELLED", list(a)[:20]
        row = next(x for x in a["rows"] if x.get("ce_delta") is not None)
        assert 0 < row["ce_delta"] < 1 and row["pe_delta"] < 0
        assert (tmp_path / "sessions" / "2026-12-02_HIST_NIFTY" / "manifest.json").exists()
        # complete trade analysis of the replayed day
        an = c.get("/api/replay/analysis").json()
        assert an["status"] == "UNVALIDATED" and an["fidelity"] == "HISTORICAL-RECONSTRUCTED" and an["available"]
        pt = an["possible_trades"]
        assert len(pt) >= 20 and all(r["verdict"] for r in pt), an["skipped"]
        assert {r["u"] for r in pt} == {"NIFTY"} and all(r["entry"] >= "09:30" for r in pt)    # opened at 09:30
        closed = [r for r in pt if r["net"] is not None]
        assert closed and all(r["exit"] for r in closed)
        assert an["summary"]["possible"]["n"] == len(closed) and an["by_strategy"]
        assert an["summary"]["decisions"] > 0 and an["method"]
        assert any(r["verdict"] == "BLOCKED" and r["reasons"] for r in pt) or any(r["verdict"] != "BLOCKED" for r in pt)
        csvd = tmp_path / "csv" / "replay" / "2026-12-02"
        assert (csvd / "possible_trades.csv").exists() and (csvd / "README.txt").exists()       # saved at the end
        assert c.post("/api/replay/analysis/export").json()["files"]["possible_trades.csv"] == len(pt)
        # second open of the same day is immediate: nothing to fetch
        r = c.post("/api/replay/start", json={"day": day.isoformat(), "underlyings": ["NIFTY"], "speed": 0}).json()
        assert r["started"]
        c.post("/api/stop")


@pytest.mark.parametrize("setting, exports", [("0", 0), ("1", 1)])
def test_replay_fetch_follows_the_csv_export_setting(tmp_path, monkeypatch, setting, exports):
    """QE_CSV_EXPORT=0 must hold after a history fetch too: run_once() copies every session, not just the new one."""
    from qe.api import main as M
    _env(monkeypatch, M, tmp_path)
    monkeypatch.setenv("QE_CSV_EXPORT", setting)
    ran, launched = [], []
    monkeypatch.setattr(M.csv_exporter, "run_once", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(M, "_replay_launch", lambda *a, **k: launched.append(a))
    M._replay_pending.clear()
    M._replay_wait_and_launch("no-such-job", "2026-12-02", 0, True, None)
    assert len(ran) == exports
    assert len(launched) == 1 and M._replay_pending["state"] == "STARTED"
    M._replay_pending.clear()


def test_model_greeks_only_when_missing():
    from qe.p01_acquisition.recorder_source import chain_from_record
    rec = {"snapshot_id": "x", "underlying": "NIFTY", "expiry": "2026-12-08",
           "captured_ms": int(datetime(2026, 12, 2, 11, 0, tzinfo=IST).timestamp() * 1000), "provenance": "ESTIMATED",
           "response": {"data": {"last_price": 25000.0, "oc": {
               "25000.000000": {"ce": {"last_price": 150.0, "implied_volatility": 12.0},
                                "pe": {"last_price": 140.0}}}}}}
    s = chain_from_record(rec)
    assert s.greeks_source == "MODELLED"
    ce, pe = s.row(25000.0, "CE"), s.row(25000.0, "PE")
    assert 0.45 < ce.delta < 0.6 and -0.55 < pe.delta < -0.4 and ce.gamma > 0
    rec["provenance"] = "REAL"                     # recorded chains keep DhanHQ's own (here: none) Greeks
    assert chain_from_record(rec).greeks_source == "DHANHQ"
