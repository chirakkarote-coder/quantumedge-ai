"""DhanHQ credentials screen: save the client ID and access token to the local
.env, report their status (masked), and test them with one market-data call.

Rules (QEA-UI-002 review, 4 Dec 2026):
  * the token is written only to the app's own git-ignored .env;
  * the token is never returned by the API, logged, or included in errors;
  * the connection test is market data only: one LTP request for the NIFTY 50
    index. No account, funds, order or position endpoint is ever called.
"""
from __future__ import annotations

import base64
import json
from collections import deque
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

KEYS = ("DHAN_CLIENT_ID", "DHAN_ACCESS_TOKEN")
LTP_URL = "https://api.dhan.co/v2/marketfeed/ltp"
TEST_BODY = {"IDX_I": [13]}          # NIFTY 50 index; market data only
TEST_COOLDOWN_S = 3.0                # DhanHQ quote limit is 1 request per second

_CLIENT_RE = re.compile(r"^[0-9]{4,20}$")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+$")


class CredentialError(ValueError):
    """A message that is safe to show: it never contains the submitted values."""


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def token_claims(token: str) -> dict[str, Any]:
    """The JWT payload, decoded without verification (only for expiry and client ID)."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        data = json.loads(base64.urlsafe_b64decode(part))
        return data if isinstance(data, dict) else {}
    except (IndexError, ValueError):
        return {}


def _mask(value: str, keep: int = 4) -> str:
    return "" if not value else "•" * 6 + value[-keep:]


def status(env_path: Path, now: float | None = None) -> dict[str, Any]:
    """What the screen shows. Never contains the token itself."""
    now = time.time() if now is None else now
    vals = read_env(env_path)
    cid, tok = vals.get("DHAN_CLIENT_ID", ""), vals.get("DHAN_ACCESS_TOKEN", "")
    claims = token_claims(tok) if tok else {}
    exp = claims.get("exp")
    expiry = None
    if isinstance(exp, (int, float)):
        left = exp - now
        expiry = {"expires_at": datetime.fromtimestamp(exp, timezone.utc).isoformat(),
                  "minutes_left": round(left / 60, 1), "expired": left <= 0}
    tok_cid = str(claims.get("dhanClientId") or "")
    return {
        "env_file": str(env_path),
        "env_file_exists": env_path.exists(),
        "client_id_set": bool(cid),
        "client_id_masked": _mask(cid),
        "token_set": bool(tok),
        "token_masked": _mask(tok),
        "token_expiry": expiry,
        "token_matches_client_id": (tok_cid == cid) if (tok_cid and cid) else None,
        "use": "MARKET DATA ONLY. Live order execution is locked.",
    }


def save(env_path: Path, client_id: str | None, access_token: str | None, example: Path | None = None) -> None:
    """Write both values into .env, keeping every other line. Atomic replace.
    None keeps the value already saved; an empty string removes it."""
    current = read_env(env_path)
    client_id = current.get("DHAN_CLIENT_ID", "") if client_id is None else client_id.strip()
    access_token = current.get("DHAN_ACCESS_TOKEN", "") if access_token is None else access_token.strip()
    if client_id and not _CLIENT_RE.match(client_id):
        raise CredentialError("The client ID should be digits only (as shown on web.dhan.co).")
    if access_token and not _TOKEN_RE.match(access_token):
        raise CredentialError("The access token does not look like a DhanHQ token. Paste the whole token, with no spaces.")
    write_env(env_path, {"DHAN_CLIENT_ID": client_id, "DHAN_ACCESS_TOKEN": access_token}, example)


def write_env(env_path: Path, new: dict[str, str], example: Path | None = None) -> None:
    """Set keys in .env (empty value = remove from this process), keeping every other
    line and comment. Duplicate keys are collapsed so one value is in force. Atomic."""
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    elif example is not None and example.exists():
        lines = example.read_text(encoding="utf-8").splitlines()
    else:
        lines = []
    seen: set[str] = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in new:
            if key in seen:
                continue
            out.append(f"{key}={new[key]}")
            seen.add(key)
        else:
            out.append(line)
    for k in new:
        if k not in seen:
            out.append(f"{k}={new[k]}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".env.", dir=str(env_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out) + "\n")
        os.replace(tmp, env_path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    for k, v in new.items():        # keep this process in step (config.load_dotenv only sets missing keys)
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


_FRED_RE = re.compile(r"^[a-z0-9]{32}$")


def save_fred_key(env_path: Path, key: str, example: Path | None = None) -> None:
    key = (key or "").strip()
    if key and not _FRED_RE.match(key):
        raise CredentialError("A FRED API key is 32 lowercase letters and digits (from fredaccount.stlouisfed.org).")
    write_env(env_path, {"FRED_API_KEY": key}, example)


_quote_gate = threading.Lock()
_quote_last = [0.0]


REST_CALLS: deque = deque(maxlen=2000)        # (wall_s, endpoint, status) of the app's own DhanHQ REST calls


def rest_stats() -> dict[str, Any]:
    """App-side DhanHQ REST calls (board quotes, history, tests); the recorder's calls are in its own log."""
    now = time.time()
    last = REST_CALLS[-1] if REST_CALLS else None
    return {"per_min": sum(1 for t, _, _ in REST_CALLS if now - t <= 60),
            "errors_per_min": sum(1 for t, _, c in REST_CALLS if now - t <= 60 and c != 200),
            "last_wall_s": last[0] if last else None, "last_endpoint": last[1] if last else None,
            "last_status": last[2] if last else None}


