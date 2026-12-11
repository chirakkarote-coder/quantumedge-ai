"""P01 — rebuild today from market open when live follow starts late.

When the app (or the recorder) starts after 09:15, the session it follows holds only
the data from that moment, so charts, indicators and the regime would begin
mid-morning. Before following the live session this module replays, in time order:

  1. DhanHQ 1-minute candles (POST /v2/charts/intraday) for NIFTY and BANK NIFTY
     index, and for the near-month futures in the universe, from 09:15 up to the
     first recorded tick. Index candles become four prints a minute in the order
     O -> L/H -> H/L -> C (the path inside a minute is an assumption; the prices
     are DhanHQ's). Futures carry the minute close, volume and OI, no bid/ask.
  2. Earlier recordings from today (the recorder was restarted), index and
     futures ticks plus one option-chain snapshot a minute.

Only index, futures and chains are replayed: they rebuild candles, features and
the regime exactly. Option ticks are not, and no strategy runs on these old bars
(the platform is in catch-up mode), so no trade is ever placed on old data.
"""
from __future__ import annotations

import gzip
import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from ..api import dhan_credentials as dc
from ..common.models import Instrument
from .recorder_source import chain_from_record, load_manifest, observation_from_record

IST_OPEN = (9, 15)
INDEX_SID = {"NIFTY": "13", "BANKNIFTY": "25"}
BASE = "https://api.dhan.co/v2/charts/intraday"
TICK = 0.05


def _tick(x: float) -> float:
    return round(round(x / TICK) * TICK, 2)


def _open_ms(day: date) -> int:
    from ..datalib.market_hours import IST
    return int(datetime(day.year, day.month, day.day, *IST_OPEN, tzinfo=IST).timestamp() * 1000)


def _lines(path: Path) -> Iterator[bytes]:
    gz = path.with_name(path.name + ".gz")
    if path.exists():
        fh = open(path, "rb")
    elif gz.exists():
        fh = gzip.open(gz, "rb")
    else:
        return
    with fh:
        for line in fh:
            line = line.strip()
            if line:
                yield line


def first_ts(session_dir: Path) -> int | None:
    for line in _lines(Path(session_dir) / "observations.jsonl"):
        try:
            return int(json.loads(line)["receive_ms"])
        except (ValueError, KeyError, TypeError):
            continue
    return None


def earlier_sessions(data_dir: Path, live: Path, day: date) -> list[Path]:
    root = Path(data_dir) / "sessions"
    out = []
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d == Path(live) or not d.is_dir() or not d.name.startswith(day.isoformat()) or "_HIST_" in d.name or d.name.endswith(("_DAY", "_INDEX")):
            continue
        if load_manifest(d).get("simulated") or not (d / "universe.json").exists():
            continue
        out.append(d)
    return out


def _session_events(d: Path, until_ms: int) -> tuple[dict[str, Instrument], list[tuple[int, str, Any]]]:
    data = json.loads((d / "universe.json").read_text(encoding="utf-8"))
    items = data["instruments"] if isinstance(data, dict) else data
    uni = {i["instrument_id"]: Instrument.from_dict(i) for i in items}
    ev: list[tuple[int, str, Any]] = []
    for line in _lines(d / "observations.jsonl"):
        head = line[:200]
        if b"_IDX_" not in head and b"_FUT_" not in head:
            continue
        try:
            o = observation_from_record(json.loads(line))
        except (ValueError, KeyError, TypeError):
            continue
        if o.receive_ms < until_ms and o.instrument_id in uni:
            ev.append((o.receive_ms, "obs", o))
    last: dict[tuple, int] = {}
    for line in _lines(d / "chain_snapshots.jsonl"):
        try:
            c = chain_from_record(json.loads(line))
        except (ValueError, KeyError, TypeError):
            continue
        k = (c.underlying, c.expiry)
        if c.captured_ms >= until_ms or c.captured_ms - last.get(k, -60_000) < 60_000:
            continue
        last[k] = c.captured_ms
        ev.append((c.captured_ms, "chain", c))
    return uni, ev


