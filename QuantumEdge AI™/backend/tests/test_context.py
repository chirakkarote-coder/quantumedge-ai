"""Context sources (Yahoo, FRED, RSS, calendar) and the extra DhanHQ indices.
All offline: network calls are replaced by canned responses."""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from qe.api import dhan_credentials as dc
from qe.context import fetch as F
from qe.context.service import ContextService

APP = Path(__file__).resolve().parents[2]

YAHOO = json.dumps({"chart": {"result": [{"meta": {"regularMarketPrice": 6000.5, "chartPreviousClose": 5950.0,
                                                   "regularMarketTime": 1_796_000_000, "currency": "USD",
                                                   "fullExchangeName": "SNP", "exchangeTimezoneName": "America/New_York"},
                                          "indicators": {"quote": [{"close": [5990.0, None, 6000.5]}]}}],
                             "error": None}}).encode()
FRED = json.dumps({"observations": [{"date": "2026-12-02", "value": "."}, {"date": "2026-12-01", "value": "4.25"},
                                    {"date": "2026-11-30", "value": "4.20"}]}).encode()
RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Sensex rises 300 points - Economic Times</title><link>https://example.com/a</link>
<pubDate>Thu, 03 Dec 2026 10:00:00 GMT</pubDate><description>full text must be ignored</description></item>
<item><title>Sensex rises 300 points</title><link>https://example.com/b</link><pubDate>Thu, 03 Dec 2026 09:00:00 GMT</pubDate></item>
<item><title>Bad link</title><link>javascript:alert(1)</link></item>
</channel></rss>"""


def test_parsers():
    y = F.parse_yahoo_chart(YAHOO)
    assert y["value"] == 6000.5 and y["change_pct"] == 0.85 and y["source_ms"] == 1_796_000_000_000
    assert y["spark"] == [5990.0, 6000.5]
    with pytest.raises(F.FetchError):
        F.parse_yahoo_chart(json.dumps({"chart": {"result": None, "error": {"description": "No data found"}}}).encode())
    f = F.parse_fred(FRED)
    assert f["value"] == 4.25 and f["date"] == "2026-12-01" and f["change_bp"] == 5.0
    items = F.parse_rss(RSS, "gn_market", "Google News", "Indian market")
    assert [i["link"] for i in items] == ["https://example.com/a", "https://example.com/b"]
    assert items[0]["title"] == "Sensex rises 300 points" and items[0]["publisher"] == "Economic Times"
    assert "description" not in items[0]
    assert len(F.dedupe_headlines(items)) == 1


def test_service_marks_context_only_and_reports_failures(tmp_path):
    def get(url, timeout=10.0, accept="*/*"):
        if "finance.yahoo.com" in url:
            if "%5EGSPC" in url:
                return YAHOO
            raise F.FetchError("HTTP 429")
        if "stlouisfed" in url:
            assert "api_key=abcdef0123456789abcdef0123456789" in url
            return FRED
        return RSS

    env = {"FRED_API_KEY": "abcdef0123456789abcdef0123456789"}
    svc = ContextService(env.get, get=get, pause=lambda s: None)
    svc.poll_yahoo(); svc.poll_fred(); svc.poll_rss()
    m = svc.markets_view()
    spx = next(r for r in m["markets"] if r["symbol"] == "^GSPC")
    assert spx["value"] == 6000.5 and spx["decision_use"] is False and spx["licence_status"] == "RESTRICTED"
    dax = next(r for r in m["markets"] if r["symbol"] == "^GDAXI")
    assert dax["freshness_status"] == "UNAVAILABLE" and "429" in dax["reason"] and "value" not in dax
    assert m["yields"][0]["value"] == 4.25
    assert "abcdef0123456789" not in json.dumps(svc.sources_view())
    n = svc.news_view()
    assert n["items"] and all(f["ok"] for f in n["feeds"])

    svc2 = ContextService({}.get, get=get)
    svc2.poll_fred()
    assert svc2.markets_view()["yields"][0]["freshness_status"] == "UNAVAILABLE"


def test_calendar_is_sourced_and_has_no_consensus():
    svc = ContextService({}.get)
    c = svc.calendar_view(today=date(2026, 12, 4))
    assert c["events"], c
    for e in c["events"]:
        assert e["source_url"].startswith("https://") and e["checked"]
        assert e["expected"] is None and e["consensus_status"] == "CONSENSUS UNAVAILABLE"
    rbi = next(e for e in c["events"] if e["event"].startswith("RBI"))
    assert rbi["status"] == "TODAY" and rbi["source_type"] == "SECONDARY"


def test_fred_key_saved_locally_and_validated(tmp_path):
    env = tmp_path / ".env"
    env.write_text("QE_AUTOSTART=1\n")
    with pytest.raises(dc.CredentialError):
        dc.save_fred_key(env, "not-a-key")
    dc.save_fred_key(env, "abcdef0123456789abcdef0123456789")
    assert "FRED_API_KEY=abcdef0123456789abcdef0123456789" in env.read_text() and "QE_AUTOSTART=1" in env.read_text()


def test_extra_indices_found_by_name_in_master():
    sys.path.insert(0, str(APP / "tools"))
    import extra_indices as X
    csv = ("SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL\n"
           "NSE,I,21,INDEX,INDIA VIX\nNSE,I,27,INDEX,FINNIFTY\nBSE,I,51,INDEX,SENSEX\n"
           "NSE,I,29,INDEX,NIFTY IT\nNSE,D,999,OPTIDX,FINNIFTY-Dec2026-20000-CE\nBSE,I,88,INDEX,FINNIFTY\n")
    found, missing = X.find_extra_indices(csv)
    assert found["INDIAVIX"] == ("NSE", "21") and found["FINNIFTY"] == ("NSE", "27")
    assert found["SENSEX"] == ("BSE", "51") and found["NIFTYIT"] == ("NSE", "29")
    assert "MIDCPNIFTY" in missing


def test_extended_recorder_skips_recentre_for_extra_indices():
    pytest.importorskip("qe_recorder")
    sys.path.insert(0, str(APP / "tools"))
    import extra_indices as X
    from qe_recorder import recorder as R
    orig = R.Recorder
    try:
        X.install()
        cls = R.Recorder
        calls = []
        orig_m = orig._maybe_recentre
        orig._maybe_recentre = lambda self, und: calls.append(und)
        obj = cls.__new__(cls)
        cls._maybe_recentre(obj, "INDIAVIX")
        cls._maybe_recentre(obj, "NIFTY")
        assert calls == ["NIFTY"]
    finally:
        orig._maybe_recentre = orig_m
        R.Recorder = orig
