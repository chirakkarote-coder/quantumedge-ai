"""Market status, CSV copies of sessions and quote snapshots, DhanHQ history fetch jobs."""
import csv
import json
import time
from datetime import date, datetime

from qe.datalib import csv_export as cx
from qe.datalib import history as hist
from qe.datalib import market_hours as mh
from qe.datalib import quotes_csv as qc

IST = mh.IST
T0 = int(datetime(2026, 12, 3, 9, 15, 0, tzinfo=IST).timestamp() * 1000)


def test_market_status():
    s = mh.status(datetime(2026, 12, 3, 10, 0, tzinfo=IST))
    assert s["state"] == "OPEN" and s["calendar_known"]
    assert mh.status(datetime(2026, 12, 3, 9, 5, tzinfo=IST))["state"] == "PRE-OPEN"
    sat = mh.status(datetime(2026, 12, 5, 11, 0, tzinfo=IST))
    assert sat["state"] == "CLOSED" and sat["reason"] == "Weekend" and sat["next_open"].startswith("2026-12-07T09:15")
    xmas = mh.status(datetime(2026, 12, 25, 11, 0, tzinfo=IST))
    assert xmas["state"] == "CLOSED" and xmas["holiday"] == "Christmas"
    eve = mh.status(datetime(2026, 12, 24, 16, 0, tzinfo=IST))
    assert eve["reason"].startswith("After") and eve["next_open"].startswith("2026-12-28T09:15")
    assert not mh.status(datetime(2027, 1, 4, 10, 0, tzinfo=IST))["calendar_known"]
    assert not mh.market_open(datetime(2026, 1, 26, 10, 0, tzinfo=IST))      # Republic Day


def _session(root, name="2026-12-03_091500", simulated=False):
    d = root / "sessions" / name
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"trading_date": "2026-12-03", "simulated": simulated, "closed": True}))
    (d / "universe.json").write_text(json.dumps({"instruments": [
        {"instrument_id": "NSE_IDX_NIFTY", "security_id": "13", "segment": "IDX_I", "underlying": "NIFTY", "kind": "IDX"}]}))
    obs = [{"segment": "IDX_I", "security_id": "13", "receive_ms": T0 + i * 20_000, "exchange_ms": T0 + i * 20_000,
            "ltp": 26000 + i, "instrument_id": "NSE_IDX_NIFTY"} for i in range(6)]
    obs.append({"segment": "NSE_EQ", "security_id": "1333", "receive_ms": T0 + 1000, "ltp": 1700.5, "volume": 10,
                "instrument_id": None})
    (d / "observations.jsonl").write_text("\n".join(json.dumps(o) for o in obs) + "\n")
    (d / "chain_snapshots.jsonl").write_text(json.dumps({"snapshot_id": "s1", "underlying": "NIFTY", "expiry": "2026-12-29",
        "captured_ms": T0, "response": {"data": {"last_price": 26000, "oc": {"26000.000000": {
            "ce": {"last_price": 120.5, "oi": 1000, "implied_volatility": 12.1, "greeks": {"delta": 0.5}},
            "pe": {"last_price": 110.0, "oi": 900}}}}}}) + "\n")
    (d / "depth20.jsonl").write_text(json.dumps({"instrument_id": "NSE_IDX_NIFTY", "segment": "NSE_FNO", "security_id": "1",
                                                 "side": "BID", "receive_ms": T0, "levels": [[100.0, 75, 1], [99.95, 150, 2]]}) + "\n")
    (d / "extra_segments.json").write_text(json.dumps({"contracts": {"NSE_EQ:1333": {
        "seg": "NSE_EQ", "sid": "1333", "group": "STOCK", "underlying": "HDFCBANK", "kind": "EQ", "symbol": "HDFCBANK"}}}))
    return d


