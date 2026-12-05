"""P00 — operating mode and the live-execution lock (spec Section 6.6).

This build is PAPER ONLY. There is no broker order-placement client anywhere
in the package, and `verify_live_lock` proves that at startup and every 60 s.
Changing the mode is not possible from configuration alone: a LIVE value makes
the lock check fail, which HALTS the platform (P1 incident).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Config, env

PACKAGE_ROOT = Path(__file__).resolve().parent.parent

# DhanHQ order-routing paths and SDK calls that must never appear in this build.
FORBIDDEN_PATTERNS = [
    r"/v2/orders", r"/v2/super/orders", r"/v2/forever", r"/v2/killswitch",
    r"/v2/edis", r"\.place_order\(", r"\.modify_order\(", r"\.place_slice_order\(",
]
_SELF = Path(__file__).resolve()


@dataclass
class LockStatus:
    engaged: bool
    mode: str
    problems: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"live_lock": "ENGAGED" if self.engaged else "FAILED",
                "operating_mode": self.mode, "problems": self.problems}


def scan_for_order_routes(root: Path = PACKAGE_ROOT) -> list[str]:
    hits = []
    rx = re.compile("|".join(FORBIDDEN_PATTERNS))
    for path in root.rglob("*.py"):
        if path.resolve() == _SELF:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in rx.finditer(text):
            hits.append(f"{path.relative_to(root)}: {m.group(0)}")
    return hits


def verify_live_lock(cfg: Config) -> LockStatus:
    problems = []
    mode = str(cfg.get("operating_mode", "")).upper()
    if mode != "PAPER":
        problems.append(f"config operating_mode={mode!r}; only PAPER is allowed")
    env_mode = (env("QE_OPERATING_MODE") or "PAPER").upper()
    if env_mode != "PAPER":
        problems.append(f"environment QE_OPERATING_MODE={env_mode!r}; only PAPER is allowed")
    problems.extend(f"order route in code: {h}" for h in scan_for_order_routes())
    return LockStatus(engaged=not problems, mode="PAPER" if not problems else mode, problems=problems)
