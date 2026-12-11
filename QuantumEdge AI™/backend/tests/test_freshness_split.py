"""10 Dec 2026: an index the running session does not hold shows its LAST AVAILABLE real value (time and
source) outside market hours, not NO DATA; the global ribbon comes as NIFTY | BANK NIFTY columns plus
shared tiles with India VIX."""
import json
import shutil
import time

from fastapi.testclient import TestClient

from qe.datalib import index_day as ID

from test_index_day import write_rolling


def _env(monkeypatch, M, root):
    monkeypatch.setattr(M, "DATA_DIR", root)
    for k, v in (("QE_AUTOMATION", "0"), ("QE_CONTEXT_FEEDS", "0"), ("QE_AUTO_LIVE", "0"), ("QE_HISTORY_AUTO", "0"),
                 ("QE_ORACLE_WEEKLY", "0"), ("QE_CSV_EXPORT", "0"), ("QE_AUTOSTART", "0"), ("QE_AUTO_BACKTEST", "0")):
        monkeypatch.setenv(k, v)


def _bank_nifty_only_day(root):
    """A real-data day that holds BANK NIFTY only, like sessions/<day>_HIST_BANKNIFTY."""
    full = ID.build_day(root, "2026-12-02")
    one = root / "sessions" / "2026-12-02_HIST_BANKNIFTY"
    one.mkdir(parents=True)
    uni = json.loads((full / "universe.json").read_text())
    uni["instruments"] = [i for i in uni["instruments"] if i["underlying"] == "BANKNIFTY"]
    (one / "universe.json").write_text(json.dumps(uni))
    with open(full / "observations.jsonl") as src, open(one / "observations.jsonl", "w") as dst:
        for line in src:
            if "BANKNIFTY" in line:
                dst.write(line)
    shutil.copy(full / "chain_snapshots.jsonl", one / "chain_snapshots.jsonl")
    man = json.loads((full / "manifest.json").read_text())
    man.update(underlyings=["BANKNIFTY"], content={"BANKNIFTY": "INDEX_ONLY"})
    (one / "manifest.json").write_text(json.dumps(man))
    return one


def _wait_finished(c):
    for _ in range(800):
        if c.get("/api/status").json()["run"]["state"] == "FINISHED":
            return
        time.sleep(0.025)
    raise AssertionError("replay did not finish")


def test_missing_index_shows_last_available_value_outside_market_hours(tmp_path, monkeypatch):
    from qe.api import main as M
    write_rolling(tmp_path, days=("2026-12-02", "2026-12-03"))
    one = _bank_nifty_only_day(tmp_path)
    _env(monkeypatch, M, tmp_path)
    monkeypatch.setattr(M.dhan_quotes, "cache", None)
    monkeypatch.setattr(M, "_freshness_session_open", lambda now: False)
    monkeypatch.setattr(M.last_chains, "get", lambda u, now_ms=None: None)
    last_close = float(open(ID.rolling_path(tmp_path, "NIFTY")).read().strip().splitlines()[-1].split(",")[5])
    with TestClient(M.app) as c:
        c.post("/api/run", json={"mode": "replay", "session": one.name, "speed": 0})
        _wait_finished(c)
        rows = {r["source"]: r for r in c.get("/api/freshness").json()["rows"]}
        n = rows["NIFTY index ticks"]
        assert n["status"] == "LAST AVAILABLE", n
        assert n["value"] == last_close and n["last_ist"].startswith("2026-12-03")
        assert "not in this session" in n["note"] and "BANKNIFTY only" in n["note"] and "1-minute history" in n["note"]
        assert rows["BANKNIFTY index ticks"]["status"] == "OK"
        assert rows["NIFTY option chain"]["status"] == "NO DATA"          # nothing saved anywhere: said so, no value
        assert "no saved chain" in rows["NIFTY option chain"]["note"]

        # In market hours a missing index is a real fault: it stays NO DATA (with the last value in the note).
        monkeypatch.setattr(M, "_freshness_session_open", lambda now: True)
        rows = {r["source"]: r for r in c.get("/api/freshness").json()["rows"]}
        assert rows["NIFTY index ticks"]["status"] == "NO DATA" and "Last real value" in rows["NIFTY index ticks"]["note"]

        # Saved chain on disk -> LAST AVAILABLE with its time and source.
        monkeypatch.setattr(M, "_freshness_session_open", lambda now: False)
        monkeypatch.setattr(M.last_chains, "get", lambda u, now_ms=None: {"as_of_ms": 1796810340000, "expiry": "2026-12-15",
                                                                      "source": "DhanHQ option chain (recorded by this app)"})
        rows = {r["source"]: r for r in c.get("/api/freshness").json()["rows"]}
        assert rows["NIFTY option chain"]["status"] == "LAST AVAILABLE" and "2026-12-15" in rows["NIFTY option chain"]["note"]

        # Split ribbon: NIFTY | BANK NIFTY columns, India VIX shared; the missing NIFTY price is the last real value.
        r = c.get("/api/ribbon_split").json()
        assert r["indices"] == ["NIFTY", "BANKNIFTY"]
        assert r["per"]["NIFTY"][0]["key"] == "px:NIFTY" and r["per"]["BANKNIFTY"][0]["key"] == "px:BANKNIFTY"
        px = r["per"]["NIFTY"][0]
        assert px["status"] == "LAST AVAILABLE" and px["raw"] == last_close and "as of" in px["sub"]
        assert r["per"]["BANKNIFTY"][0]["status"] == "REAL"
        assert r["shared"][0]["key"] == "vix"
        assert r["shared"][0]["value"] is None or r["shared"][0]["status"] != "UNAVAILABLE"   # never a made-up VIX
        assert {i["key"] for i in r["shared"]} >= {"vix", "paper_pnl", "data", "system"}
        data = next(i for i in r["shared"] if i["key"] == "data")
        assert "NIFTY 50: no data" in data["sub"]
        c.post("/api/stop")
