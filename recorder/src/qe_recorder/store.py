"""Session storage: one folder per recorded session.

    sessions/<YYYY-MM-DD>_<HHMMSS>/
      manifest.json            what was recorded, versions, counts
      universe.json            the instruments subscribed (snapshot of the instrument master)
      raw_frames.bin           every market-feed WebSocket frame, unchanged: [int64 receive_ns][uint32 len][bytes]
      raw_depth.bin            every 20-level depth WebSocket frame, same framing
      depth20.jsonl.gz         normalised depth sides (BID/ASK, 20 levels each)
      observations.jsonl.gz    normalised records with exchange/receive/process timestamps
      chain_snapshots.jsonl.gz option chain REST responses, unchanged, with capture time
      events.jsonl.gz          connection, subscription, rate-limit and recorder events (logged as data)

Files are written as plain JSONL while recording and gzipped on close, so a crash
leaves readable data behind. ``iter_jsonl`` reads either form.
"""

from __future__ import annotations

import gzip
import json
import os
import struct
import time
from datetime import datetime
from pathlib import Path
from typing import Iterator

from . import __version__
from .instruments import Instrument, save_universe
from .packets import IST, Packet, ltt_to_datetime

_RAW_HDR = struct.Struct("<qI")


def iter_raw(path: Path) -> Iterator[tuple[int, bytes]]:
    with open(path, "rb") as f:
        while True:
            h = f.read(_RAW_HDR.size)
            if len(h) < _RAW_HDR.size:
                return
            ns, n = _RAW_HDR.unpack(h)
            data = f.read(n)
            if len(data) < n:
                return
            yield ns, data


def iter_jsonl(base: Path) -> Iterator[dict]:
    """Read ``base`` (e.g. observations.jsonl) from its .gz or plain form."""
    gz = base.with_name(base.name + ".gz")
    if gz.exists():
        opener, p = gzip.open, gz
    elif base.exists():
        opener, p = open, base
    else:
        return
    with opener(p, "rt") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    return  # truncated last line after a crash


def iso_ms(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, IST).isoformat(timespec="milliseconds")


def normalise(pkt: Packet, by_sid: dict[tuple[str, str], Instrument], seq: int, receive_ns: int,
              ltt_ist_wallclock: bool = True) -> dict:
    inst = by_sid.get((pkt.segment, pkt.security_id))
    ex = ltt_to_datetime(pkt.ltt, ltt_ist_wallclock) if pkt.ltt else None
    exchange_ms = int(ex.timestamp() * 1000) if ex else None
    rec = {
        "seq": seq,
        "instrument_id": inst.instrument_id if inst else None,
        "segment": pkt.segment, "security_id": pkt.security_id, "packet": pkt.kind,
        "exchange_ms": exchange_ms, "receive_ms": receive_ns // 1_000_000, "process_ms": time.time_ns() // 1_000_000,
        "provenance": "REAL",
    }
    for k in ("ltp", "ltq", "volume", "oi", "open", "high", "low", "close", "prev_close", "prev_oi", "avg_price",
              "total_buy_qty", "total_sell_qty"):
        v = getattr(pkt, k)
        if v is not None:
            rec[k] = v
    if pkt.depth:
        d0 = pkt.depth[0]
        rec.update(bid=d0.bid, ask=d0.ask, bid_qty=d0.bid_qty, ask_qty=d0.ask_qty,
                   depth_levels=sum(1 for d in pkt.depth if d.bid > 0 or d.ask > 0))
    return rec


class SessionStore:
    def __init__(self, root: Path, started: datetime | None = None, label: str | None = None):
        started = started or datetime.now(IST)
        name = label or started.strftime("%Y-%m-%d_%H%M%S")
        self.dir = root / "sessions" / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.started = started
        self._raw = open(self.dir / "raw_frames.bin", "ab")
        self._rawd = open(self.dir / "raw_depth.bin", "ab")
        self._depth = open(self.dir / "depth20.jsonl", "a")
        self._obs = open(self.dir / "observations.jsonl", "a")
        self._chain = open(self.dir / "chain_snapshots.jsonl", "a")
        self._events = open(self.dir / "events.jsonl", "a")
        self.counts = {"frames": 0, "depth_frames": 0, "depth_sides": 0, "observations": 0, "chain_snapshots": 0, "events": 0}
        self._last_flush = time.monotonic()
        self.meta: dict = {}

    def write_universe(self, instruments: list[Instrument]) -> None:
        save_universe(self.dir / "universe.json", instruments)

    def raw(self, receive_ns: int, frame: bytes) -> None:
        self._raw.write(_RAW_HDR.pack(receive_ns, len(frame)) + frame)
        self.counts["frames"] += 1
        self._maybe_flush()

    def raw_depth(self, receive_ns: int, frame: bytes) -> None:
        self._rawd.write(_RAW_HDR.pack(receive_ns, len(frame)) + frame)
        self.counts["depth_frames"] += 1
        self._maybe_flush()

    def depth(self, rec: dict) -> None:
        self._depth.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.counts["depth_sides"] += 1

    def observation(self, rec: dict) -> None:
        self._obs.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.counts["observations"] += 1

    def chain(self, rec: dict) -> None:
        self._chain.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.counts["chain_snapshots"] += 1

    def event(self, etype: str, **fields) -> None:
        rec = {"ts_ms": time.time_ns() // 1_000_000, "event": etype, **fields}
        self._events.write(json.dumps(rec, default=str) + "\n")
        self._events.flush()
        self.counts["events"] += 1

    def _maybe_flush(self) -> None:
        if time.monotonic() - self._last_flush > 1.0:
            for f in (self._raw, self._rawd, self._depth, self._obs, self._chain):
                f.flush()
            self._last_flush = time.monotonic()

    def close(self, compress: bool = True) -> Path:
        for f in (self._raw, self._rawd, self._depth, self._obs, self._chain, self._events):
            f.flush()
            os.fsync(f.fileno())
            f.close()
        if compress:
            for name in ("depth20.jsonl", "observations.jsonl", "chain_snapshots.jsonl", "events.jsonl"):
                p = self.dir / name
                with open(p, "rb") as src, gzip.open(self.dir / (name + ".gz"), "ab") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
                p.unlink()
        manifest = {
            "recorder_version": __version__,
            "started": self.started.isoformat(),
            "closed": datetime.now(IST).isoformat(),
            "counts": self.counts,
            **self.meta,
        }
        (self.dir / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
        return self.dir
