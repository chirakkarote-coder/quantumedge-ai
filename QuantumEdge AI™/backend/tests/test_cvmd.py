from qe.common.enums import GateResult, Provenance, Quality
from qe.p03_cvmd.service import CVMD
from tests.helpers import ms, obs, universe

CE = "NSE_OPT_NIFTY_2026-12-09_24500_CE"


def test_crossed_quote_is_invalid(cfg):
    c = CVMD(cfg, universe())
    o = c.ingest(obs(CE, ms(10, 0), ltp=100, bid=101, ask=100.5))
    assert o.quality == Quality.INVALID and "DQ_CROSSED_QUOTE" in o.quality_reasons


def test_off_tick_price_is_invalid(cfg):
    c = CVMD(cfg, universe())
    o = c.ingest(obs(CE, ms(10, 0), ltp=100.03, bid=100, ask=100.1))
    assert o.quality == Quality.INVALID


def test_duplicate_dropped(cfg):
    c = CVMD(cfg, universe())
    c.ingest(obs(CE, ms(10, 0), ltp=100, bid=99.95, ask=100.05, seq=1))
    o = c.ingest(obs(CE, ms(10, 0), ltp=100, bid=99.95, ask=100.05, seq=1))
    assert o.quality_reasons == ["DQ_DUPLICATE"] and c.counters["duplicates"] == 1


def test_unknown_instrument_invalid(cfg):
    c = CVMD(cfg, universe())
    assert c.ingest(obs("NSE_OPT_X", ms(10, 0), ltp=1)).quality == Quality.INVALID


def test_option_missing_bid_ask_incomplete(cfg):
    c = CVMD(cfg, universe())
    assert c.ingest(obs(CE, ms(10, 0), ltp=100)).quality == Quality.INCOMPLETE


def test_entry_gate_blocks_stale_quote(cfg):
    c = CVMD(cfg, universe())
    t = ms(10, 0)
    c.ingest(obs(CE, t, ltp=100, bid=99.95, ask=100.05))
    assert c.gate("DQ-07", CE, t + 1000).result == GateResult.PASS
    g = c.gate("DQ-07", CE, t + 2500)
    assert g.result == GateResult.BLOCKED and "DQ_STALE" in g.reasons


def test_entry_gate_rejects_non_real_provenance(cfg):
    cfg["allow_synthetic"] = False
    c = CVMD(cfg, universe())
    t = ms(10, 0)
    c.ingest(obs(CE, t, ltp=100, bid=99.95, ask=100.05, prov=Provenance.SYNTHETIC))
    g = c.gate("DQ-07", CE, t)
    assert g.result == GateResult.BLOCKED and "DQ_PROVENANCE_SYNTHETIC" in g.reasons


def test_freshness_uses_arrival_time_not_last_trade_time():
    """DhanHQ's LTT is the last trade; a quote that just arrived is current even if the last trade was long ago."""
    from qe.common.enums import Provenance
    from qe.common.models import Instrument, Observation
    from qe.config import get_config
    from qe.p03_cvmd.service import CVMD
    T = 1_796_360_000_000            # 2026-12-04 10:43 IST
    u = {"NSE_IDX_NIFTY": Instrument("NSE_IDX_NIFTY", "13", "IDX_I", "NIFTY", "IDX")}
    c = CVMD(get_config(), u)
    c.ingest(Observation("NSE_IDX_NIFTY", exchange_ms=T - 30_000, receive_ms=T, process_ms=T, ltp=25000.05, provenance=Provenance.REAL))
    g = c.gate("DQ-04", "NSE_IDX_NIFTY", T + 1000)
    assert g.ok and g.age_ms == 1000
    assert c.gate("DQ-04", "NSE_IDX_NIFTY", T + 6000).reasons == ["DQ_STALE"]
    assert c.health(T + 1000)["clock"]["median_lag_ms"] == 30_000


def test_minute_candle_prints_are_not_feed_gaps(cfg):
    """11 Dec 2026: the morning rebuilt from DhanHQ minute candles showed 'Feed gaps 586'."""
    from dataclasses import replace
    c = CVMD(cfg, universe())
    idx = "NSE_IDX_NIFTY"
    for k in range(5):
        c.ingest(replace(obs(idx, ms(10, k), ltp=24500 + k), source="DHAN_1MIN_CANDLE"))
    assert c.gaps == []
    c.ingest(obs(idx, ms(10, 9), ltp=24510))                             # a real tick 5 min later is a gap
    assert len(c.gaps) == 1
