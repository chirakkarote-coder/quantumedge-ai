"""Replayable full days (09:15–15:30, NIFTY + BANK NIFTY) for days with no DhanHQ recording.

Used when there is no recorded DhanHQ session for a day: the app still shows the LAST MARKET DAY (or any
past day) from real DhanHQ data instead of a simulated day. For each index the day takes, best first:
  1. the history day built from DhanHQ option history (sessions/<day>_HIST_<U>: index, futures, ATM±n
     option candles with MODELLED bid/ask), or
  2. the local rolling 1-minute index history (data/csv/history/rolling/<U>_1min.csv): index prices only.
Both indices are merged into one folder, sessions/<day>_DAY. Nothing is invented; the only assumption
is the path inside each minute (open, low/high, high/low, close), the same one the history-day builder uses.
Building needs no DhanHQ token (it only reads what is already on disk).
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .history_session import INDEX_SID, TICK, _tick

UNDERLYINGS = ("NIFTY", "BANKNIFTY")
SUFFIX = "_DAY"
BUILT_SUFFIXES = ("_DAY", "_INDEX")      # app-built days: not recordings, not exported, not backtested
BUILDER = 2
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


def hist_days(data_dir: Path) -> dict[str, dict[str, Path]]:
    """{day: {underlying: sessions/<day>_HIST_<U>}} for option-history days already built."""
    root = Path(data_dir) / "sessions"
    out: dict[str, dict[str, Path]] = {}
    if root.is_dir():
        for d in root.iterdir():
            if d.is_dir() and "_HIST_" in d.name and (d / "universe.json").exists():
                day, u = d.name.split("_HIST_", 1)
                if u in UNDERLYINGS:
                    out.setdefault(day, {})[u] = d
    return out


def available_days(data_dir: Path, min_bars: int = 300) -> list[dict[str, Any]]:
    """Days with near-complete 1-minute history (or an option-history day) for at least one index, newest first."""
    per = {u: _day_counts(rolling_path(data_dir, u)) for u in UNDERLYINGS}
    hd = hist_days(data_dir)
    days = sorted({d for c in per.values() for d, n in c.items() if n >= min_bars} | set(hd), reverse=True)
    return [{"day": d, "bars": {u: per[u].get(d, 0) for u in UNDERLYINGS},
             "options": sorted(hd.get(d, {}))} for d in days]


def last_day(data_dir: Path) -> str | None:
    days = available_days(data_dir)
    return days[0]["day"] if days else None


def _index_obs(p: Path, u: str, day: str) -> list[dict[str, Any]]:
    obs: list[dict[str, Any]] = []
    if not p.exists():
        return obs
    with open(p, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if not r["time_ist"].startswith(day):
                continue
            try:
                o, h, lo, c = (float(r[k]) for k in ("open", "high", "low", "close"))
                base = int(r["epoch_s"]) * 1000
            except (TypeError, ValueError):
                continue
            mid = (lo, h) if c >= o else (h, lo)
            for off, px in ((1000, o), (20_000, mid[0]), (40_000, mid[1]), (59_000, c)):
                obs.append({"instrument_id": f"NSE_IDX_{u}", "exchange_ms": base + off, "receive_ms": base + off,
                            "process_ms": base + off, "ltp": _tick(px), "provenance": "REAL"})
    return obs


def build_day(data_dir: Path, day: str) -> Path:
    """Write (or reuse) sessions/<day>_DAY for both indices. Raises ValueError when there is no data for the day."""
    from ..p01_acquisition.recorder_source import iter_jsonl
    date.fromisoformat(day)
    sdir = Path(data_dir) / "sessions" / f"{day}{SUFFIX}"
    srcs = {u: rolling_path(data_dir, u) for u in UNDERLYINGS}
    hist = hist_days(data_dir).get(day, {})
    stamp = {u: (srcs[u].stat().st_mtime if srcs[u].exists() else None) for u in UNDERLYINGS}
    stamp.update({f"hist_{u}": (d / "manifest.json").stat().st_mtime for u, d in hist.items() if (d / "manifest.json").exists()})
    man_p = sdir / "manifest.json"
    if man_p.exists():
        try:
            m = json.loads(man_p.read_text(encoding="utf-8"))
            if m.get("builder") == BUILDER and m.get("source_mtime") == stamp:
                return sdir
        except ValueError:
            pass
    obs: list[dict[str, Any]] = []
    chains: list[dict[str, Any]] = []
    insts: dict[str, dict[str, Any]] = {}
    used: dict[str, str] = {}
    for u in UNDERLYINGS:
        if u in hist:
            d = hist[u]
            uni = json.loads((d / "universe.json").read_text(encoding="utf-8"))
            for i in (uni["instruments"] if isinstance(uni, dict) else uni):
                insts[i["instrument_id"]] = i
            obs.extend(r for r in iter_jsonl(d / "observations.jsonl") if r.get("instrument_id"))
            chains.extend(iter_jsonl(d / "chain_snapshots.jsonl"))
            used[u] = "OPTION_HISTORY"
            continue
        o = _index_obs(srcs[u], u, day)
        if o:
            obs.extend(o)
            insts[f"NSE_IDX_{u}"] = {"instrument_id": f"NSE_IDX_{u}", "security_id": INDEX_SID[u], "segment": "IDX_I",
                                     "underlying": u, "kind": "IDX", "lot_size": 1, "tick_size": TICK}
            used[u] = "INDEX_ONLY"
    if not obs:
        raise ValueError(f"no DhanHQ history for {day} on disk (index file or history day)")
    obs.sort(key=lambda r: (r["receive_ms"], r["instrument_id"]))
    for i, r in enumerate(obs, 1):
        r["seq"] = i
    chains.sort(key=lambda r: r.get("captured_ms") or 0)
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "universe.json").write_text(json.dumps({"instruments": list(insts.values())}), encoding="utf-8")
    with open(sdir / "observations.jsonl", "w", encoding="utf-8") as fh:
        for r in obs:
            fh.write(json.dumps(r) + "\n")
    with open(sdir / "chain_snapshots.jsonl", "w", encoding="utf-8") as fh:
        for r in chains:
            fh.write(json.dumps(r) + "\n")
    with_opts = "OPTION_HISTORY" in used.values()
    notes = ["Built from DhanHQ history already on disk; no recording exists for this day."]
    for u, how in used.items():
        notes.append(f"{u}: " + ("DhanHQ history day: index, futures and option 1-minute candles; option bid/ask MODELLED."
                                 if how == "OPTION_HISTORY" else
                                 "index 1-minute candles only: no options, futures or depth, so no paper trade on it."))
    notes.append("Index path inside each minute assumed O, low/high, high/low, C.")
    man = {"trading_date": day, "simulated": False, "closed": True,
           "source": "DHANHQ_HISTORY_DAY" if with_opts else "DHANHQ_HISTORY_INDEX",
           "modelled_spreads": with_opts, "underlyings": sorted(used), "content": used, "builder": BUILDER,
           "source_mtime": stamp,
           "counts": {"observations": len(obs), "chain_snapshots": len(chains), "instruments": len(insts)},
           "created": datetime.now().isoformat(timespec="seconds"), "notes": notes}
    man_p.write_text(json.dumps(man, indent=2), encoding="utf-8")
    return sdir


build_index_day = build_day
