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


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()


def env(name: str, default: str | None = None) -> str | None:
    """Settings from the local .env / environment. Credentials are never logged."""
    return os.environ.get(name, default)
