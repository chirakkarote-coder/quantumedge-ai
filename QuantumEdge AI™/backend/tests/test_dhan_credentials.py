"""DhanHQ credentials screen: saved only to the local .env, never returned or
logged, tested with one market-data request, and refused from other origins."""
import base64
import json
import logging

import pytest
from fastapi.testclient import TestClient

from qe.api import dhan_credentials as dc


def _jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'HS512'})}.{enc(claims)}.c2lnbmF0dXJlX3NlY3JldA"


TOKEN = _jwt({"exp": 2_000_000_000, "dhanClientId": "1100012345"})


def test_save_keeps_other_lines_and_status_masks(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\nQE_AUTOSTART=1\nDHAN_CLIENT_ID=\nDHAN_ACCESS_TOKEN=old\nDHAN_ACCESS_TOKEN=dup\n")
    dc.save(env, "1100012345", TOKEN)
    text = env.read_text()
    assert "# comment" in text and "QE_AUTOSTART=1" in text
    assert text.count("DHAN_ACCESS_TOKEN=") == 1 and f"DHAN_ACCESS_TOKEN={TOKEN}" in text
    s = dc.status(env, now=1_999_996_400)
    assert TOKEN not in json.dumps(s) and "1100012345" not in json.dumps(s)
    assert s["token_set"] and s["client_id_masked"].endswith("2345")
    assert s["token_expiry"]["minutes_left"] == 60.0 and not s["token_expiry"]["expired"]
    assert s["token_matches_client_id"] is True


def test_save_rejects_bad_values_without_echoing_them(tmp_path):
    with pytest.raises(dc.CredentialError) as e:
        dc.save(tmp_path / ".env", "abc-secret", TOKEN)
    assert "abc-secret" not in str(e.value)
    with pytest.raises(dc.CredentialError) as e:
        dc.save(tmp_path / ".env", "1100012345", "not a token secretvalue")
    assert "secretvalue" not in str(e.value)
    assert not (tmp_path / ".env").exists()


def test_connection_test_is_market_data_only_and_redacts(tmp_path):
    env = tmp_path / ".env"
    dc.save(env, "1100012345", TOKEN)
    calls = []

    def ok_post(url, body, headers, timeout):
        calls.append((url, json.loads(body)))
        return 200, json.dumps({"status": "success", "data": {"IDX_I": {"13": {"last_price": 24123.5}}}}).encode()

    clock = lambda: 100.0
    r = dc.test_connection(env, post=ok_post, clock=clock)
    assert r["ok"] and r["nifty_ltp"] == 24123.5
    assert calls == [("https://api.dhan.co/v2/marketfeed/ltp", {"IDX_I": [13]})]

    def bad_post(url, body, headers, timeout):
        return 401, json.dumps({"errorCode": "DH-901", "errorMessage": f"Invalid token {TOKEN}"}).encode()

    clock = lambda: 200.0
    r = dc.test_connection(env, post=bad_post, clock=clock)
    assert not r["ok"] and r["error_code"] == "DH-901"
    assert TOKEN not in json.dumps(r)
    r = dc.test_connection(env, post=bad_post, clock=lambda: 201.0)   # within the cooldown
    assert r["result"] == "WAIT"


def test_api_never_returns_token_and_blocks_other_origins(tmp_path, monkeypatch, caplog):
    from qe.api import main
    monkeypatch.setattr(main, "ENV_FILE", tmp_path / ".env")
    c = TestClient(main.app, base_url="http://127.0.0.1:8765")
    caplog.set_level(logging.DEBUG)
    r = c.post("/api/dhan/credentials", json={"client_id": "1100012345", "access_token": TOKEN})
    assert r.status_code == 200 and TOKEN not in r.text
    assert TOKEN not in c.get("/api/dhan/credentials").text
    assert TOKEN not in caplog.text
    assert f"DHAN_ACCESS_TOKEN={TOKEN}" in (tmp_path / ".env").read_text()
    evil = c.post("/api/dhan/credentials", json={"client_id": "1", "access_token": TOKEN},
                  headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    rebind = TestClient(main.app, base_url="http://attacker.example").get("/api/dhan/credentials")
    assert rebind.status_code == 403
    form = c.post("/api/dhan/credentials", content="client_id=1", headers={"Content-Type": "text/plain"})
    assert form.status_code == 415
