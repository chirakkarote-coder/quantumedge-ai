"""DhanHQ history -> replayable day: format, labels and a full replay through the paper pipeline."""
import json
import math
import random
import time
from datetime import date, datetime, timedelta

from qe.datalib import history_session as hs
from qe.datalib.market_hours import IST


def fake_post_factory(day: date, seed: int = 3):
    rnd = random.Random(seed)
    t0 = int(datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST).timestamp())
    spot, path = 25000.0, []
    for i in range(375):
        o = spot
        spot *= math.exp(rnd.gauss(0.00012, 0.0007))
        path.append((t0 + 60 * i, o, max(o, spot) + 3, min(o, spot) - 3, spot))

    def opt(strike, kind, s, mins_left):
        intr = max(0.0, s - strike) if kind == "CE" else max(0.0, strike - s)
        tv = 0.004 * s * math.sqrt(max(mins_left, 1) / 375 + 2) * math.exp(-abs(s - strike) / (0.012 * s))
        return round(intr + tv, 1)

    calls = []

    def post(url, body, headers, timeout):
        b = json.loads(body)
        calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/intraday") and b["exchangeSegment"] == "NSE_FNO":
            return 200, json.dumps({"timestamp": [p[0] for p in path], "open": [p[4] + 40 for p in path], "high": [p[4] + 45 for p in path],
                                    "low": [p[4] + 35 for p in path], "close": [p[4] + 40 for p in path],
                                    "volume": [rnd.randint(2000, 9000) for _ in path], "open_interest": [1_000_000 + i for i in range(375)]}).encode()
        if url.endswith("/intraday"):
            return 200, json.dumps({"timestamp": [p[0] for p in path], "open": [p[1] for p in path], "high": [p[2] for p in path],
                                    "low": [p[3] for p in path], "close": [p[4] for p in path], "volume": [0] * 375}).encode()
        ref = b["strike"]
        off = 0 if ref == "ATM" else int(ref[3:])
        kind = "CE" if b["drvOptionType"] == "CALL" else "PE"
        blk = {k: [] for k in ("open", "high", "low", "close", "iv", "oi", "volume", "spot", "strike", "timestamp")}
        for i, (t, _, _, _, c) in enumerate(path):
            k = round(c / 50) * 50 + off * 50
            px = opt(k, kind, c, 375 - i)
            for f, v in (("open", px), ("high", px), ("low", px), ("close", px), ("iv", 12.5), ("oi", 100000), ("volume", 5000),
                         ("spot", c), ("strike", k), ("timestamp", t)):
                blk[f].append(v)
        return 200, json.dumps({"data": {kind.lower(): blk, ("pe" if kind == "CE" else "ce"): None}}).encode()
    return post, calls


def test_expiry_rules():
    assert hs.weekly_expiry(date(2026, 12, 3)) == date(2026, 12, 8)          # Tuesday after
    assert hs.weekly_expiry(date(2025, 7, 1)) == date(2025, 7, 3)            # Thursday before Sep 2025
    assert hs.monthly_expiry(date(2026, 12, 3)) == date(2026, 12, 29)        # last Tuesday
    assert hs.monthly_expiry(date(2026, 12, 30)) == date(2027, 1, 26)


def test_build_and_backtest_a_history_day(tmp_path, monkeypatch):
    from qe.api import main as M
    day = date(2026, 12, 2)
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    (tmp_path / "master").mkdir()
    (tmp_path / "master" / "instruments_2026-12-04.csv").write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,SEM_EXPIRY_DATE,UNDERLYING_SYMBOL\n"
        "NSE,D,5001,FUTIDX,NIFTY-Dec2026-FUT,65.0,2026-12-29 14:30:00,NIFTY\n"
        "NSE,D,7001,OPTIDX,NIFTY-Dec2026-25000-CE,65.0,2026-12-08 14:30:00,NIFTY\n")
    post, calls = fake_post_factory(day)
    jobs = hs.HistorySessions(tmp_path / ".env", tmp_path, post=post, sleep=lambda s: None)
    j = jobs.start(["NIFTY"], day.isoformat(), day.isoformat())
    for _ in range(200):
        if jobs.jobs[j["id"]]["state"] != "RUNNING":
            break
        time.sleep(0.05)
    job = jobs.public(jobs.jobs[j["id"]])
    assert job["state"] == "FINISHED" and job["sessions"] == ["2026-12-02_HIST_NIFTY"], job
    assert calls.count("rollingoption") == 42 and calls.count("intraday") == 2
    sdir = tmp_path / "sessions" / "2026-12-02_HIST_NIFTY"
    man = json.loads((sdir / "manifest.json").read_text())
    assert man["source"] == "DHANHQ_HISTORY" and man["modelled_spreads"] and man["expiry"] == "2026-12-08"
    first_opt = next(json.loads(ln) for ln in open(sdir / "observations.jsonl") if "_OPT_" in ln)
    assert first_opt["provenance"] == "ESTIMATED" and first_opt["bid"] < first_opt["ltp"] < first_opt["ask"]

    from qe.config import get_config
    from qe.p01_acquisition.recorder_source import iter_session, load_universe
    from qe.pipeline import Platform
    p = Platform(get_config(), load_universe(sdir), day, deterministic_seed="h", allow_modelled=True)
    for ts, k, it in iter_session(sdir):
        p.step(ts, k, it)
    assert p.cvmd.health(p.now_ms)["NIFTY"]["result"] in ("PASS", "PASS_WITH_RESTRICTIONS")
    assert len([s for s in p.selections if s["underlying"] == "NIFTY"]) >= 60
    assert "ESTIMATED" in p.provenance_seen and p.fut_ids["NIFTY"] == "NSE_FUT_NIFTY_2026-12-29"
    assert any(c.get("sub_scores", {}).get("participation") is not None for c in p.latest_candidates.get("NIFTY", [])) or \
        not p.latest_candidates.get("NIFTY")
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    assert any(s["name"] == "2026-12-02_HIST_NIFTY" for s in M.sessions()["sessions"])


def test_long_jobs_allowed_and_built_days_skipped(tmp_path):
    from datetime import timedelta
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    (tmp_path / "sessions" / "2026-11-02_HIST_NIFTY").mkdir(parents=True)
    (tmp_path / "sessions" / "2026-11-02_HIST_NIFTY" / "manifest.json").write_text(json.dumps({"builder": hs.BUILDER}))
    (tmp_path / "sessions" / "2026-11-03_HIST_NIFTY").mkdir(parents=True)        # built before trimming: rebuilt
    calls = []

    def post(url, body, headers, timeout):
        calls.append(url)
        return 200, b"{}"
    jobs = hs.HistorySessions(tmp_path / ".env", tmp_path, post=post, sleep=lambda s: None)
    j = jobs.start(["NIFTY"], "2026-08-03", "2026-11-27")          # ~4 months, far more than the old 22-day cap
    assert j["spec"]["trading_days"] > 60 and j["skipped_existing"] == 1 and j["total"] == j["spec"]["trading_days"] - 1
    assert j["eta_min"] > 0 and j["requests_est"] == j["total"] * hs.HistorySessions.requests_per_day()
    jobs.stop(j["id"])
    import pytest
    with pytest.raises(ValueError):
        jobs.start(["NIFTY"], (date(2026, 11, 27) - timedelta(days=500)).isoformat(), "2026-11-27")
