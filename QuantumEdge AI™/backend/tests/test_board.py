"""Extra DhanHQ segments: master lookup, recorder isolation, and the display-only board."""
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from qe.board import board as B

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / "tools"))
import extra_segments as X  # noqa: E402

HDR = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,"
       "SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_EXPIRY_FLAG,SEM_SERIES,UNDERLYING_SYMBOL\n")
ROWS = [
    "NSE,E,1333,EQUITY,HDFCBANK,1,,,,,EQ,",
    "NSE,E,2885,EQUITY,RELIANCE,1,,,,,EQ,",
    "NSE,E,10576,EQUITY,NIFTYBEES,1,,,,,EQ,",
    "NSE,E,99999,EQUITY,KAYNES,1,,,,,EQ,",
    "MCX,M,500,FUTCOM,GOLD-Feb2027-FUT,1,2027-02-05 23:30:00,,XX,M,NA,GOLD",
    "MCX,M,501,FUTCOM,GOLD-Dec2026-FUT,1,2026-12-04 23:30:00,,XX,M,NA,GOLD",
    "MCX,M,502,FUTCOM,GOLD-Nov2026-FUT,1,2026-11-05 23:30:00,,XX,M,NA,GOLD",
    # NIFTY: a weekly in December and the monthly (flag M) on 29 Dec
    "NSE,D,7001,OPTIDX,NIFTY-Dec2026-26000-CE,75,2026-12-08 14:30:00,26000,CE,W,NA,NIFTY",
    "NSE,D,7002,OPTIDX,NIFTY-Dec2026-26000-CE,75,2026-12-29 14:30:00,26000,CE,M,NA,NIFTY",
    "NSE,D,7003,OPTIDX,NIFTY-Dec2026-26000-PE,75,2026-12-29 14:30:00,26000,PE,M,NA,NIFTY",
    "NSE,D,7004,OPTIDX,NIFTY-Dec2026-26050-CE,75,2026-12-29 14:30:00,26050,CE,M,NA,NIFTY",
    "NSE,D,7005,OPTIDX,NIFTY-Jan2027-26000-CE,75,2027-01-26 14:30:00,26000,CE,M,NA,NIFTY",
    "BSE,D,8001,OPTIDX,SENSEX-Dec2026-85000-CE,20,2026-12-24 14:30:00,85000,CE,M,NA,SENSEX",
    "NSE,D,8002,OPTIDX,SENSEX-Dec2026-85000-CE,20,2026-12-24 14:30:00,85000,CE,M,NA,SENSEX",
    "NSE,D,9001,OPTSTK,HDFCBANK-Dec2026-1000-CE,550,2026-12-29 14:30:00,1000,CE,M,NA,HDFCBANK",
    "NSE,D,9002,OPTSTK,HDFCBANK-Dec2026-1000-PE,550,2026-12-29 14:30:00,1000,PE,M,NA,HDFCBANK",
    "NSE,D,9003,OPTSTK,KAYNES-Dec2026-5000-CE,100,2026-12-29 14:30:00,5000,CE,M,NA,KAYNES",
]
TODAY = date(2026, 12, 3)


def test_monthly_expiry_prefers_flag_then_last_of_month():
    assert X.monthly_expiry({"2026-12-08": "W", "2026-12-29": "M", "2027-01-26": "M"}, TODAY) == "2026-12-29"
    assert X.monthly_expiry({"2026-12-08": "", "2026-12-15": "", "2026-12-29": ""}, TODAY) == "2026-12-29"
    # after the December monthly has gone, roll to January
    assert X.monthly_expiry({"2026-12-29": "M", "2027-01-26": "M"}, date(2026, 12, 30)) == "2027-01-26"


def test_scan_master_finds_each_segment():
    cat = X.scan_master(HDR + "\n".join(ROWS) + "\n", TODAY)
    assert cat.eq["HDFCBANK"]["seg"] == "NSE_EQ" and cat.eq["NIFTYBEES"]["group"] == "ETF"
    assert cat.eq["KAYNES"]["group"] == "OPTION_UNDERLYING"          # not NIFTY 50: spot for its options only
    assert cat.mcx["GOLD"]["sid"] == "501"                           # nearest live contract, not the expired one
    assert cat.expiry["NIFTY"] == "2026-12-29"
    assert {c["sid"] for c in cat.options["NIFTY"]} == {"7002", "7003", "7004"}
    assert [c["seg"] for c in cat.options["SENSEX"]] == ["BSE_FNO"]   # BSE options only, not an NSE row
    assert cat.options["HDFCBANK"][0]["group"] == "STOCK_OPTION"
    assert "BANKNIFTY" in cat.missing["Index options"] and "RELIANCE" not in cat.missing["NIFTY 50 stocks"]


