"""Versioned, hashed configuration (spec Section 12)."""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "qe_config.yaml"
APP_ROOT = Path(__file__).resolve().parents[2]


def load_dotenv(path: Path = APP_ROOT / ".env") -> None:
    """Read KEY=VALUE lines from the app's local, git-ignored .env without
    overriding variables already set. Values are never logged."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


from .datalib.install_carry import carry_over as _carry_over  # noqa: E402

CARRY_NOTES = _carry_over(APP_ROOT)   # new build in a new folder: bring .env and data along (7 Dec 2026)
load_dotenv()


class Config(dict):
    """A plain dict with attribute access and a content hash."""

    def __getattr__(self, item: str) -> Any:
        try:
            value = self[item]
        except KeyError as exc:  # pragma: no cover
            raise AttributeError(item) from exc
        return Config(value) if isinstance(value, dict) else value

    @property
    def hash(self) -> str:
        blob = json.dumps(self, sort_keys=True, default=str).encode()
        return "sha256:" + hashlib.sha256(blob).hexdigest()[:16]


def load_config(path: str | os.PathLike | None = None) -> Config:
    p = Path(path or os.environ.get("QE_CONFIG", DEFAULT_PATH))
    with open(p, encoding="utf-8") as fh:
        return Config(yaml.safe_load(fh))


# ---- Settings changed from the app (9 Dec 2026) --------------------------------------------------------------
# qe_config.yaml stays the starting value. A value changed in Administration > Application Configuration is saved
# to <data>/settings/user_settings.json (QE_USER_SETTINGS, set by the API to its data folder) so it survives
# app updates, and is laid over the yaml every time the config is loaded. Only the keys listed here can be set.
PAPER_CAPITAL_MIN, PAPER_CAPITAL_MAX = 10_000.0, 10_000_000_000.0
USER_KEYS = {"risk.paper_capital": (PAPER_CAPITAL_MIN, PAPER_CAPITAL_MAX)}


def user_settings_path() -> Path | None:
    p = os.environ.get("QE_USER_SETTINGS")
    return Path(p) if p else None


def read_user_settings() -> dict[str, Any]:
    """The saved overrides, keeping only known keys with values in range (a bad file is ignored, never fatal)."""
    p = user_settings_path()
    if p is None or not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, Any] = {}
    for k, (lo, hi) in USER_KEYS.items():
        v = (raw.get("values") or {}).get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= float(v) <= hi:
            out[k] = float(v)
    return out


def apply_user_settings(cfg: Config) -> Config:
    for k, v in read_user_settings().items():
        sec, key = k.split(".", 1)
        cfg.setdefault(sec, {})[key] = v
    return cfg


def set_paper_capital(value: float | None) -> dict[str, Any]:
    """Save (or, with None, remove) the paper capital override. Raises ValueError when out of range."""
    p = user_settings_path()
    if p is None:
        raise ValueError("no data folder for settings")
    raw: dict[str, Any] = {}
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            raw = {}
    vals = dict(raw.get("values") or {})
    if value is None:
        vals.pop("risk.paper_capital", None)
    else:
        v = float(value)
        if not PAPER_CAPITAL_MIN <= v <= PAPER_CAPITAL_MAX:
            raise ValueError(f"paper capital must be between {PAPER_CAPITAL_MIN:,.0f} and {PAPER_CAPITAL_MAX:,.0f}")
        vals["risk.paper_capital"] = round(v, 2)
    from datetime import datetime, timezone
    raw = {"note": "Settings changed in QuantumEdge AI (Administration > Application Configuration). "
                   "They override backend/config/qe_config.yaml. Delete this file to go back to the yaml values.",
           "values": vals, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    get_config.cache_clear()
    return raw


@lru_cache(maxsize=1)
def get_config() -> Config:
    return apply_user_settings(load_config())


def env(name: str, default: str | None = None) -> str | None:
    """Settings from the local .env / environment. Credentials are never logged."""
    return os.environ.get(name, default)
