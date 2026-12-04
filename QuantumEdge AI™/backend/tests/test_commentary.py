"""Real-time commentary on every analysis page, and chart bars at any interval."""
import time

from fastapi.testclient import TestClient

from qe.api import live_commentary as lcm
from qe.p04_features.candles import bars_from_ticks

T0 = 1_796_355_900_000          # 2026-12-04 09:15:00 IST


def test_bars_from_ticks_align_to_open():
    ticks = [(T0 + i * 1000, 100 + i) for i in range(70)]
    b = bars_from_ticks("NSE_IDX_NIFTY", ticks, 30)
    assert [x["start_ms"] - T0 for x in b] == [0, 30_000, 60_000]
    assert b[0]["open"] == 100 and b[0]["close"] == 129 and b[0]["state"] == "CLOSED" and b[-1]["state"] == "OPEN"


def test_every_topic_builds_without_data():
    for t in lcm.TOPICS:
        r = lcm.build(t, "NIFTY", lambda k: 1 if k == "now_ms" else None)
        assert r["decision_use"] is False and r["lines"], t
        assert all(ln["tone"] in ("pos", "neg", "warn", "neutral") and ln["text"] for ln in r["lines"])


def test_commentary_on_a_simulated_day(tmp_path, monkeypatch):
    from qe.api import main as M
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    monkeypatch.setenv("QE_AUTOMATION", "0")
    monkeypatch.setenv("QE_CONTEXT_FEEDS", "0")
    monkeypatch.setenv("QE_AUTO_LIVE", "0")
    with TestClient(M.app) as c:
        c.post("/api/run", json={"mode": "simulate", "speed": 0, "seed": 4})
        for _ in range(600):
            if M.runner.info.get("state") != "RUNNING":
                break
            time.sleep(0.1)
        assert M.runner.info["state"] == "FINISHED", M.runner.info
        for t in lcm.TOPICS:
            r = c.get(f"/api/commentary/{t}", params={"underlying": "NIFTY"}).json()
            assert r["topic"] == t and r["lines"] and r["as_of_ms"], t
        reg = c.get("/api/commentary/regime").json()["lines"][0]
        assert "NIFTY is in" in reg["text"] and reg["ts_ms"]
        assert c.get("/api/commentary/nope").status_code == 404
        b30 = c.get("/api/candles/NIFTY", params={"sec": 30}).json()
        b1 = c.get("/api/candles/NIFTY", params={"sec": 60}).json()
        assert b30["interval_s"] == 30 and len(b30["bars"]) > len(b1["bars"]) > 300
        assert c.get("/api/candles/NIFTY", params={"sec": 7}).status_code == 400


def test_rest_board_downloads_missing_master(tmp_path):
    from qe.board.rest_board import RestBoardService
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=1\nDHAN_ACCESS_TOKEN=tok\n")
    got = []

    def dl(dest):
        got.append(dest.name)
        raise OSError("offline")

    svc = RestBoardService(tmp_path / ".env", tmp_path, tmp_path, download=dl)
    b, st = svc._build()
    assert b is None and st["status"] == "NO MASTER" and "Downloading" in st["message"]
    for _ in range(50):
        if svc._dl["state"] == "FAILED":
            break
        time.sleep(0.02)
    assert got and got[0].startswith("instruments_") and "offline" in svc._build()[1]["message"]


def test_realtime_check_and_10s_marks(tmp_path, monkeypatch):
    from qe import pipeline as P
    from qe.api import main as M
    assert P.MARK_MS == 10_000
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    for k, v in (("QE_AUTOMATION", "0"), ("QE_CONTEXT_FEEDS", "0"), ("QE_AUTO_LIVE", "0")):
        monkeypatch.setenv(k, v)
    with TestClient(M.app) as c:
        c.post("/api/run", json={"mode": "simulate", "speed": 0, "seed": 4})
        for _ in range(600):
            if M.runner.info.get("state") != "RUNNING":
                break
            time.sleep(0.1)
        ex = c.get("/api/execution").json()
        rt = ex["realtime"]
        assert rt["rules"]["mark_every_ms"] == 10_000 and rt["rules"]["entry_quote_max_age_ms"] == 2000
        gaps = {b["t"] - a["t"] for a, b in zip(ex["pnl_series"], ex["pnl_series"][1:])}
        assert ex["pnl_series"] and min(gaps) >= 10_000 and 10_000 in gaps
        for f in ex["fills"]:
            assert f["quote_age_ms"] <= 3000
        assert rt["fills"]["n"] == 0 or rt["ok"]
        assert any(ln["label"] == "Real time" for ln in c.get("/api/commentary/execution").json()["lines"])


def test_entry_recheck_can_be_turned_off(monkeypatch):
    from datetime import date
    from qe.config import get_config
    from qe.pipeline import Platform
    from qe.sim.synthetic import SimSession
    sim = SimSession(date(2026, 12, 4), seed=4, script="sideways")
    monkeypatch.setenv("QE_ENTRY_RECHECK", "0")
    p = Platform(get_config(), sim.universe, date(2026, 12, 4), deterministic_seed="t", allow_synthetic=True)
    assert p.entry_recheck is False
    monkeypatch.setenv("QE_ENTRY_RECHECK", "1")
    p = Platform(get_config(), sim.universe, date(2026, 12, 4), deterministic_seed="t", allow_synthetic=True)
    for ts, k, it in sim.events():
        p.step(ts, k, it)
    assert p.recheck_stats["checks"] > 1000
    for t in p.trade_records():
        assert t["entry_trigger"] in ("5M_SIGNAL", "10S_RECHECK", "SCALP_TRIGGER")
        if t["entry_trigger"] == "10S_RECHECK":
            assert t["validation"].startswith("UNVALIDATED")


def test_new_topics_and_summary_never_fail_without_data():
    from qe.api import live_commentary as lcm
    src = lambda k: 1_700_000_000_000 if k == "now_ms" else None  # noqa: E731
    for t in ("scalping", "patterns", "context", "system", "summary"):
        out = lcm.build(t, "NIFTY", src)
        assert out["lines"] and out["decision_use"] is False
    s = lcm.build("summary", "NIFTY", src)
    assert s["lines"][0]["label"] == "Overall" and len(s["lines"]) > 10


def test_regime_line_names_code_and_plain_meaning():
    from qe.api import live_commentary as lcm
    reg = {"regime": {"NIFTY": {"regime_code": 20, "regime_name": "Choppy / Whipsaw", "composite_D": 5.0, "as_of_ms": 1,
                                "dimensions": {"direction": "WEAK_BULL"}, "confidence": 0.7}}}
    src = lambda k: reg if k == "regime" else 1  # noqa: E731
    txt = lcm.build("regime", "NIFTY", src)["lines"][0]["text"]
    assert "REG20" in txt and "flipping direction" in txt and "weak bull" in txt and "{" not in txt
