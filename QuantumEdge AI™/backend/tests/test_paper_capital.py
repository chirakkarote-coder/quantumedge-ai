"""Paper capital can be changed in the app (9 Dec 2026): saved beside the data, laid over qe_config.yaml,
range-checked, refused from other origins; and the optional database shows NOT USED, not UNAVAILABLE."""
import json

from fastapi.testclient import TestClient

from qe import config as qc


def test_override_is_laid_over_yaml_and_can_be_reset(tmp_path, monkeypatch):
    f = tmp_path / "settings" / "user_settings.json"
    monkeypatch.setenv("QE_USER_SETTINGS", str(f))
    qc.get_config.cache_clear()
    base = float(qc.load_config()["risk"]["paper_capital"])
    assert qc.get_config()["risk"]["paper_capital"] == base
    qc.set_paper_capital(250000)
    assert qc.get_config()["risk"]["paper_capital"] == 250000.0
    assert json.loads(f.read_text())["values"]["risk.paper_capital"] == 250000.0
    assert qc.get_config()["risk"]["daily_loss_limit_pct"] == qc.load_config()["risk"]["daily_loss_limit_pct"]
    qc.set_paper_capital(None)
    assert qc.get_config()["risk"]["paper_capital"] == base
    qc.get_config.cache_clear()


def test_bad_values_and_bad_files_are_ignored(tmp_path, monkeypatch):
    f = tmp_path / "user_settings.json"
    monkeypatch.setenv("QE_USER_SETTINGS", str(f))
    for bad in (5, 1e12, -1):
        try:
            qc.set_paper_capital(bad)
            raise AssertionError("accepted out-of-range capital")
        except ValueError:
            pass
    f.write_text("{not json")
    assert qc.read_user_settings() == {}
    f.write_text(json.dumps({"values": {"risk.paper_capital": 1, "risk.max_concurrent_positions": 99}}))
    assert qc.read_user_settings() == {}
    qc.get_config.cache_clear()


def test_api_sets_capital_locally_only(tmp_path, monkeypatch):
    from qe.api import main
    monkeypatch.setenv("QE_USER_SETTINGS", str(tmp_path / "user_settings.json"))
    qc.get_config.cache_clear()
    c = TestClient(main.app, base_url="http://127.0.0.1:8765")
    r = c.post("/api/settings/paper-capital", json={"capital": 500000})
    assert r.status_code == 200 and r.json()["capital"] == 500000.0 and r.json()["source"] == "app setting"
    assert c.get("/api/config").json()["config"]["risk"]["paper_capital"] == 500000.0
    assert c.post("/api/settings/paper-capital", json={"capital": 10}).status_code == 400
    evil = c.post("/api/settings/paper-capital", json={"capital": 600000}, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert c.post("/api/settings/paper-capital", json={"capital": None}).json()["source"] == "qe_config.yaml"
    qc.get_config.cache_clear()


def test_database_not_configured_is_not_a_fault():
    from qe.api import views

    class S:
        conn = None

    class B:
        redis = None
    comps = views.system(None, {"state": "IDLE"}, B(), S())["components"]
    db = next(x for x in comps if x["component"].startswith("Database"))
    assert db["state"] == "NOT USED" and "files" in db["detail"]
