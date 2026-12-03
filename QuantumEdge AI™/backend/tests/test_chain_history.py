"""Intraday chain history: baseline kept, build-up labels, unusual volume, PCR and IV."""
from qe.analytics.chain_history import ChainHistory, buildup
from qe.common.models import ChainRow, ChainSnapshot


def snap(t, ce_oi, pe_oi, ce_ltp, vol, iv=15.0, spot=26000.0):
    rows = []
    for k in (25900.0, 26000.0, 26100.0):
        rows.append(ChainRow(k, "CE", ce_ltp, None, None, None, None, ce_oi, vol if k == 26000 else 100, iv))
        rows.append(ChainRow(k, "PE", 50.0, None, None, None, None, pe_oi, 100, iv + 1))
    return ChainSnapshot(snapshot_id=str(t), underlying="NIFTY", expiry="2026-12-08", captured_ms=t, spot=spot, rows=rows)


def test_buildup_labels():
    assert buildup(5, 100) == "LONG BUILD-UP" and buildup(-5, 100) == "SHORT BUILD-UP"
    assert buildup(5, -100) == "SHORT COVERING" and buildup(-5, -100) == "LONG UNWINDING" and buildup(1, 0) is None


def test_history_views():
    h = ChainHistory()
    vol = 0
    for i in range(12):
        vol += 5000 if i == 11 else 100            # a burst in the last minute at 26000 CE
        h.add(snap(i * 60_000, 1000 + 100 * i, 2000 + 50 * i, 100.0 + i, vol, iv=14 + i * 0.1))
    v = h.view("NIFTY")
    assert v["available"] and v["samples"] == 12 and v["decision_use"] is False
    atm = next(r for r in v["oi_change"] if r["atm"])
    assert atm["ce_oi_chg"] == 1100 and atm["ce_buildup"] == "LONG BUILD-UP" and atm["pe_oi_chg"] == 550
    uv = v["unusual_volume"]
    assert uv["status"] == "OK" and uv["flags"][0]["strike"] == 26000 and uv["flags"][0]["kind"] == "CE"
    assert v["pcr"]["points"][0]["pcr_oi"] == 2.0 and v["pcr"]["trend_30m"] == "FALLING"
    assert v["iv"]["session_percentile"] == 100.0 and v["iv"]["rank_252d"]["status"] == "INSUFFICIENT HISTORY"
    assert h.view("BANKNIFTY")["available"] is False


def test_unusual_volume_needs_history():
    h = ChainHistory()
    for i in range(3):
        h.add(snap(i * 60_000, 1000, 2000, 100.0, 100 * i))
    assert h.view("NIFTY")["unusual_volume"]["status"] == "INSUFFICIENT HISTORY"


def test_sampling_keeps_one_point_a_minute():
    h = ChainHistory()
    for t in (0, 70_000, 100_000, 130_000, 140_000):
        h.add(snap(t, 1000, 2000, 100.0, 100))
    assert [x["t"] for x in h.data[("NIFTY", "2026-12-08")]] == [0, 70_000, 130_000, 140_000]   # kept points a minute apart, plus the newest
