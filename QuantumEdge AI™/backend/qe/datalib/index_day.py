"""Replayable days built from the local rolling DhanHQ index history (data/csv/history/rolling/<U>_1min.csv).

Used when there is no recorded DhanHQ session for a day: the app can still show the LAST MARKET DAY (or
any past day in the rolling file, about 2 years) from real DhanHQ 1-minute index candles instead of a
simulated day. These days hold index prices only (NIFTY and BANK NIFTY): no option chain, no futures,
no depth, so option, volume and OI panels say unavailable and no paper trade can be placed on them.
Nothing is invented; the only assumption is the path inside each minute (open, low/high, high/low, close),
the same one the history-day builder uses. Building needs no DhanHQ token.
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .history_session import INDEX_SID, TICK, _tick

UNDERLYINGS = ("NIFTY", "BANKNIFTY")
SUFFIX = "_INDEX"
BUILDER = 1
_DAYS: dict[tuple[str, float], dict[str, int]] = {}


def rolling_path(data_dir: Path, u: str) -> Path:
    return Path(data_dir) / "csv" / "history" / "rolling" / f"{u}_1min.csv"


def _day_counts(p: Path) -> dict[str, int]:
    """{YYYY-MM-DD: bars} for one rolling file (cached by modification time)."""
    if not p.exists():
        return {}
    key = (str(p), p.stat().st_mtime)
    if key not in _DAYS:
        out: dict[str, int] = {}
        with open(p, encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                d = line[:10]
                out[d] = out.get(d, 0) + 1
        _DAYS[key] = out
    return _DAYS[key]


def available_days(data_dir: Path, min_bars: int = 300) -> list[dict[str, Any]]:
    """Days with near-complete 1-minute history for at least one index, newest first."""
    per = {u: _day_counts(rolling_path(data_dir, u)) for u in UNDERLYINGS}
    days = sorted({d for c in per.values() for d, n in c.items() if n >= min_bars}, reverse=True)
    return [{"day": d, "bars": {u: per[u].get(d, 0) for u in UNDERLYINGS}} for d in days]


def last_day(data_dir: Path) -> str | None:
    days = available_days(data_dir)
    return days[0]["day"] if days else None


def build_index_day(data_dir: Path, day: str) -> Path:
    """Write (or reuse) sessions/<day>_INDEX from the rolling files. Raises ValueError when the day is absent."""
    date.fromisoformat(day)
    name = f"{day}{SUFFIX}"
    sdir = Path(data_dir) / "sessions" / name
    srcs = {u: rolling_path(data_dir, u) for u in UNDERLYINGS}
    stamp = {u: (p.stat().st_mtime if p.exists() else None) for u, p in srcs.items()}
    man_p = sdir / "manifest.json"
    if man_p.exists():
        try:
            m = json.loads(man_p.read_text(encoding="utf-8"))
            if m.get("builder") == BUILDER and m.get("source_mtime") == stamp:
                return sdir
        except ValueError:
            pass
    obs: list[dict[str, Any]] = []
    insts: list[dict[str, Any]] = []
    bars: dict[str, int] = {}
    for u, p in srcs.items():
        if not p.exists():
            continue
        n = 0
        with open(p, encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if not r["time_ist"].startswith(day):
                    continue
                try:
                    o, h, lo, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                    base = int(r["epoch_s"]) * 1000
                except (TypeError, ValueError):
                    continue
                n += 1
                mid = (lo, h) if c >= o else (h, lo)
                for off, px in ((1000, o), (20_000, mid[0]), (40_000, mid[1]), (59_000, c)):
                    obs.append({"instrument_id": f"NSE_IDX_{u}", "exchange_ms": base + off, "receive_ms": base + off,
                                "process_ms": base + off, "ltp": _tick(px), "provenance": "REAL"})
        if n:
            bars[u] = n
            insts.append({"instrument_id": f"NSE_IDX_{u}", "security_id": INDEX_SID[u], "segment": "IDX_I",
                          "underlying": u, "kind": "IDX", "lot_size": 1, "tick_size": TICK})
    if not obs:
        raise ValueError(f"no 1-minute index history for {day} in {srcs['NIFTY'].parent}")
    obs.sort(key=lambda r: (r["receive_ms"], r["instrument_id"]))
    for i, r in enumerate(obs, 1):
        r["seq"] = i
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "universe.json").write_text(json.dumps({"instruments": insts}), encoding="utf-8")
    with open(sdir / "observations.jsonl", "w", encoding="utf-8") as fh:
        for r in obs:
            fh.write(json.dumps(r) + "\n")
    (sdir / "chain_snapshots.jsonl").write_text("", encoding="utf-8")
    man = {"trading_date": day, "simulated": False, "closed": True, "source": "DHANHQ_HISTORY_INDEX",
           "underlyings": sorted(bars), "builder": BUILDER, "source_mtime": stamp, "bars": bars,
           "counts": {"observations": len(obs), "chain_snapshots": 0, "instruments": len(insts)},
           "created": datetime.now().isoformat(timespec="seconds"),
           "notes": ["Index prices: DhanHQ 1-minute candles from the local rolling history file.",
                     "Index path inside each minute assumed O, low/high, high/low, C.",
                     "No option chain, futures or depth for this day: those panels show unavailable and "
                     "no paper trade can be placed."]}
    man_p.write_text(json.dumps(man, indent=2), encoding="utf-8")
    return sdir
