"""Read models for the QEA-UI-001 pages: missing data stays None, never zero."""
from types import SimpleNamespace

from qe.api import views
from qe.common.enums import Provenance
from qe.common.models import ChainRow


def _chain(rows, spot=100.0):
    return SimpleNamespace(underlying="NIFTY", expiry="2026-12-09", spot=spot, captured_ms=0,
                           provenance=Provenance.SYNTHETIC, rows=rows)


def _row(k, kind, oi, iv=12.0, vol=None):
    return ChainRow(strike=k, kind=kind, ltp=5.0, bid=4.9, ask=5.1, bid_qty=100, ask_qty=100, oi=oi, volume=vol, iv=iv)


def test_max_pain_pcr_and_missing_volume():
    rows = [_row(90, "CE", 10), _row(100, "CE", 50), _row(110, "CE", 500),
            _row(90, "PE", 400), _row(100, "PE", 60), _row(110, "PE", 10)]
    a = views.options_analytics(_chain(rows), now_ms=1000)
    # settlement 100: CE 90 pays 10*10, PE 110 pays 10*10 -> 200, the minimum
    assert a["max_pain"] == 100
    assert a["pcr_oi"] == round(470 / 560, 3)
    assert a["pcr_volume"] is None and a["totals"]["volume_ce"] is None   # not zero
    assert a["atm"] == 100 and a["strike_step"] == 10
    assert a["fields_available"]["volume"] is False


def test_transition_matrix_counts_consecutive_codes():
    m = views.transition_matrix([{"code": 2}, {"code": 2}, {"code": 3}, {"code": None}, {"code": 2}])
    assert m["counts"] == {"REG02": {"REG02": 1, "REG03": 1}, "REG03": {"REG02": 1}}
    assert m["evaluations"] == 4


def test_catalogue_lists_all_strategies():
    c = views.catalogue()
    assert [s["strategy_id"] for s in c["strategies"]][:2] == ["S00", "S01"]
    assert len(c["strategies"]) == 14
