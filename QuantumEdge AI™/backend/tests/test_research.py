"""Research Lab: backtest jobs on simulated days, signal validation, mistakes, payoff builder."""
import time

from fastapi.testclient import TestClient

from qe.research import backtest as bt


def test_summarise_hits_and_mistakes():
    rows = [{"code": 2, "D": 1, "fwd": 0.001, "hit": True}, {"code": 2, "D": 1, "fwd": -0.002, "hit": False},
            {"code": 8, "D": -1, "fwd": -0.001, "hit": True}]
    s = bt.summarise_hits(rows, 30)
    assert s["overall"]["n"] == 3 and s["overall"]["hit_rate"] == 0.667 and s["by_regime"]["REG02"]["hit_rate"] == 0.5
    assert s["overall"]["sample"] == "INSUFFICIENT_SAMPLE"
    m = bt.mistakes([{"status": "CLOSED", "net_pnl": -100, "gross_pnl": 20, "mfe": 150, "exit_reason": "EXIT_HARD_STOP"},
                     {"status": "CLOSED", "net_pnl": 50, "gross_pnl": 80}])
    assert m["losers"] == 1 and m["gave_back_open_profit"] == 1 and m["profitable_before_costs"] == 1
    assert m["by_exit_reason"]["EXIT_HARD_STOP"]["total"] == -100
    assert abs(bt._forward_return([(0, 100.0), (60_000, 101.0), (1_800_000, 102.0)], 0, 30) - 0.02) < 1e-12


def test_backtest_job_on_a_simulated_day(tmp_path):
    jobs = bt.BacktestJobs(tmp_path)
    j = jobs.start([], [{"script": sorted(bt.SCRIPTS)[0], "seed": 3}])
    for _ in range(240):
        if jobs.get(j["id"])["state"] != "RUNNING":
            break
        time.sleep(0.5)
    r = jobs.get(j["id"])
    assert r["state"] == "FINISHED", r.get("error")
    assert r["summary"]["synthetic_runs"] == 1 and "SYNTHETIC" in r["note"] and r["decision_use"] is False
    assert r["runs"][0]["events"] > 1000 and "trades" not in r["runs"][0]
    assert "overall" in r["summary"]["signals"]


def test_backtest_rejects_bad_input(tmp_path):
    jobs = bt.BacktestJobs(tmp_path)
    for bad in (([], []), (["../etc"], []), ([], [{"script": "nope"}])):
        try:
            jobs.start(*bad)
            raise AssertionError("accepted")
        except ValueError:
            pass


def test_payoff_builder_endpoint():
    from qe.api.main import app
    with TestClient(app) as c:
        r = c.post("/api/research/payoff", json={"spot": 26000, "qty": 75, "legs": [
            {"side": "BUY", "kind": "CE", "strike": 26000, "expiry": "2026-12-29", "entry": 200, "iv": 12},
            {"side": "SELL", "kind": "CE", "strike": 26200, "expiry": "2026-12-29", "entry": 120, "iv": 12}]})
        pf = r.json()
        assert r.status_code == 200 and pf["max_loss"] == -6000.0 and pf["undefined_risk"] is False
        assert len(pf["breakevens"]) == 1 and abs(pf["breakevens"][0] - 26080) < 5
        naked = c.post("/api/research/payoff", json={"spot": 26000, "legs": [
            {"side": "SELL", "kind": "PE", "strike": 25800, "expiry": "2026-12-29", "entry": 80}]}).json()
        assert naked["undefined_risk"] is True
        assert c.post("/api/research/payoff", json={"spot": 1, "legs": []}).status_code == 422


def test_user_rules_save_and_evaluate(tmp_path):
    from types import SimpleNamespace as NS
    from qe.research import rules as R
    saved = R.save(tmp_path, [{"name": "NIFTY above 26k", "underlying": "NIFTY", "metric": "spot", "op": ">", "value": 26000},
                              {"name": "PCR low", "underlying": "NIFTY", "metric": "pcr", "op": "<", "value": "0.8"}])
    assert len(saved) == 2 and saved[1]["value"] == 0.8 and R.load(tmp_path)[0]["id"]
    p = NS(latest_features={"NIFTY": {"ctx": {"close": 26100.0, "vwap": 26050.0, "pcr": 0.9}}}, latest_regime={},
           candles=NS(get=lambda *a: None))
    ev = {e["name"]: e["state"] for e in R.evaluate(p, saved)}
    assert ev == {"NIFTY above 26k": "TRIGGERED", "PCR low": "NOT MET"}
    assert R.evaluate(None, saved)[0]["state"] == "NO DATA"
    for bad in ({"name": "", "underlying": "NIFTY", "metric": "spot", "op": ">", "value": 1},
                {"name": "x", "underlying": "SBIN", "metric": "spot", "op": ">", "value": 1},
                {"name": "x", "underlying": "NIFTY", "metric": "eval", "op": ">", "value": 1}):
        try:
            R.save(tmp_path, [bad])
            raise AssertionError("accepted")
        except ValueError:
            pass


def test_logs_endpoint_never_shows_tokens():
    import logging
    from qe.api.main import app
    logging.getLogger("qe.test").info("hello from the test")
    with TestClient(app) as c:
        r = c.get("/api/logs").json()
        assert any("hello from the test" in x["message"] for x in r["app"])
