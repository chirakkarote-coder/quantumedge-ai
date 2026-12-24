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
import re
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from ..common.models import Instrument
from .recorder_source import chain_from_record, load_manifest, observation_from_record

# depth20 is not followed: the pipeline does not use depth yet and it is the largest file.
STREAMS = ("observations.jsonl", "chain_snapshots.jsonl")
CHUNK = 4 * 1024 * 1024          # bytes read per file per pass, so a late start catches up in steps
CATCHUP_MS = 120_000             # records older than this are "catch-up" (the app started mid-session)
CHAIN_THIN_MS = 60_000           # during catch-up keep one chain snapshot a minute per expiry
_RX_MS = re.compile(rb'"(?:receive_ms|captured_ms)":\s*(\d+)')
_RX_KEY = re.compile(rb'"underlying":\s*"([^"]+)".{0,200}?"expiry":\s*"([^"]+)"')


def is_recording(session_dir: Path) -> bool:
    """A session is in progress while its plain observations file exists and it has no closed manifest."""
    d = Path(session_dir)
    return (d / "observations.jsonl").exists() and not load_manifest(d).get("closed")


def latest_recording(data_dir: Path, day: str | None = None) -> Path | None:
    """The newest unfinished recording. With day (YYYY-MM-DD) only that day's count: a recorder that was killed
    leaves its folder unfinished for ever, and on 23 Dec 2026 the app followed one of 11 Dec as if it were live."""
    root = Path(data_dir) / "sessions"
    if not root.is_dir():
        return None
    live = [d for d in root.iterdir() if d.is_dir() and (day is None or d.name.startswith(day)) and is_recording(d)]
    return max(live, key=lambda d: d.name) if live else None


class _Tail:
    """Reads complete new lines from a plain JSONL file; after the recorder closes
    the session, reads the rest from the gzip copy."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = 0          # bytes of uncompressed content consumed
        self.done = False
        self.more = False        # the last read stopped at CHUNK; more is already on disk
        self.size = 0            # file size at the last read (plain file only)

    def read_lines(self, chunk: int | None = None) -> list[bytes]:
        chunk = chunk or CHUNK
        if self.done:
            return []
        data = b""
        self.more = False
        if self.path.exists():
            try:
                with open(self.path, "rb") as f:
                    f.seek(0, 2)
                    self.size = f.tell()
                    f.seek(self.offset)
                    data = f.read(chunk)
                self.more = self.offset + len(data) < self.size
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
        body, self.offset = data[:cut], self.offset + cut
        return [ln for ln in (x.strip() for x in body.splitlines()) if ln]

    def read(self) -> list[dict[str, Any]]:
        out = []
        for line in self.read_lines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return out


def _skip_old(name: str, line: bytes, old_before: int, last_chain: dict) -> bool:
    """During catch-up, skip what the engine can't use for past bars: option ticks (entries are
    blocked while catching up) and all but one chain snapshot a minute. Index and futures ticks are
    always kept, so candles, features and regime are rebuilt exactly."""
    m = _RX_MS.search(line)
    if not m or int(m.group(1)) >= old_before:
        return False
    ts = int(m.group(1))
    if name == "observations.jsonl":
        return b"_OPT_" in line[:200]
    k = _RX_KEY.search(line)
    if not k:
        return False
    key = (k.group(1), k.group(2))
    if ts - last_chain.get(key, -CHAIN_THIN_MS) < CHAIN_THIN_MS:
        return True
    last_chain[key] = ts
    return False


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
                   wait_universe_s: float = 60.0, stats: dict | None = None,
                   catchup_ms: int = CATCHUP_MS) -> Iterator[tuple[int, str, Any]]:
    """Yield (ts_ms, kind, item) from a session that is still being recorded.

    kind is 'obs', 'chain', 'universe' (a dict of instruments, sent first and
    again when the recorder re-centres strikes) or 'catchup' (True while records
    are older than ``catchup_ms``, i.e. the app started mid-session; False once
    it has caught up). Items are released in receive-time order once they are
    ``hold_ms`` old, so records from the files interleave correctly. Files are
    read in CHUNK steps, so a late start yields its first bars within seconds
    instead of after parsing the whole morning. ``stats`` (optional dict) is
    filled with counters for the feed-rate display. Ends when the recorder closes
    the session or ``stop()`` is true.
    """
    st = stats if stats is not None else {}
    st.update(records=0, skipped=0, by_kind={}, last_ts=None, last_wall_ms=None, catching_up=None,
              behind_ms=None, bytes_read=0, bytes_total=0, session=Path(session_dir).name)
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
    last_chain: dict = {}
    last_read_ts: dict[str, int] = {}
    catching = None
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
        old_before = now_ms() - catchup_ms
        lag = min((last_read_ts[nm] for nm, t in tails.items() if t.more and nm in last_read_ts), default=None)
        for name, t in tails.items():
            if lag is not None and last_read_ts.get(name, -1) > lag + 60_000:
                continue              # this file is well ahead of a file still catching up; let that one read
            for line in t.read_lines():
                if _skip_old(name, line, old_before, last_chain):
                    st["skipped"] += 1
                    continue
                try:
                    kind, item, ts = _parse(name, json.loads(line), sim)
                except (KeyError, TypeError, ValueError):
                    continue          # a malformed record never stops the live feed
                if kind is None:
                    continue
                n += 1
                last_read_ts[name] = ts
                heapq.heappush(heap, (ts, n, kind, item))
        st["bytes_read"] = sum(t.offset for t in tails.values())
        st["bytes_total"] = sum(max(t.size, t.offset) for t in tails.values())
        behind = [t for t in tails.values() if t.more]
        newest = max(last_read_ts.values(), default=None)
        now_catching = bool(behind) or bool(heap and heap[0][0] < old_before)
        if now_catching != catching and (newest is not None or behind):
            catching = now_catching
            st["catching_up"] = catching
            yield now_ms(), "catchup", catching
        closed = bool(load_manifest(d).get("closed")) and all(t.done or not t.path.exists() and not
                                                             t.path.with_name(t.path.name + ".gz").exists()
                                                             for t in tails.values())
        mark = float("inf") if closed or stop() else now_ms() - hold_ms
        for nm, t in tails.items():        # a file with more on disk bounds the release, keeping order
            if t.more and nm in last_read_ts:
                mark = min(mark, last_read_ts[nm])
        while heap and heap[0][0] <= mark:
            ts, _, kind, item = heapq.heappop(heap)
            st["records"] += 1
            st["by_kind"][kind] = st["by_kind"].get(kind, 0) + 1
            st["last_ts"] = ts
            st["last_wall_ms"] = now_ms()
            st["behind_ms"] = now_ms() - ts
            yield ts, kind, item
        if closed or stop():
            return
        time.sleep(poll_s if not behind else 0.005)   # short pause while catching up keeps the web pages responsive
