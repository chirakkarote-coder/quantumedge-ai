"""Late start: today is rebuilt from 09:15 with DhanHQ minute candles and earlier recordings."""
import json
from datetime import date, datetime

from qe.datalib.market_hours import IST
from qe.p01_acquisition.morning import morning_prefix

DAY = date(2026, 12, 4)


def _ms(h, m, s=0):
    return int(datetime(2026, 12, 4, h, m, s, tzinfo=IST).timestamp() * 1000)


def _session(root, name, start_ms, n, step_ms=1000):
    d = root / "sessions" / name
    d.mkdir(parents=True)
    (d / "universe.json").write_text(json.dumps({"instruments": [
        {"instrument_id": "NSE_IDX_NIFTY", "underlying": "NIFTY", "kind": "IDX", "segment": "IDX_I", "security_id": "13"},
        {"instrument_id": "NSE_FUT_NIFTY_2026-12-29", "underlying": "NIFTY", "kind": "FUT", "segment": "NSE_FNO",
         "security_id": "5001", "expiry": "2026-12-29"}]}))
    rows = []
    for i in range(n):
        t = start_ms + i * step_ms
        rows.append({"instrument_id": "NSE_IDX_NIFTY", "receive_ms": t, "ltp": 25000 + i})
        rows.append({"instrument_id": "NSE_OPT_NIFTY_2026-12-08_25000_CE", "receive_ms": t, "ltp": 100})
    (d / "observations.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return d


def test_prefix_uses_dhan_minutes_then_earlier_recording(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DHAN_CLIENT_ID=x\nDHAN_ACCESS_TOKEN=y\n")
    _session(tmp_path, "2026-12-04_094542", _ms(9, 45, 42), 60)
    live = _session(tmp_path, "2026-12-04_115600", _ms(11, 56), 5)
    calls = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        calls.append(b)
        t0 = _ms(9, 15) // 1000
        ts = [t0 + 60 * i for i in range(375)]
        out = {"timestamp": ts, "open": [25000.0] * 375, "high": [25010.0] * 375, "low": [24990.0] * 375,
               "close": [25005.0] * 375}
        if b["instrument"] == "FUTIDX":
            out.update(volume=[10] * 375, open_interest=[500] * 375)
        return 200, json.dumps(out).encode()

    st = {}
    ev = list(morning_prefix(tmp_path, live, DAY, env, stats=st, now_ms=lambda: _ms(12, 0), post=post, sleep=lambda s: None))
    assert ev[0][1] == "catchup" and ev[0][2] is True
    assert {c["instrument"] for c in calls} == {"INDEX", "FUTIDX"}
    obs = [x for _, k, x in ev if k == "obs"]
    ts = [t for t, k, _ in ev if k in ("obs", "chain")]
    assert ts == sorted(ts) and ts[0] == _ms(9, 15, 1)            # from market open
    assert max(ts) < _ms(11, 56)                                  # nothing past the live session's first tick
    assert all("_OPT_" not in o.instrument_id for o in obs)       # no option ticks replayed
    dhan_idx = [o for o in obs if o.instrument_id == "NSE_IDX_NIFTY" and o.receive_ms < _ms(9, 45, 42)]
    assert len(dhan_idx) == 30 * 4                                # 09:15-09:44 minutes, four prints each
    assert any(o.receive_ms >= _ms(9, 45, 42) for o in obs)       # then the earlier recording
    assert st["backfill"]["earlier_sessions"] and st["backfill"]["dhan"]


def test_prefix_without_token_still_uses_recordings(tmp_path):
    _session(tmp_path, "2026-12-04_091500", _ms(9, 15), 10)
    live = _session(tmp_path, "2026-12-04_100000", _ms(10, 0), 2)
    ev = list(morning_prefix(tmp_path, live, DAY, tmp_path / "missing.env", now_ms=lambda: _ms(10, 1),
                             post=lambda *a: (_ for _ in ()).throw(AssertionError("no call")), sleep=lambda s: None))
    assert len([1 for _, k, _ in ev if k == "obs"]) == 10


def test_ist_skew_in_trade_time_is_undone():
    from qe.p01_acquisition.recorder_source import observation_from_record
    r = 1_796_366_870_583
    o = observation_from_record({"instrument_id": "X", "receive_ms": r, "exchange_ms": r - 19_802_583})
    assert abs(o.exchange_ms - r) < 5_000
    o2 = observation_from_record({"instrument_id": "X", "receive_ms": r, "exchange_ms": r - 900})
    assert o2.exchange_ms == r - 900


def test_morning_futures_minutes_reach_the_candle_book():
    """DhanHQ futures candles carry no bid/ask; their price, volume and OI must still build bars."""
    from datetime import date

    from qe.common.enums import Provenance
    from qe.common.models import Observation
    from qe.config import get_config
    from qe.pipeline import Platform
    from qe.sim.synthetic import SimSession
    sim = SimSession(date(2026, 12, 3), seed=1, script="trend_up")
    p = Platform(get_config(), sim.universe, date(2026, 12, 3), deterministic_seed="t", allow_synthetic=True)
    fid = p.fut_ids["NIFTY"]
    t0 = p_t = None
    from qe.datalib.market_hours import IST
    from datetime import datetime
    t0 = int(datetime(2026, 12, 3, 9, 15, tzinfo=IST).timestamp() * 1000)
    cum = 0
    for k in range(5):
        cum += 1000
        p_t = t0 + k * 60_000 + 59_000
        o = Observation(instrument_id=fid, exchange_ms=p_t, receive_ms=p_t, process_ms=p_t, provenance=Provenance.REAL,
                        ltp=25000.0 + k, volume=cum, oi=100000)
        p.step(p_t, "obs", o)
    s = p.candles.get(fid, 1)
    assert s is not None and len(s.closed) == 4 and all(c.volume == 1000 for c in s.closed[1:])