def test_window_and_stock_list(tmp_path):
    cs = [{"strike": float(s)} for s in range(25000, 27001, 50)]
    w, atm, step = X.window(cs, 26012, 5)
    assert (atm, step, len(w)) == (26000, 50, 11)
    assert X.read_option_stocks(tmp_path) == X.DEFAULT_OPTION_STOCKS
    B.save_option_stocks(tmp_path, ["sbin", " BEL", "SBIN", "M&M"])
    assert X.read_option_stocks(tmp_path) == ["SBIN", "BEL", "M&M"]
    with pytest.raises(ValueError):
        B.save_option_stocks(tmp_path, ["DROP TABLE"])
    with pytest.raises(ValueError):
        B.save_option_stocks(tmp_path, [f"S{i}" for i in range(B.MAX_OPTION_STOCKS + 1)])


def test_recorder_keeps_segment_records_out_of_the_pipeline():
    """Segment contracts are never added to the universe; a contract the base recorder
    unsubscribes but the board still needs is detached (its records lose the base id)."""
    pytest.importorskip("qe_recorder")
    from qe_recorder import recorder as R
    orig = R.Recorder
    try:
        X.install()
        cls = R.Recorder
        obj = cls.__new__(cls)
        obj._x_init()
        written, unsubbed, subbed = [], [], []

        class Store:
            dir = Path(".")
            observation = staticmethod(written.append)

        class Feed:
            async def unsubscribe(self, keys):
                unsubbed.extend(keys)

            async def subscribe(self, items):
                subbed.extend(items)

        obj.store, obj.feed = Store(), Feed()
        obj._x_hook()
        obj._x_write = lambda: None
        c = {"seg": "NSE_FNO", "sid": "7002", "group": "INDEX_OPTION", "underlying": "NIFTY", "kind": "CE",
             "expiry": "2026-12-29", "strike": 26000.0}
        asyncio.run(obj._x_subscribe([c], 21))
        assert subbed == [("NSE_FNO", "7002", 21)] and not hasattr(obj, "ever")
        asyncio.run(obj.feed.unsubscribe([("NSE_FNO", "7002"), ("NSE_FNO", "1")]))
        assert unsubbed == [("NSE_FNO", "1")]                          # still needed by the board
        obj.store.observation({"segment": "NSE_FNO", "security_id": "7002", "instrument_id": "NSE_OPT_X", "ltp": 5})
        obj.store.observation({"segment": "NSE_FNO", "security_id": "1", "instrument_id": "NSE_OPT_Y", "ltp": 5})
        assert written[0]["instrument_id"] is None and written[1]["instrument_id"] == "NSE_OPT_Y"
    finally:
        R.Recorder = orig


def _session(tmp_path: Path) -> Path:
    d = tmp_path / "s"
    d.mkdir()
    contracts = {}
    for k, kind in ((26000, "CE"), (26000, "PE"), (26050, "CE"), (27000, "CE")):
        sid = f"{k}{kind}"
        contracts[f"NSE_FNO:{sid}"] = {"seg": "NSE_FNO", "sid": sid, "group": "INDEX_OPTION", "underlying": "NIFTY",
                                       "kind": kind, "expiry": "2026-12-29", "strike": float(k), "lot": 75}
    for sym, chg in (("HDFCBANK", 10), ("RELIANCE", -5), ("TCS", 0)):
        contracts[f"NSE_EQ:{sym}"] = {"seg": "NSE_EQ", "sid": sym, "group": "STOCK", "underlying": sym, "kind": "EQ"}
    (d / "extra_segments.json").write_text(json.dumps({"contracts": contracts, "strikes_shown": 5,
                                                         "option_expiry": {"NIFTY": "2026-12-29"}}))
    (d / "universe.json").write_text(json.dumps([{"instrument_id": "NSE_IDX_NIFTY", "security_id": "13",
                                                  "segment": "IDX_I", "underlying": "NIFTY", "kind": "IDX"}]))
    recs = [
        {"segment": "IDX_I", "security_id": "13", "ltp": 26010.0, "receive_ms": 1000},
        {"segment": "NSE_FNO", "security_id": "26000CE", "prev_close": 200.0, "prev_oi": 1000, "receive_ms": 1000},
        {"segment": "NSE_FNO", "security_id": "26000CE", "ltp": 220.0, "oi": 1500, "volume": 75000, "receive_ms": 2000},
        {"segment": "NSE_EQ", "security_id": "HDFCBANK", "ltp": 1010.0, "prev_close": 1000.0, "receive_ms": 2000},
        {"segment": "NSE_EQ", "security_id": "RELIANCE", "ltp": 1495.0, "prev_close": 1500.0, "receive_ms": 2000},
        {"segment": "NSE_EQ", "security_id": "TCS", "ltp": 3000.0, "prev_close": 3000.0, "receive_ms": 2000},
        {"segment": "NSE_FNO", "security_id": "26000CE", "ltp": 250.0, "receive_ms": 9000},
    ]
    body = "".join(json.dumps(r) + "\n" for r in recs)
    (d / "observations.jsonl").write_text(body + '{"segment": "NSE_FNO", "secur')    # a half-written last line
    return d