def test_session_csv_export(tmp_path):
    d = _session(tmp_path)
    assert not cx.is_exported(tmp_path, d)
    assert cx.export_pending(tmp_path) == [d.name]
    out = tmp_path / "csv" / "sessions" / d.name
    names = sorted(p.name for p in out.iterdir())
    assert "2026-12-03_NIFTY_ticks.csv" in names and "2026-12-03_NIFTY_option_chain.csv" in names
    assert "2026-12-03_market_board_ticks.csv" in names and "2026-12-03_depth20.csv" in names and "README.txt" in names
    bars = list(csv.DictReader(open(out / "2026-12-03_NIFTY_1min.csv")))
    assert [(b["minute_ist"][-5:], b["open"], b["high"], b["close"], b["ticks"]) for b in bars] == [
        ("09:15", "26000", "26002", "26002", "3"), ("09:16", "26003", "26005", "26005", "3")]
    chain = list(csv.DictReader(open(out / "2026-12-03_NIFTY_option_chain.csv")))
    assert {(c["type"], c["ltp"]) for c in chain} == {("CE", "120.5"), ("PE", "110.0")} and chain[0]["delta"] == "0.5"
    board = list(csv.DictReader(open(out / "2026-12-03_market_board_ticks.csv")))
    assert board[0]["instrument"] == "HDFCBANK" and board[0]["group"] == "STOCK"
    depth = list(csv.DictReader(open(out / "2026-12-03_depth20.csv")))
    assert depth[0]["L2_price"] == "99.95" and depth[0]["L3_price"] == ""
    assert cx.is_exported(tmp_path, d) and cx.export_pending(tmp_path) == []
    listed = cx.list_sessions(tmp_path)[0]
    assert listed["csv"]["current"] and listed["replayable"]


def test_simulated_session_is_labelled(tmp_path):
    d = _session(tmp_path, simulated=True)
    cx.export_session(tmp_path, d)
    out = tmp_path / "csv" / "sessions" / f"SIMULATED_{d.name}"
    assert all(p.name.startswith("SIMULATED_") for p in out.glob("*.csv"))
    assert "SIMULATED DATA" in (out / "README.txt").read_text()


def test_quote_snapshot_roundtrip_and_board_fallback(tmp_path):
    latest = {"IDX_I:13": {"ltp": 26000.0, "prev_close": 25900.0}, "NSE_EQ:1333": {"ltp": 1700.0, "volume": 5},
              "NSE_FNO:1": {"ltp": 120.0, "oi": 1000}}
    contracts = {"NSE_EQ:1333": {"seg": "NSE_EQ", "sid": "1333", "group": "STOCK", "underlying": "HDFCBANK", "kind": "EQ",
                                 "symbol": "HDFCBANK"},
                 "NSE_FNO:1": {"seg": "NSE_FNO", "sid": "1", "group": "INDEX_OPTION", "underlying": "NIFTY", "kind": "CE",
                               "expiry": "2026-12-29", "strike": 26000}}
    p = qc.save_snapshot(tmp_path, latest, contracts, {"NIFTY": "IDX_I:13"}, T0)
    assert p.name == "2026-12-03_dhan_quotes.csv"
    snap = qc.load_last(tmp_path)
    assert snap["idx"] == {"NIFTY": "IDX_I:13"} and snap["latest"]["NSE_FNO:1"]["oi"] == 1000
    assert snap["contracts"]["NSE_FNO:1"]["strike"] == 26000

    from qe.board.rest_board import RestBoardService
    svc = RestBoardService(tmp_path / ".env", tmp_path, tmp_path)      # no token: the fetch fails
    b, st = svc.get()
    assert st["status"] == "SAVED" and "last saved" in st["message"] and b.spot("NIFTY") == 26000.0


