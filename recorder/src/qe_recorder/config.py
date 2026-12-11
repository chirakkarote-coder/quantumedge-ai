"""Runtime settings. Credentials come from the environment or a local .env file only."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


def load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader (KEY=VALUE lines). Existing environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class Settings:
    client_id: str
    access_token: str
    data_dir: Path
    feed_url: str = "wss://api-feed.dhan.co"
    depth_url: str = "wss://depth-api-feed.dhan.co/twentydepth"
    api_base: str = "https://api.dhan.co/v2"
    strikes_each_side: int = 15
    # Option expiries per underlying (Appendix E: NIFTY two weeklies, BANKNIFTY current monthly).
    expiries: dict[str, int] = field(default_factory=lambda: {"NIFTY": 2, "BANKNIFTY": 1})
    depth_strikes_each_side: int = 2    # 20-level depth on ATM +/- N strikes of the nearest expiry, plus near future
    chain_interval_s: float = 3.0       # DhanHQ: one option-chain call per 3 s
    ltt_ist_wallclock: bool = True

    @classmethod
    def from_env(cls, require_credentials: bool = True) -> "Settings":
        load_dotenv()
        cid = os.environ.get("DHAN_CLIENT_ID", "")
        tok = os.environ.get("DHAN_ACCESS_TOKEN", "")
        if require_credentials and (not cid or not tok):
            raise SystemExit("DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN must be set (see .env.example).")
        return cls(
            client_id=cid, access_token=tok,
            data_dir=Path(os.environ.get("QE_DATA_DIR", "data")),
            strikes_each_side=int(os.environ.get("QE_STRIKES_EACH_SIDE", 15)),
            expiries=parse_expiries(os.environ.get("QE_EXPIRIES", "NIFTY=2,BANKNIFTY=1")),
            depth_strikes_each_side=int(os.environ.get("QE_DEPTH_STRIKES_EACH_SIDE", 2)),
            ltt_ist_wallclock=os.environ.get("QE_LTT_IST_WALLCLOCK", "true").lower() == "true",
        )

    def redacted(self) -> dict:
        return {"client_id": self.client_id[:2] + "***" if self.client_id else "", "data_dir": str(self.data_dir),
                "strikes_each_side": self.strikes_each_side, "expiries": self.expiries,
                "depth_strikes_each_side": self.depth_strikes_each_side,
                "ltt_ist_wallclock": self.ltt_ist_wallclock}


def parse_expiries(text: str) -> dict[str, int]:
    out = {}
    for part in text.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().upper()] = int(v)
    return out


def token_expiry(token: str) -> datetime | None:
    """Read the ``exp`` claim of a JWT access token without verifying it."""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
        return datetime.fromtimestamp(int(exp), timezone.utc) if exp else None
    except Exception:
        return None