def test_board_option_rows_have_the_requested_columns(tmp_path):
    b = B.Board(_session(tmp_path))
    b.advance(now_ms=5000)                    # replay clock: the 9000 ms record is not known yet
    v = B.options_view(b, "index")
    blk = v["blocks"][0]
    assert blk["underlying"] == "NIFTY" and blk["atm"] == 26000 and v["decision_use"] is False
    row = next(r for r in blk["rows"] if r["kind"] == "CE" and r["strike"] == 26000)
    assert row["name"] == "NIFTY 29 DEC 26000 CALL" and row["spot"] == 26010.0 and row["atm"]
    assert (row["ltp"], row["change"], row["change_pct"]) == (220.0, 20.0, 10.0)
    assert (row["oi"], row["oi_change"], row["oi_change_pct"], row["volume"]) == (1500, 500, 50.0, 75000)
    assert all(r["strike"] != 27000 for r in blk["rows"])             # outside ATM +/- 5
    assert next(r for r in blk["rows"] if r["kind"] == "PE")["name"] == "NIFTY 29 DEC 26000 PUT"
    b.advance(now_ms=None)
    assert B.options_view(b, "index")["blocks"][0]["rows"][0]["ltp"] == 250.0


def test_board_breadth_and_markets(tmp_path):
    b = B.Board(_session(tmp_path))
    b.advance()
    m = B.markets_view(b)
    br = m["breadth"]
    assert (br["advances"], br["declines"], br["unchanged"], br["ad_ratio"]) == (1, 1, 1, 1.0)
    assert br["high_low_52w"]["status"] == "INSUFFICIENT HISTORY" and m["bonds"]["status"] == "NO PERMITTED SOURCE"
    assert next(r for r in m["stocks"] if r["symbol"] == "HDFCBANK")["change_pct"] == 1.0


def test_board_not_imported_by_pipeline():
    root = Path(B.__file__).resolve().parents[1]
    for f in root.rglob("*.py"):
        if "board" in f.parts or f.parent.name == "api":
            continue
        text = f.read_text(encoding="utf-8")
        assert "qe.board" not in text and "..board" not in text and "from .board" not in text, f


