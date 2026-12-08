"""Rolling 1-minute history: fetch only missing days, append without duplicates, start backtest days."""
import json
from datetime import date, datetime, timedelta

from qe.datalib.keeper import HistoryKeeper
from qe.datalib.market_hours import IST, is_trading_day


def _candles(d0: date, d1: date):
    ts = []
    d = d0
    while d <= d1:
        if is_trading_day(d):
            base = int(datetime(d.year, d.month, d.day, 9, 15, tzinfo=IST).timestamp())
            ts += [base + 60 * k for k in range(385)]     # 09:15 to 15:39, as DhanHQ returns recent days
        d += timedelta(days=1)
    n = len(ts)
    return {"timestamp": ts, "open": [1.0] * n, "high": [2.0] * n, "low": [0.5] * n, "close": [1.5] * n, "volume": [0] * n}


def test_keeper_fetches_missing_days_and_appends(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    bodies, started = [], []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        bodies.append(b)
        # DhanHQ treats toDate as inclusive, so the day after the requested end comes back too
        return 200, json.dumps(_candles(date.fromisoformat(b["fromDate"]), date.fromisoformat(b["toDate"]))).encode()
    now = [datetime(2026, 12, 3, 16, 0, tzinfo=IST)]
    k = HistoryKeeper(tmp_path, tmp_path / ".env", lambda us, f, t: started.append((us, f, t)) or {"total": 1},
                      post=post, sleep=lambda s: None, now=lambda: now[0])
    assert k.settings()["days"] == 30 and k.settings()["enabled"]
    assert k.due()
    k.run_once()
    st = k.status()
    nifty = next(f for f in st["files"] if f["underlying"] == "NIFTY")
    n1 = nifty["rows"]
    assert n1 % 375 == 0 and nifty["last"] == "2026-12-03 15:29:00"   # nothing after the close, nothing from 4 Dec
    assert started and started[-1][2] == "2026-12-03" and not k.due()
    # next day after the close: only the new day is fetched
    bodies.clear()
    now[0] = datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    assert k.due()
    k.run_once()
    assert all(b["fromDate"] == "2026-12-04" for b in bodies)
    nifty = next(f for f in k.status()["files"] if f["underlying"] == "NIFTY")
    assert nifty["rows"] == n1 + 375                     # appended, nothing duplicated or dropped


def test_keeper_waits_for_token_and_can_be_switched_off(tmp_path):
    k = HistoryKeeper(tmp_path, tmp_path / ".env", lambda *a: {}, post=lambda *a: (500, b""), sleep=lambda s: None)
    assert not k.run_once()["ok"]
    k.save(enabled=False, days=100)
    assert not k.due() and k.settings()["days"] == 100


def test_backtest_days_wait_for_the_close_in_market_hours(tmp_path):
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    started = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        return 200, json.dumps(_candles(date.fromisoformat(b["fromDate"]), date.fromisoformat(b["toDate"]))).encode()
    now = [datetime(2026, 12, 4, 11, 0, tzinfo=IST)]          # Friday, market open
    k = HistoryKeeper(tmp_path, tmp_path / ".env", lambda us, f, t: started.append((us, f, t)) or {"total": 1},
                      post=post, sleep=lambda s: None, now=lambda: now[0])
    k.run_once()
    assert not started and k.due()                               # rolling file updated, replay days deferred
    assert any("waiting for the market close" in n for n in k.state["notes"])
    k.run_once(force=True)                                       # Update now
    assert started
    started.clear()
    now[0] = datetime(2026, 12, 4, 15, 50, tzinfo=IST)
    k.state.pop("done_through", None)
    k.run_once()
    assert started and not k.due()


def test_keeper_reports_dhan_errors_and_retries(tmp_path):
    from datetime import datetime
    from qe.datalib.market_hours import IST
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1100000001\nDHAN_ACCESS_TOKEN=abc\n", encoding="utf-8")
    called = []
    k = HistoryKeeper(tmp_path, tmp_path / ".env", lambda *a: {"total": 0}, post=lambda *a: (401, b'{"errorMessage":"Invalid token"}'),
                      sleep=lambda s: None, now=lambda: datetime(2026, 12, 4, 19, 0, tzinfo=IST), on_update=lambda: called.append(1))
    r = k.run_once()
    assert r["ok"] is False and "DhanHQ HTTP 401" in k.state["last_result"]
    assert k.due() is True              # not marked done: the next check tries again
    assert called == [1]                # the app is told, so it can switch as soon as data exists
