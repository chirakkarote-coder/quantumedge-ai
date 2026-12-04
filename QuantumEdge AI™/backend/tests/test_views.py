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
    assert len(c["strategies"]) == 16 and c["strategies"][-1]["strategy_id"] == "S15"


def test_transition_commentary_reads_the_current_row():
    from qe.api.views import transition_commentary
    h = [{"code": c} for c in [2, 2, 2, 14, 2, 2, 2]]
    c = transition_commentary(h, {"invalidation": {"level": 26000.0, "rule": "5m close below nearest support zone"}})
    text = " ".join(c["lines"])
    assert "REG02" in text and "last 3 evaluations" in text
    assert "of 5 evaluations that started in this regime, 4 stayed" in text and "REG14" in text
    assert not c["judged"] and "Too few transitions" in text and "26,000.00" in text and c["decision_use"] is False
    assert transition_commentary([], None)["judged"] is False
