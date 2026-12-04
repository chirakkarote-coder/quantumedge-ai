"""P01/P02 — read sessions captured by the DhanHQ data recorder.

The recorder (repo root `recorder/`, package `qe_recorder`, built in a sibling
workstream) owns the DhanHQ connection, binary codec, rate governor and raw
capture. This module does NOT talk to DhanHQ. It reads the recorder's session
folders and turns them into canonical Observations and ChainSnapshots, so the
platform can replay any recorded day deterministically (spec 14.1).

Session layout (data/sessions/<YYYY-MM-DD_HHMMSS>/):
  universe.json, observations.jsonl.gz, depth20.jsonl.gz, chain_snapshots.jsonl.gz
"""
from __future__ import annotations

import gzip
import heapq
import json
from pathlib import Path
from typing import Any, Iterator

from ..common.enums import Provenance
from ..common.models import ChainRow, ChainSnapshot, Instrument, Observation

try:  # Reuse the recorder's own reader when it is installed.
    from qe_recorder.store import iter_jsonl as _recorder_iter_jsonl  # type: ignore
except Exception:  # noqa: BLE001
    _recorder_iter_jsonl = None


def iter_jsonl(base: Path) -> Iterator[dict[str, Any]]:
    """Read ``base`` (e.g. observations.jsonl) from its .gz or plain form, as the
    recorder writes plain JSONL while recording and gzips on close."""
    if _recorder_iter_jsonl is not None:
        yield from _recorder_iter_jsonl(base)
        return
    gz = base.with_name(base.name + ".gz")
    path, opener = (gz, gzip.open) if gz.exists() else (base, open)
    if not path.exists():
        return
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                return  # truncated last line after a crash


def load_manifest(session_dir: Path) -> dict[str, Any]:
    p = Path(session_dir) / "manifest.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def load_universe(session_dir: Path) -> dict[str, Instrument]:
    data = json.loads((session_dir / "universe.json").read_text(encoding="utf-8"))
    items = data["instruments"] if isinstance(data, dict) else data
    return {i["instrument_id"]: Instrument.from_dict(i) for i in items}


def _f(x: Any) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


IST_SKEW_MS = 19_800_000          # 5 h 30 m


def _exchange_ms(rec: dict[str, Any]) -> int:
    """The recorder's last-trade time. Recordings made while it assumed DhanHQ sends IST wall-clock
    seconds came out exactly 5 h 30 m early on Manoj's account (4 Dec 2026); that skew is undone here."""
    recv = int(rec["receive_ms"])
    ex = int(rec.get("exchange_ms") or recv)
    if abs((recv - ex) - IST_SKEW_MS) < 15 * 60_000:
        ex += IST_SKEW_MS
    return ex


def observation_from_record(rec: dict[str, Any], simulated: bool = False) -> Observation:
    prov = Provenance(rec.get("provenance", "REAL"))
    if simulated:
        prov = Provenance.SYNTHETIC   # never let simulated data pass as REAL
    return Observation(
        instrument_id=rec["instrument_id"],
        exchange_ms=_exchange_ms(rec),
        receive_ms=int(rec["receive_ms"]),
        process_ms=int(rec.get("process_ms") or rec["receive_ms"]),
        ltp=_f(rec.get("ltp")), bid=_f(rec.get("bid")), ask=_f(rec.get("ask")),
        bid_qty=rec.get("bid_qty"), ask_qty=rec.get("ask_qty"),
        volume=rec.get("volume"), oi=rec.get("oi"),
        provenance=prov,
        seq=rec.get("seq"),
    )


def chain_from_record(rec: dict[str, Any], simulated: bool = False) -> ChainSnapshot:
    """Parse the DhanHQ option chain response kept unchanged by the recorder."""
    data = (rec.get("response") or {}).get("data") or {}
    rows: list[ChainRow] = []
    for strike_s, sides in (data.get("oc") or {}).items():
        strike = float(strike_s)
        for kind in ("ce", "pe"):
            s = sides.get(kind)
            if not s:
                continue
            g = s.get("greeks") or {}
            rows.append(ChainRow(
                strike=strike, kind=kind.upper(), ltp=_f(s.get("last_price")),
                bid=_f(s.get("top_bid_price")), ask=_f(s.get("top_ask_price")),
                bid_qty=s.get("top_bid_quantity"), ask_qty=s.get("top_ask_quantity"),
                oi=s.get("oi"), volume=s.get("volume"),
                iv=_f(s.get("implied_volatility")),
                delta=_f(g.get("delta")), gamma=_f(g.get("gamma")),
                theta=_f(g.get("theta")), vega=_f(g.get("vega")),
                security_id=str(s.get("security_id")) if s.get("security_id") else None,
            ))
    return ChainSnapshot(
        snapshot_id=rec["snapshot_id"], underlying=rec["underlying"], expiry=rec["expiry"],
        captured_ms=int(rec.get("captured_ms") or rec.get("request_ms")),
        spot=_f(data.get("last_price")), rows=rows,
        provenance=Provenance.SYNTHETIC if simulated else Provenance(rec.get("provenance", "REAL")),
    )


def iter_session(session_dir: str | Path) -> Iterator[tuple[int, str, Any]]:
    """Yield (ts_ms, kind, item) in timestamp order: kind is 'obs', 'chain' or 'depth'."""
    d = Path(session_dir)
    sim = bool(load_manifest(d).get("simulated"))
    streams = [
        (("obs", observation_from_record(r, sim)) for r in iter_jsonl(d / "observations.jsonl")
         if r.get("instrument_id")),
        (("chain", chain_from_record(r, sim)) for r in iter_jsonl(d / "chain_snapshots.jsonl")),
        (("depth", r) for r in iter_jsonl(d / "depth20.jsonl")),
    ]

    def keyed(it):
        for kind, item in it:
            ts = (item.receive_ms if kind == "obs" else
                  item.captured_ms if kind == "chain" else int(item["receive_ms"]))
            yield ts, kind, item

    yield from heapq.merge(*(keyed(s) for s in streams), key=lambda t: t[0])