def test_board_api_without_recording(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from qe.api import main as M
    from qe.api.main import app, runner
    from qe.board.rest_board import RestBoardService
    monkeypatch.setattr(M, "rest_board", RestBoardService(tmp_path / ".env", tmp_path, APP))
    with TestClient(app) as c:
        runner.board = None
        r = c.get("/api/board/options/index").json()
        assert r["available"] is False and r["decision_use"] is False
        assert c.get("/api/board/markets").json()["breadth"]["advances"] == 0
        assert c.get("/api/board/options/other").status_code == 404

    with TestClient(app) as c:
        runner.board = None
        assert "token" in c.get("/api/board/markets").json()["note"]


def test_rest_board_fills_tables_from_quotes(tmp_path):
    """No live session: one quote request for indices/stocks/ETFs/MCX, one for the option windows."""
    from qe.board.rest_board import RestBoardService
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    (tmp_path / "master").mkdir()
    (tmp_path / "master" / "instruments_2026-12-03.csv").write_text(HDR + "\n".join(ROWS) + "\n")
    calls = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        calls.append(b)
        data = {}
        if "IDX_I" in b:
            data = {"IDX_I": {"13": {"last_price": 26010.0}},
                    "NSE_EQ": {"1333": {"last_price": 1010.0, "net_change": 10.0, "ohlc": {"open": 1000}},
                               "2885": {"last_price": 1490.0, "net_change": -10.0}},
                    "MCX_COMM": {"501": {"last_price": 131000.0, "net_change": 500.0, "oi": 9000}}}
        else:
            data = {"NSE_FNO": {"7002": {"last_price": 220.0, "net_change": 20.0, "oi": 1500, "volume": 900}}}
        return 200, json.dumps({"status": "success", "data": data}).encode()

    # Pinned to 3 Dec 2026 (the master file's date): the GOLD Dec contract expires on 4 Dec.
    svc = RestBoardService(tmp_path / ".env", tmp_path, APP, post=post, sleep=lambda s: None, clock=lambda: 1796272200)
    b, st = svc.get()
    assert st["status"] == "OK" and len(calls) == 2 and set(calls[1]) == {"NSE_FNO"}
    v = B.options_view(b, "index")
    nifty = next(x for x in v["blocks"] if x["underlying"] == "NIFTY")
    row = next(r for r in nifty["rows"] if r["strike"] == 26000 and r["kind"] == "CE")
    assert row["name"] == "NIFTY 29 DEC 26000 CALL" and row["ltp"] == 220.0 and row["change"] == 20.0 and row["oi_change"] is None
    m = B.markets_view(b)
    assert m["breadth"]["advances"] == 1 and m["breadth"]["declines"] == 1
    assert next(r for r in m["mcx"] if r["symbol"] == "GOLD")["prev_close"] == 130500.0
    assert svc.get()[0] is b                      # cached


def test_scan_master_detailed_format_uses_ticker():
    """Detailed master: SYMBOL_NAME is the company name, the ticker is UNDERLYING_SYMBOL (seen on 4 Dec)."""
    hdr = "EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SYMBOL_NAME,SERIES,LOT_SIZE\n"
    rows = ["NSE,E,2885,EQUITY,RELIANCE,RELIANCE INDUSTRIES LTD,EQ,1", "NSE,E,10576,EQUITY,NIFTYBEES,NIPPON INDIA ETF NIFTY BEES,EQ,1"]
    cat = X.scan_master(hdr + "\n".join(rows) + "\n", TODAY)
    assert cat.eq["RELIANCE"]["sid"] == "2885" and cat.eq["NIFTYBEES"]["group"] == "ETF"
    assert "RELIANCE" not in cat.missing.get("NIFTY 50 stocks", [])


def test_tail_start_still_finds_previous_close(tmp_path, monkeypatch):
    import json as _j

    from qe.board import board as bm
    monkeypatch.setattr(bm, "BOARD_TAIL_BYTES", 2000)
    d = tmp_path / "s"
    d.mkdir()
    lines = [{"segment": "NSE_EQ", "security_id": "2885", "packet": "prev_close", "prev_close": 1500.0, "receive_ms": 1}]
    lines += [{"segment": "NSE_EQ", "security_id": "2885", "packet": "ticker", "ltp": 1510.0 + i, "receive_ms": 2 + i} for i in range(200)]
    (d / "observations.jsonl").write_text("".join(_j.dumps(x) + "\n" for x in lines))
    b = bm.Board(d)
    b.advance()
    q = b._quote("NSE_EQ:2885")
    assert q["prev_close"] == 1500.0 and q["ltp"] == 1709.0


def test_board_read_is_time_boxed_and_never_blocks_a_request(tmp_path):
    """7 Dec 2026: a Max-speed replay of a 2.2 GB day made one board read parse millions of lines while other
    requests waited, which filled the browser's connections and left the journal on "Loading"."""
    import gzip
    import time as _t
    d = tmp_path / "big"
    d.mkdir()
    lines = "".join(json.dumps({"segment": "NSE_EQ", "security_id": f"S{i % 50}", "ltp": float(i), "receive_ms": i})
                    + "\n" for i in range(60_000))
    for name, write in (("observations.jsonl", lambda p: p.write_text(lines)),
                        ("observations.jsonl.gz", lambda p: p.write_bytes(gzip.compress(lines.encode())))):
        for f in d.glob("observations*"):
            f.unlink()
        write(d / name)
        b = B.Board(d)
        b.advance(now_ms=10**9, budget_s=0.0)       # reads one batch, then leaves the rest for the next request
        assert 0 < b.offset < len(lines), name
        b._reading.acquire()                         # another request is reading: return at once, no waiting
        t0 = _t.monotonic()
        b.advance(now_ms=10**9)
        assert _t.monotonic() - t0 < 0.05
        b._reading.release()
        b.advance(now_ms=30_000, budget_s=None)      # stops at the replay clock ...
        assert b.latest["NSE_EQ:S0"]["ltp"] == 30_000.0
        assert max(v["t"] for v in b.latest.values()) == 30_000
        b.advance(now_ms=None, budget_s=None)        # ... and reads on from there to the end
        assert max(v["t"] for v in b.latest.values()) == 59_999, name