def _default_post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    code = 0
    try:
        code, raw = _post(url, body, headers, timeout)
        return code, raw
    finally:
        REST_CALLS.append((time.time(), url.split("/v2/")[-1][:40], code))


def _post(url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
    if "/marketfeed/" in url:                 # DhanHQ: one market-quote request per second, app-wide
        with _quote_gate:
            wait = _quote_last[0] + 1.05 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _quote_last[0] = time.monotonic()
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


_last_test = {"t": 0.0}


def test_connection(env_path: Path, post: Callable[..., tuple[int, bytes]] = _default_post,
                    clock: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """One market-data request (NIFTY 50 LTP). The result never includes the token."""
    checked = datetime.now(timezone.utc).isoformat()
    vals = read_env(env_path)
    cid, tok = vals.get("DHAN_CLIENT_ID", ""), vals.get("DHAN_ACCESS_TOKEN", "")
    if not cid or not tok:
        return {"ok": False, "result": "NOT CONFIGURED", "message": "Save a client ID and access token first.", "checked_at": checked}
    wait = TEST_COOLDOWN_S - (clock() - _last_test["t"])
    if _last_test["t"] and wait > 0:
        return {"ok": False, "result": "WAIT", "message": f"Wait {wait:.0f} s between tests (DhanHQ rate limit).", "checked_at": checked}
    _last_test["t"] = clock()
    headers = {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}
    t0 = clock()
    try:
        code, raw = post(LTP_URL, json.dumps(TEST_BODY).encode(), headers, 10.0)
    except Exception as e:  # network down, DNS, proxy, TLS
        return {"ok": False, "result": "NETWORK ERROR", "checked_at": checked,
                "message": f"Could not reach api.dhan.co ({type(e).__name__}). Check the internet connection, proxy or firewall."}
    ms = round((clock() - t0) * 1000)
    try:
        j = json.loads(raw or b"{}")
    except ValueError:
        j = {}
    if code == 200 and j.get("status") == "success":
        ltp = (((j.get("data") or {}).get("IDX_I") or {}).get("13") or {}).get("last_price")
        return {"ok": True, "result": "CONNECTED", "message": "DhanHQ accepted the credentials for market data.",
                "nifty_ltp": ltp, "round_trip_ms": ms, "http_status": code, "checked_at": checked}
    err = str(j.get("errorCode") or j.get("errorType") or "")
    msg = str(j.get("errorMessage") or j.get("remarks") or "")
    hint = {401: "Token rejected or expired. Generate a new one on web.dhan.co.",
            403: "Not permitted. Check that the Data API subscription is active.",
            429: "Rate limited by DhanHQ. Try again in a few seconds."}.get(code, "DhanHQ refused the request.")
    safe = (msg.replace(tok, "[REDACTED]").replace(cid, "[CLIENT ID]"))[:200]
    return {"ok": False, "result": "REJECTED", "message": hint, "http_status": code, "error_code": err,
            "provider_message": safe, "round_trip_ms": ms, "checked_at": checked}
