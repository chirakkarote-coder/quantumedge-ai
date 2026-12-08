"""Last available option chain: real chains only, stamped with time and source, DhanHQ fetch when due."""
import json

from qe.api import views
from qe.common.enums import Provenance
from qe.common.models import ChainRow, ChainSnapshot
from qe.datalib.last_chain import LastChains


def _snap(u="NIFTY", ts=1_765_000_000_000, prov=Provenance.REAL):
    rows = []
    for k in (25900.0, 26000.0, 26100.0):
        rows.append(ChainRow(k, "CE", 100.0, 99.0, 101.0, 75, 75, 1000, 50, 12.0, 0.5, 0.001, -10.0, 8.0))
        rows.append(ChainRow(k, "PE", 90.0, 89.0, 91.0, 75, 75, 1500, 40, 13.0, -0.5, 0.001, -9.0, 8.0))
    return ChainSnapshot(f"{u}_x_{ts}", u, "2026-12-30", ts, 26010.0, rows, prov)


def _lc(tmp_path, **kw):
    return LastChains(tmp_path, tmp_path / ".env", views.options_analytics, clock=lambda: 1_765_000_100.0, **kw)


def test_real_chain_is_saved_and_returned_with_stamp(tmp_path):
    lc = _lc(tmp_path)
    lc.remember(_snap())
    v = _lc(tmp_path).get("NIFTY")                       # a fresh instance reads it back from disk
    assert v["last_available"] is True and v["as_of_ms"] == 1_765_000_000_000
    assert "IST" in v["as_of"] and "DhanHQ" in v["source"]
    assert v["pcr_oi"] == 1.5 and v["max_pain"] is not None
    ex = v["exposures"]
    assert ex["gex"]["gross"] > 0 and ex["gex"]["net"] > 0 and "ESTIMATED" in ex["note"]  # dealers long the larger put OI
    assert ex["vex"]["gross"] > 0 and "formula" in ex["vex"] and "not dealer positioning" in ex["assumption"]
    from qe.datalib.iv_history import IvHistory
    assert IvHistory(tmp_path).rank("NIFTY", 12.5)["status"] == "NOT COMPUTED"     # 1 day stored, needs 20


def test_synthetic_chain_is_never_saved(tmp_path):
    lc = _lc(tmp_path)
    lc.remember(_snap(prov=Provenance.SYNTHETIC))
    assert lc.get("NIFTY") is None


def test_falls_back_to_last_recorded_session(tmp_path):
    sdir = tmp_path / "sessions" / "2026-12-04_0910"
    sdir.mkdir(parents=True)
    (sdir / "manifest.json").write_text("{}")
    oc = {"26000": {"ce": {"last_price": 100, "oi": 10, "implied_volatility": 12, "greeks": {"delta": 0.5}},
                    "pe": {"last_price": 90, "oi": 20, "implied_volatility": 13, "greeks": {"delta": -0.5}}}}
    rec = {"snapshot_id": "a", "underlying": "BANKNIFTY", "expiry": "2026-12-30", "captured_ms": 1_764_900_000_000,
           "response": {"data": {"last_price": 59000, "oc": oc}}}
    (sdir / "chain_snapshots.jsonl").write_text(json.dumps(rec) + "\n")
    v = _lc(tmp_path).get("BANKNIFTY")
    assert v and v["pcr_oi"] == 2.0 and "2026-12-04_0910" in v["source"]


def test_fetches_from_dhan_when_token_present(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=t\n")
    calls = []

    def post(url, body, headers, timeout):
        calls.append(url)
        if url.endswith("expirylist"):
            return 200, json.dumps({"data": ["2026-12-30", "2027-01-27"]}).encode()
        oc = {"26000": {"ce": {"last_price": 100, "oi": 10}, "pe": {"last_price": 90, "oi": 30}}}
        return 200, json.dumps({"data": {"last_price": 26010, "oc": oc}}).encode()
    lc = _lc(tmp_path, post=post, sleep=lambda s: None, background=False)
    v = lc.get("NIFTY")
    assert len(calls) == 2 and v and v["pcr_oi"] == 3.0 and "API" in v["source"]
    assert list((tmp_path / "csv" / "option_chain").glob("*_NIFTY_option_chain.csv"))
    lc.get("NIFTY")
    assert len(calls) == 2                                # not again within the refresh gap


def test_dhan_error_is_reported_not_hidden(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=t\n")
    lc = _lc(tmp_path, post=lambda *a: (401, b"{}"), sleep=lambda s: None, background=False)
    assert lc.get("NIFTY") is None
    assert "401" in lc.status("NIFTY")["error"]