def dhan_minutes(env_path: Path, day: date, universe: dict[str, Instrument], until_ms: int,
                 post: Callable[..., tuple[int, bytes]] = dc._default_post,
                 sleep: Callable[[float], None] = time.sleep) -> tuple[list[tuple[int, str, Any]], list[str]]:
    """Index (and near-month futures) 1-minute candles for today, before ``until_ms``."""
    from ..common.enums import Provenance
    from ..common.models import Observation
    vals = dc.read_env(env_path)
    cid, tok = vals.get("DHAN_CLIENT_ID", ""), vals.get("DHAN_ACCESS_TOKEN", "")
    if not cid or not tok:
        return [], ["No DhanHQ token in .env, so the minutes before the recording started could not be fetched."]
    headers = {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}
    nxt = (day + timedelta(days=1)).isoformat()
    targets = [(f"NSE_IDX_{u}", {"securityId": sid, "exchangeSegment": "IDX_I", "instrument": "INDEX", "oi": False})
               for u, sid in INDEX_SID.items() if f"NSE_IDX_{u}" in universe]
    for iid, ins in universe.items():
        if ins.kind == "FUT" and ins.underlying in INDEX_SID and ins.security_id:
            targets.append((iid, {"securityId": str(ins.security_id), "exchangeSegment": "NSE_FNO",
                                  "instrument": "FUTIDX", "oi": True}))
    ev: list[tuple[int, str, Any]] = []
    notes: list[str] = []
    for iid, body in targets:
        sleep(0.25)                                  # DhanHQ Data APIs: 5 requests a second
        try:
            code, raw = post(BASE, json.dumps({**body, "interval": "1", "fromDate": day.isoformat(),
                                               "toDate": nxt}).encode(), headers, 20.0)
            j = json.loads(raw or b"{}")
        except Exception as e:  # noqa: BLE001
            notes.append(f"{iid}: could not reach api.dhan.co ({type(e).__name__})")
            continue
        if code != 200:
            notes.append(f"{iid}: DhanHQ HTTP {code} {(j.get('errorMessage') or j.get('remarks') or '')}".strip())
            continue
        ts = j.get("timestamp") or []
        cum = 0

        def mk(ms: int, **kw: Any) -> Observation:
            return Observation(instrument_id=iid, exchange_ms=ms, receive_ms=ms, process_ms=ms,
                               provenance=Provenance.REAL, source="DHAN_1MIN_CANDLE", **kw)
        n = 0
        for i, t in enumerate(ts):
            base = int(t) * 1000
            if base + 60_000 > until_ms:
                break
            o, h, lo, c = (j.get(k, [None] * len(ts))[i] for k in ("open", "high", "low", "close"))
            if None in (o, h, lo, c):
                continue
            n += 1
            if "_IDX_" in iid:
                mid = (lo, h) if c >= o else (h, lo)
                for off, px in ((1000, o), (20_000, mid[0]), (40_000, mid[1]), (59_000, c)):
                    ev.append((base + off, "obs", mk(base + off, ltp=_tick(px))))
            else:
                cum += int((j.get("volume") or [0] * len(ts))[i] or 0)
                oi = (j.get("open_interest") or [None] * len(ts))[i]
                ev.append((base + 59_000, "obs", mk(base + 59_000, ltp=_tick(c), volume=cum, oi=oi)))
        notes.append(f"{iid}: {n} DhanHQ 1-minute candles")
    return ev, notes


def morning_prefix(data_dir: Path, live: Path, day: date, env_path: Path, stats: dict | None = None,
                   now_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                   post: Callable[..., tuple[int, bytes]] = dc._default_post,
                   sleep: Callable[[float], None] = time.sleep) -> Iterator[tuple[int, str, Any]]:
    """Events from 09:15 up to the live session's first tick (see the module note)."""
    st = stats if stats is not None else {}
    info: dict[str, Any] = {"earlier_sessions": [], "dhan": [], "from_ms": None, "until_ms": None}
    st["backfill"] = info
    live_first = first_ts(live) or now_ms()
    yield now_ms(), "catchup", True
    evs: list[tuple[int, str, Any]] = []
    rec_first = live_first
    for d in earlier_sessions(data_dir, live, day):
        try:
            uni, ev = _session_events(d, live_first)
        except (OSError, ValueError, KeyError) as e:
            info["earlier_sessions"].append(f"{d.name}: unreadable ({type(e).__name__})")
            continue
        if ev:
            yield now_ms(), "universe", uni
            evs.extend(ev)
            rec_first = min(rec_first, min(t for t, _, _ in ev))
            info["earlier_sessions"].append(f"{d.name}: {len(ev)} index/futures ticks and chains")
    open_ms = _open_ms(day)
    if rec_first - open_ms > 90_000 and now_ms() > open_ms:
        uni_path = Path(live) / "universe.json"
        try:
            data = json.loads(uni_path.read_text(encoding="utf-8"))
            items = data["instruments"] if isinstance(data, dict) else data
            luni = {i["instrument_id"]: Instrument.from_dict(i) for i in items}
        except (OSError, ValueError, KeyError):
            luni = {}
        ev, notes = dhan_minutes(env_path, day, luni, rec_first, post=post, sleep=sleep)
        info["dhan"] = notes
        evs.extend(e for e in ev if e[0] >= open_ms)
    evs.sort(key=lambda e: e[0])
    if evs:
        info["from_ms"], info["until_ms"] = evs[0][0], evs[-1][0]
    for e in evs:
        yield e