def test_index_quotes_fall_back_to_saved(tmp_path):
    from qe.context.dhan_quotes import DhanQuotes
    qc.save_snapshot(tmp_path, {"IDX_I:13": {"ltp": 26000.0, "open": 25950, "high": 26050, "low": 25900, "prev_close": 25800.0}},
                     {}, {"NIFTY": "IDX_I:13"}, T0, name="dhan_index_ohlc")
    s = DhanQuotes(tmp_path / ".env", tmp_path, tmp_path).snapshot()
    assert s["status"] == "SAVED" and s["rows"]["NIFTY"]["last"] == 26000.0 and s["rows"]["NIFTY"]["change_pct"] == 0.78


def _wait(jobs, jid):
    for _ in range(100):
        j = [x for x in jobs.list() if x["id"] == jid][0]
        if j["state"] != "RUNNING":
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_candle_fetch_chunks_and_writes(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    calls = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        calls.append((url, b))
        t = int(datetime.fromisoformat(b["fromDate"]).replace(tzinfo=IST).timestamp()) + 9 * 3600 + 900
        return 200, json.dumps({"open": [1, 2], "high": [2, 3], "low": [0.5, 1], "close": [1.5, 2.5], "volume": [10, 20],
                                "timestamp": [t, t + 60], "open_interest": [0, 0]}).encode()

    jobs = hist.HistoryJobs(tmp_path / ".env", tmp_path, post=post, sleep=lambda s: None)
    j = jobs.start_candles([{"name": "NIFTY", "segment": "IDX_I", "instrument": "INDEX", "security_id": "13"}],
                           "1", "2026-06-01", "2026-09-30")
    j = _wait(jobs, j["id"])
    assert j["state"] == "FINISHED" and len(calls) == 2 and calls[0][0].endswith("/intraday")
    assert calls[0][1]["toDate"] == "2026-08-30" and calls[1][1]["fromDate"] == "2026-08-30"
    f = tmp_path / "csv" / "history" / "NIFTY_IDX_I_1min_2026-06-01_to_2026-09-30.csv"
    rows = list(csv.DictReader(open(f)))
    assert len(rows) == 4 and rows[0]["time_ist"] == "2026-06-01 09:15:00"
    try:
        jobs.start_candles([{"name": "x", "segment": "BAD", "instrument": "INDEX", "security_id": "1"}], "1", "2026-06-01", "2026-06-02")
        raise AssertionError("bad segment accepted")
    except ValueError:
        pass


def test_fetch_needs_token_and_stops_on_401(tmp_path):
    jobs = hist.HistoryJobs(tmp_path / ".env", tmp_path, post=lambda *a: (401, b"{}"), sleep=lambda s: None)
    try:
        jobs.start_candles([{"name": "N", "segment": "IDX_I", "instrument": "INDEX", "security_id": "13"}], "D", "2026-06-01", "2026-06-02")
        raise AssertionError("no token accepted")
    except ValueError as e:
        assert "DhanHQ" in str(e)
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    j = jobs.start_candles([{"name": "N", "segment": "IDX_I", "instrument": "INDEX", "security_id": "13"},
                            {"name": "B", "segment": "IDX_I", "instrument": "INDEX", "security_id": "25"}], "D", "2026-06-01", "2026-06-02")
    j = _wait(jobs, j["id"])
    assert j["state"] == "FAILED" and "token" in j["error"] and j["done"] == 1


def test_expired_options_fetch(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    seen = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        seen.append((b["fromDate"], b["strike"], b["drvOptionType"]))
        d = date.fromisoformat(b["fromDate"])
        t10 = int(datetime(d.year, d.month, d.day, 10, 0, tzinfo=IST).timestamp())
        # one bar in session, one after the close (15:35) and one on the next day (toDate is inclusive at DhanHQ)
        ts = [t10, t10 + 335 * 60, t10 + 86400]
        side = {"timestamp": ts, "open": [100] * 3, "high": [101] * 3, "low": [99] * 3, "close": [100.5] * 3, "volume": [5] * 3,
                "oi": [7] * 3, "iv": [12.5] * 3, "spot": [26000] * 3, "strike": [26000] * 3}
        return 200, json.dumps({"data": {"ce": side if b["drvOptionType"] == "CALL" else None,
                                         "pe": side if b["drvOptionType"] == "PUT" else None}}).encode()

    jobs = hist.HistoryJobs(tmp_path / ".env", tmp_path, post=post, sleep=lambda s: None)
    # Fri 27 Nov to Mon 30 Nov 2026: two trading days
    j = jobs.start_options("NIFTY", "13", "OPTIDX", "MONTH", 1, 1, ["CALL", "PUT"], "1", "2026-11-27", "2026-11-30")
    j = _wait(jobs, j["id"])
    assert j["state"] == "FINISHED" and len(seen) == 2 * 3 * 2 and j["rows"] == 12
    assert sum(j["notes"].values()) == 24                 # the after-close and next-day bars were dropped
    assert {s[0] for s in seen} == {"2026-11-27", "2026-11-30"} and {s[1] for s in seen} == {"ATM", "ATM+1", "ATM-1"}
    f = tmp_path / "csv" / "options_history" / "NIFTY_expired_options_MONTH1_1min_2026-11-27_to_2026-11-30.csv"
    assert list(csv.DictReader(open(f)))[0]["iv"] == "12.5"


def test_search_master():
    text = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,SEM_EXPIRY_DATE,SEM_SERIES,UNDERLYING_SYMBOL\n"
            "NSE,I,13,INDEX,NIFTY,,,\nNSE,E,1333,EQUITY,HDFCBANK,,EQ,\nNSE,D,5001,FUTIDX,NIFTY-Dec2026-FUT,2026-12-29 14:30:00,,NIFTY\n"
            "NSE,D,5000,FUTIDX,NIFTY-Nov2026-FUT,2026-11-24 14:30:00,,NIFTY\n")
    r = hist.search_master(text, "nifty", date(2026, 12, 4))
    assert [(x["name"], x["segment"]) for x in r] == [("NIFTY", "IDX_I"), ("NIFTY-Dec2026-FUT", "NSE_FNO")]
    assert hist.search_master(text, "HDFC", date(2026, 12, 4))[0]["security_id"] == "1333"


def test_datalib_api_and_last_available_start(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from qe.api import main as M
    _session(tmp_path, "2026-12-02_091500", simulated=False)
    _session(tmp_path, "2026-12-03_091500", simulated=True)
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    monkeypatch.setattr(M, "csv_exporter", cx.Exporter(tmp_path))
    monkeypatch.setenv("QE_AUTOMATION", "0")
    monkeypatch.setenv("QE_CONTEXT_FEEDS", "0")
    assert M._last_real_session() == "2026-12-02_091500"          # simulated days are never "last available data"
    with TestClient(M.app) as c:
        assert c.get("/api/market_status").json()["state"] in ("OPEN", "PRE-OPEN", "CLOSED")
        for _ in range(100):
            if M.runner.info.get("state") != "RUNNING":
                break
            time.sleep(0.05)
        assert M.runner.info["mode"] == "replay" and M.runner.info.get("last_available")
        for _ in range(100):
            if (tmp_path / "csv" / "sessions" / "2026-12-02_091500" / "export.json").exists():
                break
            time.sleep(0.05)
        d = c.get("/api/datalib").json()
        assert [s["name"] for s in d["sessions"]] == ["2026-12-03_091500", "2026-12-02_091500"]
        p = "sessions/2026-12-02_091500/2026-12-02_NIFTY_1min.csv".replace("2026-12-02_NIFTY", "2026-12-03_NIFTY")
        r = c.get("/api/datalib/file", params={"path": p}, headers={"host": "localhost"})
        assert r.status_code == 200 and r.text.startswith("minute_ist")
        assert c.get("/api/datalib/file", params={"path": "../../etc/passwd"}, headers={"host": "localhost"}).status_code == 404
        assert c.get("/api/datalib/file", params={"path": p}).status_code == 403
