"""DhanHQ REST quote snapshot: credentials stay local, master lookup, honest statuses."""
import json
from datetime import datetime

from qe.context import dhan_quotes as Q


def test_not_configured_without_token(tmp_path):
    q = Q.DhanQuotes(tmp_path / ".env", tmp_path, tmp_path, post=lambda *a: (_ for _ in ()).throw(AssertionError("no call")))
    assert q.snapshot()["status"] == "NOT CONFIGURED"


def test_snapshot_parses_and_never_returns_the_token(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1100000001\nDHAN_ACCESS_TOKEN=secret-token-value\n")
    seen = {}

    def post(url, body, headers, timeout):
        seen.update(url=url, body=json.loads(body), headers=headers)
        return 200, json.dumps({"status": "success", "data": {"IDX_I": {
            "13": {"last_price": 26100.0, "ohlc": {"open": 26000, "high": 26150, "low": 25950, "close": 26000.0}}}}}).encode()

    q = Q.DhanQuotes(tmp_path / ".env", tmp_path, tmp_path, post=post)
    s = q.snapshot()
    assert seen["url"].endswith("/v2/marketfeed/ohlc") and seen["body"] == {"IDX_I": [13, 25]}
    assert s["status"] == "OK" and s["rows"]["NIFTY"]["change_pct"] == 0.38 and "BANKNIFTY" not in s["rows"]
    assert "secret-token-value" not in json.dumps(s) and s["decision_use"] is False
    assert q.snapshot() is s                      # cached for a minute


def test_rejected_and_market_hours(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=t\n")
    q = Q.DhanQuotes(tmp_path / ".env", tmp_path, tmp_path, post=lambda *a: (401, b"{}"))
    assert q.snapshot()["status"] == "REJECTED"
    assert Q.market_open(datetime(2026, 12, 3, 10, 0, tzinfo=Q.IST)) and not Q.market_open(datetime(2026, 12, 3, 2, 32, tzinfo=Q.IST))
    assert not Q.market_open(datetime(2026, 12, 5, 10, 0, tzinfo=Q.IST))   # Saturday
