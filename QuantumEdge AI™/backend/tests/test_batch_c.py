"""Portfolio optimizer, custom indicators, automation workflows, research governance, local user."""
from datetime import datetime

import pytest

from qe.config import get_config
from qe.research import automation as wf
from qe.research import custom_indicators as ci
from qe.research import governance as gov
from qe.research import sizing

LOCAL = {"host": "localhost"}


def test_formula_whitelist_rejects_code():
    for bad in ("__import__('os')", "close.__class__", "open('x')", "[1,2]", "close if 1 else 2", "sma(close)",
                "sma(close, n)", "sma(close, 0)", "lambda: 1", "close ** 2", "sma", "x"):
        with pytest.raises(ci.FormulaError):
            ci.check(bad)
    ci.check("(close - sma(close, 20)) / std(close, 20)")
    ci.check("-lag(close, 1) + highest(high, 3) * 2")


def test_formula_values():
    bars = {"close": [1.0, 2.0, 3.0, 4.0], "high": [2.0, 3.0, 4.0, 5.0], "open": [1.0] * 4, "low": [0.0] * 4,
            "volume": [None] * 4}
    assert ci.evaluate("sma(close, 2)", bars) == [None, 1.5, 2.5, 3.5]
    assert ci.evaluate("close - lag(close, 1)", bars) == [None, 1.0, 1.0, 1.0]
    assert ci.evaluate("highest(high, 3)", bars) == [None, None, 4.0, 5.0]
    assert ci.evaluate("close / (close - close)", bars) == [None] * 4     # divide by zero -> no value
    assert ci.evaluate("volume * 2", bars) == [None] * 4                   # index candles carry no volume


def test_indicator_save_validates(tmp_path):
    ci.save(tmp_path, [{"name": "Z-score", "formula": "(close - sma(close, 20)) / std(close, 20)"}])
    assert ci.load(tmp_path)[0]["name"] == "Z-score"
    with pytest.raises(ValueError, match="Unknown name"):
        ci.save(tmp_path, [{"name": "bad", "formula": "os"}])


def test_sizing_respects_limits():
    cfg = get_config()     # 10 lakh paper capital, 0.5% per trade, 2% premium at risk, 2 positions, 1 per underlying
    lim = sizing.limits(cfg)
    r = sizing.allocate(cfg, [
        {"name": "A", "underlying": "NIFTY", "direction": "LONG", "premium": 100, "stop": 30, "lot_size": 75},
        {"name": "B", "underlying": "NIFTY", "direction": "LONG", "premium": 100, "stop": 30, "lot_size": 75},
        {"name": "C", "underlying": "BANKNIFTY", "direction": "LONG", "premium": 100, "stop": 60, "lot_size": 35},
        {"name": "D", "underlying": "SENSEX", "direction": "SHORT", "premium": 100, "stop": 30, "lot_size": 20}])
    a, b, c, d = r["rows"]
    assert a["lots"] * 30 * 75 <= lim["max_loss_per_trade"] and a["lots"] * 100 * 75 <= lim["premium_at_risk"]
    assert b["lots"] == 0 and "NIFTY" in b["reason"]
    assert d["lots"] == 0 and "Concurrent" in d["reason"]
    assert r["totals"]["premium"] <= lim["premium_at_risk"] and r["decision_use"] is False
    assert c["lots"] >= 1 and c["lots"] * 60 * 35 * lim["correlation_factor"] <= lim["max_loss_per_trade"]


