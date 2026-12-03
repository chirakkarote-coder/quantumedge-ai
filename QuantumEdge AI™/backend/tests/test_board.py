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


def test_board_api_without_recording():
    from fastapi.testclient import TestClient
    from qe.api.main import app, runner
    with TestClient(app) as c:
        runner.board = None
        r = c.get("/api/board/options/index").json()
        assert r["available"] is False and r["decision_use"] is False
        assert c.get("/api/board/markets").json()["breadth"]["advances"] == 0
        assert c.get("/api/board/options/other").status_code == 404
