"""UUIDv7 (time-ordered) identifiers, spec Section 12."""
import os
import time
import uuid


def uuid7(ts_ms: int | None = None) -> str:
    ms = int(time.time() * 1000) if ts_ms is None else int(ts_ms)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= ((rand >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    return str(uuid.UUID(int=value))


class DeterministicIds:
    """Replay needs identical decisions run to run (spec 14.1), so replays use
    counter-based ids seeded by the session instead of random ones."""

    def __init__(self, seed: str) -> None:
        self.seed = seed
        self.n = 0

    def __call__(self, ts_ms: int | None = None) -> str:
        self.n += 1
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{self.seed}/{self.n}"))