def test_automation_fires_on_change_and_time(tmp_path):
    states = {"r1": "NOT MET"}
    started = []
    ts = [datetime(2026, 12, 3, 9, 20, tzinfo=wf.IST).timestamp()]    # Thursday 09:20 IST
    a = wf.Automation(tmp_path, lambda: dict(states), lambda: "2026-12-02", lambda s: started.append(s) or "job1",
                      clock=lambda: ts[0])
    wf.save(tmp_path, [{"name": "Notify", "trigger": {"type": "rule", "rule_id": "r1"}, "action": "NOTIFY", "enabled": True},
                       {"name": "Open", "trigger": {"type": "time", "at": "09:15"}, "action": "BACKTEST_LATEST",
                        "enabled": True},
                       {"name": "Off", "trigger": {"type": "time", "at": "09:15"}, "action": "NOTIFY"}], {"r1"})
    first = a.tick()
    assert [r["workflow"] for r in first] == ["Open"] and started == ["2026-12-02"]
    assert a.tick() == []                                   # once a day; rule not yet triggered
    states["r1"] = "TRIGGERED"
    assert [r["workflow"] for r in a.tick()] == ["Notify"]
    assert a.tick() == []                                   # stays TRIGGERED: no repeat
    assert len(a.status()["runs"]) == 2
    with pytest.raises(ValueError):
        wf.save(tmp_path, [{"name": "x", "trigger": {"type": "rule", "rule_id": "nope"}, "action": "NOTIFY"}], {"r1"})
    with pytest.raises(ValueError):
        wf.save(tmp_path, [{"name": "x", "trigger": {"type": "time", "at": "9:15"}, "action": "PLACE_ORDER"}], set())


def test_governance_guards(tmp_path):
    synth = {"id": "j1", "state": "FINISHED", "runs": [{"label": "Simulated"}],
             "summary": {"synthetic_runs": 1, "signals": {"overall": {"n": 200, "hit_rate": 0.6, "sample": "OK"}},
                         "analytics": {"portfolio": {"closed_trades": 3, "net_pnl": 10}}}}
    with pytest.raises(ValueError, match="SYNTHETIC"):
        gov.review(tmp_path, synth, "ACCEPTED AS EVIDENCE", "good", "me")
    small = {**synth, "id": "j2", "summary": {**synth["summary"], "synthetic_runs": 0,
                                              "signals": {"overall": {"n": 5, "sample": "INSUFFICIENT_SAMPLE"}}}}
    with pytest.raises(ValueError, match="too small"):
        gov.review(tmp_path, small, "ACCEPTED AS EVIDENCE", "good", "me")
    with pytest.raises(ValueError, match="note"):
        gov.review(tmp_path, small, "REJECTED", "", "me")
    rec = gov.review(tmp_path, synth, "REVIEWED", "machinery ok", "me")
    assert rec["closed_trades"] == 3 and gov.load(tmp_path)["j1"]["status"] == "REVIEWED"
    gov.review(tmp_path, synth, "REJECTED", "synthetic", "me")
    assert gov.load(tmp_path)["j1"]["history"][0]["status"] == "REVIEWED"


def test_batch_c_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from qe.api import main as M
    monkeypatch.setattr(M, "DATA_DIR", tmp_path)
    monkeypatch.setenv("QE_AUTOMATION", "0")
    with TestClient(M.app) as c:
        assert c.get("/api/user").json()["profile"]["name"] == "Local user"
        assert c.post("/api/user", json={"name": "Manoj"}).status_code == 403          # not from this PC
        assert c.post("/api/user", json={"name": "Manoj"}, headers=LOCAL).json()["profile"]["name"] == "Manoj"
        r = c.post("/api/custom_indicators", json={"indicators": [{"name": "Gap", "formula": "close - sma(close, 3)"}]},
                   headers=LOCAL)
        assert r.status_code == 200
        v = c.get("/api/custom_indicators?underlying=NIFTY").json()
        assert v["indicators"][0]["name"] == "Gap" and v["decision_use"] is False
        assert c.post("/api/custom_indicators/preview", json={"formula": "import os"}).status_code == 422
        o = c.post("/api/portfolio/optimize", json={"candidates": [
            {"name": "A", "underlying": "NIFTY", "premium": 100, "stop": 30, "lot_size": 75}]}).json()
        assert o["rows"][0]["lots"] >= 1
        g = c.get("/api/governance").json()
        assert g["audit"][0]["what"] == "Custom indicators saved" and g["audit"][0]["who"] == "Manoj"
        assert c.get("/api/automation").json()["monitor"]["running"] is False
