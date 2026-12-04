"""Rule-based pattern detection on constructed bars (no model, no randomness)."""
from qe.analytics import patterns


def _bars(closes, spread=2.0, t0=1_700_000_000_000):
    out, prev = [], closes[0]
    for i, c in enumerate(closes):
        o = prev
        out.append({"t": t0 + i * 60_000, "o": o, "h": max(o, c) + spread, "l": min(o, c) - spread, "c": c})
        prev = c
    return out


def _wave(points, n_each=6):
    xs = []
    for a, b in zip(points, points[1:]):
        xs += [a + (b - a) * k / n_each for k in range(n_each)]
    return xs + [points[-1]]


def test_double_top_confirmed_and_levels():
    closes = _wave([100, 130, 112, 130, 100], 8)
    r = patterns.analyse(_bars(closes), 1)
    dt = [p for p in r["patterns"] if p["pattern"] == "Double top"]
    assert dt and dt[0]["status"] == "CONFIRMED" and dt[0]["bias"] == "BEARISH"
    assert r["method"].startswith("RULE-BASED") and r["decision_use"] is False
    assert any(lv["touches"] >= 2 for lv in r["levels"])


def test_ascending_triangle():
    closes = _wave([100, 130, 108, 130, 115, 130, 121, 130, 125], 6)
    r = patterns.analyse(_bars(closes, 1.0), 1)
    assert any(p["pattern"] == "Ascending triangle" for p in r["patterns"]), r["patterns"]


def test_bull_flag():
    closes = [100.0] * 20 + [100 + 8 * k for k in range(1, 7)] + [146, 145, 144, 145, 143, 144, 143]
    r = patterns.analyse(_bars(closes, 1.0), 1)
    assert any(p["pattern"] == "Bull flag" for p in r["patterns"]), r["patterns"]


def test_bullish_engulfing_after_downtrend():
    closes = [150 - 3 * k for k in range(25)]
    b = _bars(closes, 0.5)
    last = b[-1]["c"]
    b.append({"t": b[-1]["t"] + 60_000, "o": last, "h": last + 0.5, "l": last - 6.5, "c": last - 6})
    b.append({"t": b[-1]["t"] + 60_000, "o": last - 7, "h": last + 4, "l": last - 7.5, "c": last + 3})
    r = patterns.analyse(b, 1)
    assert any(c["pattern"] == "Bullish engulfing" for c in r["candles"])


def test_warming_up():
    assert patterns.analyse(_bars([100] * 5), 1)["status"] == "WARMING UP"


def test_candles_cover_whole_session_and_drop_previous_day():
    from datetime import datetime
    from qe.common.clock import IST
    day1 = int(datetime(2026, 12, 3, 15, 0, tzinfo=IST).timestamp() * 1000)
    day2 = int(datetime(2026, 12, 4, 9, 15, tzinfo=IST).timestamp() * 1000)
    seq = [100, 98, 96, 94, 92, 90, 96]          # down drift then a bullish engulfing
    prev = _bars([100 + (i % 3) for i in range(30)], t0=day1)
    today = []
    for rep in range(30):                        # repeat the setup across the whole morning
        today += _bars(seq, t0=day2 + rep * len(seq) * 60_000)
    r = patterns.analyse(prev + today, 1)
    assert r["session_start_ms"] == day2
    assert all(c["t"] >= day2 for c in r["candles"])
    eng = [c for c in r["candles"] if c["pattern"] == "Bullish engulfing"]
    assert len(eng) >= 20                        # not cut to the last 75 bars
    assert r["latest_candle"] == r["candles"][-1]
