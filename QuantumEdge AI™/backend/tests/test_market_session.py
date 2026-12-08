"""QEA-MSH-001 section 24: calendar, session, time-zone, scheduler, deal and source tests."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from qe.context.service import us_eastern_offset_h
from qe.datalib import institutional as ia
from qe.datalib.market_session import CFG, IST, MarketSession, tz_for

HAS_TZ = tz_for("Europe/London") is not None


def at(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST)


@pytest.fixture
def ms(tmp_path):
    return MarketSession(tmp_path)


# ---------------------------------------------------------------- calendar (24.1)
def test_verified_holiday_and_normal_day_and_weekend(ms):
    assert ms.day(at(2026, 12, 25, 10).date())["kind"] == "HOLIDAY"
    assert ms.day(at(2026, 12, 4, 10).date())["kind"] == "TRADING"
    assert ms.day(at(2026, 12, 5, 10).date())["kind"] == "WEEKEND"


def test_missing_calendar_year_is_unknown_not_trading(ms):
    d = ms.day(at(2027, 1, 4, 10).date())
    assert d["kind"] == "UNKNOWN" and d["trading_day"] is None
    s = ms.status("NSE_EQUITY_CASH", at(2027, 1, 4, 10))
    assert s["status"] == "UNKNOWN" and s["display"] == "UNKNOWN"


def test_clearing_status_is_never_assumed(ms):
    assert ms.day(at(2026, 12, 4, 10).date())["clearing_allowed"] is None
    assert ms.calendar_view()["clearing_holidays"]["status"] == "UNAVAILABLE"


def test_muhurat_is_pending_and_does_not_override(ms):
    sp = ms.special_sessions()
    assert sp and all(not s["operational"] and s["verification_status"] == "PENDING" for s in sp)
    assert ms.status("NSE_EQUITY_CASH", at(2026, 11, 8, 18, 30))["status"] == "WEEKEND"


# ---------------------------------------------------------------- sessions (24.2)
@pytest.mark.parametrize("hm,state", [((8, 30), "CLOSED"), ((9, 3), "PREOPEN"), ((9, 10), "AUCTION"),
                                      ((9, 13), "PREOPEN"), ((11, 0), "REGULAR"), ((15, 35), "POST_MARKET")])
def test_cash_session_states(ms, hm, state):
    assert ms.status("NSE_EQUITY_CASH", at(2026, 12, 4, *hm))["status"] == state


def test_holiday_beats_the_clock(ms):
    s = ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 25, 11))
    assert s["status"] == "HOLIDAY" and s["holiday_name"] == "Christmas"


def test_unverified_schedule_never_reads_plain_open(ms):
    s = ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 4, 11))
    assert s["status"] == "REGULAR" and s["display"] == "OPEN (schedule not verified)"
    assert s["time_to_close_seconds"] == int((at(2026, 12, 4, 15, 30) - at(2026, 12, 4, 11)).total_seconds())


def test_fo_extension_window_is_unknown_until_verified(ms):
    s = ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 8, 15, 35))
    assert s["status"] == "UNKNOWN" and s["close_time"] == "15:45"
    assert ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 8, 15, 50))["status"] == "POST_MARKET"
    ms.verify("NSE_EQUITY_DERIVATIVES", "2026-12-07", "NSE/FAOP/TEST", "tester")
    s2 = ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 8, 15, 35))
    assert s2["status"] == "REGULAR" and s2["display"] == "OPEN" and s2["session_schedule_status"] == "VERIFIED"


def test_expiring_index_derivative_closes_1530(ms):
    s = ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 8, 15, 35), expiry_today=True)
    assert s["close_time"] == "15:30" and s["status"] == "POST_MARKET"
    assert ms.status("NSE_EQUITY_DERIVATIVES", at(2026, 12, 8, 15, 35), expiry_today=False)["status"] == "UNKNOWN"


def test_cash_segment_unaffected_by_fo_extension(ms):
    assert ms.status("NSE_EQUITY_CASH", at(2026, 12, 8, 15, 35))["status"] == "POST_MARKET"


def test_countdown_to_next_open_skips_weekend(ms):
    s = ms.status("NSE_EQUITY_CASH", at(2026, 12, 5, 12))
    assert s["next_session_open"].startswith("2026-12-07T09:00")


def test_verify_needs_circular(ms):
    with pytest.raises(ValueError):
        ms.verify("NSE_EQUITY_DERIVATIVES", "2026-12-07", " ", "x")


def test_config_has_no_verified_claim_without_circular():
    cfg = yaml.safe_load(Path(CFG).read_text(encoding="utf-8"))
    for seg in cfg["segments"].values():
        for v in seg["versions"]:
            assert v["source_status"] != "VERIFIED" or (v.get("circular") and v.get("verified_on"))


# ---------------------------------------------------------------- time zones (24.3)
def test_ist_and_utc_conversion(ms):
    s = ms.status("NSE_EQUITY_CASH", datetime(2026, 12, 4, 5, 30, tzinfo=timezone.utc))   # 11:00 IST
    assert s["status"] == "REGULAR" and s["current_time"].startswith("2026-12-04T11:00")


def test_midnight_rollover_uses_ist_date(ms):
    s = ms.status("NSE_EQUITY_CASH", datetime(2026, 12, 4, 19, 0, tzinfo=timezone.utc))   # 00:30 IST Saturday
    assert s["status"] == "WEEKEND"


def test_us_dst_transition():
    assert us_eastern_offset_h(datetime(2026, 3, 7).date()) == -5
    assert us_eastern_offset_h(datetime(2026, 3, 9).date()) == -4
    assert us_eastern_offset_h(datetime(2026, 11, 2).date()) == -5


@pytest.mark.skipif(not HAS_TZ, reason="no time-zone database")
def test_uk_dst_and_global_states(ms):
    g = {m["code"]: m for m in ms.global_status(datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc))["markets"]}
    assert g["LON"]["dst"] and g["LON"]["local_time"] == "09:00" and g["LON"]["status"] == "REGULAR"
    t = {m["code"]: m for m in ms.global_status(datetime(2026, 7, 1, 1, 0, tzinfo=timezone.utc))["markets"]}
    assert t["TYO"]["status"] == "REGULAR" and t["TYO"]["local_time"] == "10:00"       # Japan: no DST
    l = {m["code"]: m for m in ms.global_status(datetime(2026, 7, 1, 3, 0, tzinfo=timezone.utc))["markets"]}
    assert l["TYO"]["session_name"] == "Lunch break" and l["SGP"]["status"] == "REGULAR"
    w = {m["code"]: m for m in ms.global_status(datetime(2026, 12, 2, 8, 0, tzinfo=timezone.utc))["markets"]}
    assert not w["LON"]["dst"] and w["LON"]["local_time"] == "08:00"
    assert w["SGP"]["status"] == "REGULAR" and w["SGP"]["local_time"] == "16:00"
    assert w["TYO"]["status"] == "CLOSED"     # 17:00 Tokyo


@pytest.mark.skipif(not HAS_TZ, reason="no time-zone database")
def test_global_order_east_to_west(ms):
    offs = [m["utc_offset_min"] for m in ms.global_status()["markets"] if m.get("utc_offset_min") is not None]
    assert offs == sorted(offs, reverse=True)


def test_global_unknown_without_tz_database(ms, monkeypatch):
    import qe.datalib.market_session as m
    monkeypatch.setattr(m, "tz_for", lambda name: m.IST if name == "Asia/Kolkata" else None)
    rows = ms.global_status()["markets"]
    assert all(r["status"] == "UNKNOWN" for r in rows if r["code"] not in ("IST", "GIFT") and r["timezone"] != "Asia/Kolkata")


# ---------------------------------------------------------------- scheduler (24.6)
def test_open_and_close_events_once_and_restart_safe(tmp_path):
    a = MarketSession(tmp_path)
    ev1 = a.tick(at(2026, 12, 4, 10))
    assert any(e["event"] == "MARKET_OPENED" and e["segment"] == "NSE_EQUITY_CASH" for e in ev1)
    assert a.tick(at(2026, 12, 4, 10, 5)) == []
    b = MarketSession(tmp_path)                       # restart
    assert b.tick(at(2026, 12, 4, 10, 10)) == []
    closed = b.tick(at(2026, 12, 4, 16))
    assert {e["segment"] for e in closed if e["event"] == "SEGMENT_CLOSED"} >= {"NSE_EQUITY_CASH", "NSE_EQUITY_DERIVATIVES"}
    keys = [json.loads(x)["key"] for x in (tmp_path / "market_session_events.jsonl").read_text().splitlines()]
    assert len(keys) == len(set(keys))
    assert all(e["authority"].startswith("NONE") for e in a.events())


def test_holiday_blocks_open_event(ms):
    ev = ms.tick(at(2026, 12, 25, 10))
    assert not any(e["event"] == "MARKET_OPENED" for e in ev)
    assert any(e["event"] == "HOLIDAY_CONFIRMED" for e in ev)


def test_missing_calendar_prevents_activation(ms):
    assert ms.tick(at(2027, 1, 4, 10)) == []


# ---------------------------------------------------------------- deals (24.4) and sources (24.5)
def deal(**kw):
    base = {"deal_category": "BULK", "transaction_side": "BUY", "symbol": "ABC", "trade_date": "2026-12-04",
            "client_name": "X FUND", "quantity": 1000, "price": 100.0}
    base.update(kw)
    return base


def test_valid_bulk_and_block_kept_apart():
    a, _ = ia.validate(deal())
    b, _ = ia.validate(deal(deal_category="BLOCK"))
    assert a["deal_value"] == 100000.0 and a["key"] != b["key"]
    agg = ia.aggregate([a, b])
    assert agg["bulk_buy_count"] == 1 and agg["block_buy_count"] == 1


@pytest.mark.parametrize("kw,err", [({"quantity": None}, "missing quantity"), ({"price": None}, "missing price"),
                                    ({"transaction_side": "HOLD"}, "invalid transaction side"),
                                    ({"quantity": 0}, "zero or negative quantity"),
                                    ({"deal_value": 5}, "deal value does not match quantity x price")])
def test_invalid_records_rejected(kw, err):
    r, errs = ia.validate(deal(**kw))
    assert r is None and err in errs


def test_missing_client_kept_as_unknown():
    r, errs = ia.validate(deal(client_name=None))
    assert not errs and r["client_name"] is None


def test_duplicates_and_revisions():
    a, _ = ia.validate(deal())
    a2, _ = ia.validate(deal(revision=1, verification_status="VERIFIED"))
    out = ia.dedupe([a, a, a2])
    assert len(out) == 1 and out[0]["revision"] == 1


def test_aggregation_by_symbol_side_and_dates():
    rs = [ia.validate(deal(quantity=q, transaction_side=s, trade_date=d))[0]
          for q, s, d in ((100, "BUY", "2026-12-03"), (200, "BUY", "2026-12-04"), (50, "SELL", "2026-12-04"))]
    agg = ia.aggregate(rs, date_from="2026-12-04")
    assert agg["record_count"] == 2 and agg["bulk_buy_value"] == 20000.0 and agg["bulk_sell_value"] == 5000.0
    assert agg["largest_buy"]["quantity"] == 200


def test_restricted_source_shows_unavailable_not_zero():
    act = ia.InstitutionalActivity()
    act.records = [ia.validate(deal())[0]]          # even if records existed, a restricted source shows none
    d = act.deals("BULK")
    assert d["data_status"] == "RESTRICTED" and d["records"] == [] and d["total"] is None
    s = act.summary()
    assert s["data_status"] == "UNAVAILABLE" and s["aggregates"] is None
    assert s["dark_pool_proxy"]["data_status"] == "NOT IMPLEMENTED"


def test_unestablished_permission_is_not_approved(tmp_path):
    p = tmp_path / "perm.yaml"
    p.write_text("sources:\n  NSE_BULK_BLOCK_REPORT: {classification: UNVERIFIED, approved_for_automation: true}\n")
    assert ia.InstitutionalActivity(p).source_state("BULK")["approved"] is False
    p.write_text(":::bad yaml")
    assert ia.InstitutionalActivity(p).source_state("BULK")["data_status"] == "UNAVAILABLE"
