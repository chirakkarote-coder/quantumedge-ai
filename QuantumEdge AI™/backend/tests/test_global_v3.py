"""Round 3 global context: east-to-west sources, correlation, event radar, currency futures."""
import json
import math
import sys
from datetime import date
from pathlib import Path

from qe.context import correlation as C
from qe.context.service import ContextService, event_start_ms, us_eastern_offset_h

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / "tools"))
import extra_segments as X  # noqa: E402


def _daily(closes, start=1_760_000_000, off=19800):
    return json.dumps({"chart": {"result": [{"meta": {"gmtoffset": off}, "timestamp": [start + i * 86400 for i in range(len(closes))],
                                             "indicators": {"quote": [{"close": closes}]}}]}}).encode()


def test_correlation_same_day_and_lead():
    base = [100 * math.exp(0.01 * math.sin(i)) for i in range(70)]
    same = C.returns(C.parse_daily(_daily(base)))
    r = C.pair(same, same, 60, lead=False)
    assert r["r"] == 1.0 and r["bucket"] == "Strong positive" and r["pairs"] == 60
    inv = C.returns(C.parse_daily(_daily([1 / x for x in base])))
    assert C.pair(same, inv, 60, lead=False)["bucket"] == "Strong negative"
    assert C.pair(same, same, 60, lead=True)["pairs"] == 60          # previous day of the other market
    short = C.returns(C.parse_daily(_daily(base[:10])))
    assert C.pair(short, short, 60, lead=False)["bucket"] == "NOT COMPUTED"


def test_poll_corr_uses_yahoo_daily():
    def get(url, accept=None):
        assert "interval=1d" in url
        return _daily([100 + (i % 7) for i in range(80)])
    s = ContextService({}.get, get=get, pause=lambda s: None)
    s.poll_corr()
    v = s.corr_view()
    assert v["rows"] and all(r["status"] == "DERIVED" for r in v["rows"]) and v["decision_use"] is False


def test_us_eastern_dst_and_radar(tmp_path):
    assert us_eastern_offset_h(date(2026, 12, 10)) == -5 and us_eastern_offset_h(date(2027, 7, 1)) == -4
    ms, note = event_start_ms("2026-12-10", "08:30", "US")
    assert "19:00 IST" in note                                      # 08:30 EST = 19:00 IST
    cal = tmp_path / "cal.yaml"
    cal.write_text("sources: {}\nevents:\n  - {date: 2026-12-10, time: '08:30', country: US, event: CPI, category: Inflation}\n"
                   "  - {date: 2026-12-12, country: IN, event: India CPI, category: Inflation}\n"
                   "  - {date: 2026-11-01, country: IN, event: Old, category: Growth}\n")
    s = ContextService({}.get, calendar_file=cal)
    v = s.radar_view({"NIFTY": "2026-12-29"}, today=date(2026, 12, 5))
    titles = [i["title"] for i in v["items"]]
    assert titles == ["CPI", "India CPI", "NIFTY option expiry"]
    assert "not published" in v["items"][1]["time_note"]


def test_currency_futures_nearest_contract():
    hdr = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,"
           "SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_EXPIRY_FLAG,SEM_SERIES,UNDERLYING_SYMBOL\n")
    rows = ["NSE,C,1101,FUTCUR,USDINR-Jan2027-FUT,1000,2027-01-27 12:00:00,,XX,M,NA,USDINR",
            "NSE,C,1100,FUTCUR,USDINR-Dec2026-FUT,1000,2026-12-29 12:00:00,,XX,M,NA,USDINR"]
    cat = X.scan_master(hdr + "\n".join(rows) + "\n", date(2026, 12, 5))
    c = cat.mcx["USDINR"]
    assert c["sid"] == "1100" and c["seg"] == "NSE_CURRENCY" and c["group"] == "CURRENCY"
    assert "EURINR" in cat.missing["Currency futures"]


def test_intel_says_why_and_warm_starts(tmp_path):
    from qe.p05_regime.intelligence import RegimeIntelligence
    ri = RegimeIntelligence(tmp_path)
    out = None
    for i in range(30):   # index candles only: no futures, no chain
        out = ri.update("NIFTY", 1_000_000 + i * 300_000, {"close": 100 + i, "atr": 5.0, "vwap": None}, real=True, session="d1")
    assert out["evidence_coverage"] == 0 and "no futures" in out["commentary"]
    assert out["component_status"]["pcr_velocity"].startswith("NO INPUT")
    for i in range(30):   # a real session with futures basis builds history and is saved
        ri.update("NIFTY", 20_000_000 + i * 300_000, {"close": 100 + i, "atr": 5.0, "vwap": 99.0, "fut_close": 101 + i * 1.1},
                  real=True, session="d2")
    ri2 = RegimeIntelligence(tmp_path)
    assert ri2.seeded["NIFTY"]["readings"]["basis_chg"] >= 20
    o = ri2.update("NIFTY", 40_000_000, {"close": 100, "atr": 5.0, "vwap": 99.0, "fut_close": 101}, session="d3")
    o = ri2.update("NIFTY", 40_300_000, {"close": 101, "atr": 5.0, "vwap": 99.0, "fut_close": 102.5}, session="d3")
    assert o["components"]["futures_structure"] is not None and o["warm_start"]
