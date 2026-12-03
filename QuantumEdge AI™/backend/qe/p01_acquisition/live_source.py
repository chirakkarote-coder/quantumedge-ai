"""P01 — live acquisition by following the DhanHQ recorder.

The live connection is owned by the DhanHQ data recorder (`recorder/`, package
`qe_recorder`): it connects, rate-governs and writes each session to disk as
plain JSONL, flushed about once a second. The platform consumes live data by
tailing the session folder the recorder is writing (follow mode), using the
same record parsers as replay. Credentials stay with the recorder; they are
never passed through this package.

Windows note: files are opened, read from the last offset and closed on every
poll, so the recorder can still gzip and delete them when it closes the
session.

Not built yet:
  * REST quote fallback when the feed is down (spec 6.5 data-outage policy)
  * a second WebSocket connection dedicated to the exit manager (spec 9.4)
"""
from __future__ import annotations

import gzip
import heapq
import json
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from ..common.models import Instrument
from .recorder_source import chain_from_record, load_manifest, observation_from_record

STREAMS = ("observations.jsonl", "chain_snapshots.jsonl", "depth20.jsonl")


def is_recording(session_dir: Path) -> bool:
    """A session is in progress while its plain observations file exists and it has no closed manifest."""
    d = Path(session_dir)
    return (d / "observations.jsonl").exists() and not load_manifest(d).get("closed")


def latest_recording(data_dir: Path) -> Path | None:
    root = Path(data_dir) / "sessions"
    if not root.is_dir():
        return None
    live = [d for d in root.iterdir() if d.is_dir() and is_recording(d)]
    return max(live, key=lambda d: d.name) if live else None


class _Tail:
    """Reads complete new lines from a plain JSONL file; after the recorder closes
    the session, reads the rest from the gzip copy."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = 0          # bytes of uncompressed content consumed
        self.done = False

    def read(self) -> list[dict[str, Any]]:
        if self.done:
            return []
        data = b""
        if self.path.exists():
            try:
                with open(self.path, "rb") as f:
                    f.seek(self.offset)
                    data = f.read()
            except OSError:      # being rotated right now; try again next poll
                return []
        else:
            gz = self.path.with_name(self.path.name + ".gz")
            if not gz.exists():
                return []
            try:
                with gzip.open(gz, "rb") as f:
                    f.seek(self.offset)
                    data = f.read()
            except (OSError, EOFError):
                return []        # still being written
            self.done = True
        cut = data.rfind(b"\n") + 1 if not self.done else len(data)
        chunk, self.offset = data[:cut], self.offset + cut
        out = []
        for line in chunk.splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return out


def _parse(name: str, r: dict[str, Any], sim: bool) -> tuple[str | None, Any, int]:
    if name == "observations.jsonl":
        if not r.get("instrument_id"):
            return None, None, 0
        o = observation_from_record(r, sim)
        return "obs", o, o.receive_ms
    if name == "chain_snapshots.jsonl":
        c = chain_from_record(r, sim)
        return "chain", c, c.captured_ms
    return "depth", r, int(r["receive_ms"])


def follow_session(session_dir: str | Path, stop: Callable[[], bool] = lambda: False,
                   poll_s: float = 0.5, hold_ms: int = 1500,
                   now_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                   wait_universe_s: float = 60.0) -> Iterator[tuple[int, str, Any]]:
    """Yield (ts_ms, kind, item) from a session that is still being recorded.

    kind is 'obs', 'chain', 'depth', or 'universe' (a dict of instruments, sent
    first and again when the recorder re-centres strikes). Items are released in
    receive-time order once they are ``hold_ms`` old, so records from the three
    files interleave correctly. Ends when the recorder closes the session or
    ``stop()`` is true.
    """
    d = Path(session_dir)
    t0 = time.monotonic()
    while not (d / "universe.json").exists():
        if stop() or time.monotonic() - t0 > wait_universe_s:
            return
        time.sleep(poll_s)
    sim = bool(load_manifest(d).get("simulated"))
    tails = {name: _Tail(d / name) for name in STREAMS}
    heap: list[tuple[int, int, str, Any]] = []
    n = 0
    uni_mtime = 0.0
    while True:
        try:
            m = (d / "universe.json").stat().st_mtime
            if m != uni_mtime:
                data = json.loads((d / "universe.json").read_text(encoding="utf-8"))
                items = data["instruments"] if isinstance(data, dict) else data
                uni_mtime = m
                yield now_ms(), "universe", {i["instrument_id"]: Instrument.from_dict(i) for i in items}
        except (OSError, ValueError, KeyError):
            pass
        for name, t in tails.items():
            for r in t.read():
                try:
                    kind, item, ts = _parse(name, r, sim)
                except (KeyError, TypeError, ValueError):
                    continue          # a malformed record never stops the live feed
                if kind is None:
                    continue
                n += 1
                heapq.heappush(heap, (ts, n, kind, item))
        closed = bool(load_manifest(d).get("closed")) and all(t.done or not t.path.exists() and not
                                                             t.path.with_name(t.path.name + ".gz").exists()
                                                             for t in tails.values())
        mark = float("inf") if closed or stop() else now_ms() - hold_ms
        while heap and heap[0][0] <= mark:
            ts, _, kind, item = heapq.heappop(heap)
            yield ts, kind, item
        if closed or stop():
            return
        time.sleep(poll_s)
