"""Every DhanHQ quote snapshot the app fetches is appended to a dated CSV, and the newest
saved snapshot is what the app shows when DhanHQ can't be reached (market closed, token
expired, no network): <data>/csv/quotes/<YYYY-MM-DD>_dhan_quotes.csv (market board) and
<YYYY-MM-DD>_dhan_index_ohlc.csv (index ticker).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path
from typing import Any

from .market_hours import IST

COLS = ["fetched_ist", "fetched_ms", "key", "segment", "security_id", "name", "group", "underlying", "kind", "expiry",
        "strike", "ltp", "open", "high", "low", "prev_close", "volume", "oi"]


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "csv" / "quotes"


def save_snapshot(data_dir: Path, latest: dict[str, dict], contracts: dict[str, dict], idx: dict[str, str],
                  fetched_ms: int, name: str = "dhan_quotes") -> Path:
    """latest: {"SEG:SID": {ltp, open, high, low, prev_close, volume, oi}}; idx: {index name: "IDX_I:SID"}."""
    names = {v: k for k, v in idx.items()}
    d = datetime.fromtimestamp(fetched_ms / 1000, IST)
    p = folder(data_dir) / f"{d.date().isoformat()}_{name}.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(COLS)
        for key, q in sorted(latest.items()):
            seg, _, sid = key.partition(":")
            c = contracts.get(key) or {}
            name = names.get(key) or c.get("symbol") or (
                f"{c['underlying']} {c.get('expiry', '')} {c.get('strike', '')} {c.get('kind', '')}".strip() if c.get("underlying") else key)
            group = "INDEX" if key in names else c.get("group", "")
            w.writerow([d.strftime("%Y-%m-%d %H:%M:%S"), fetched_ms, key, seg, sid, name, group,
                        c.get("underlying") or (names.get(key) or ""), c.get("kind") or ("IDX" if key in names else ""),
                        c.get("expiry") or "", "" if c.get("strike") is None else c.get("strike")] +
                       ["" if q.get(k) is None else q.get(k) for k in ("ltp", "open", "high", "low", "prev_close", "volume", "oi")])
    return p


def _num(v: str) -> float | None:
    try:
        return float(v) if v not in ("", None) else None
    except ValueError:
        return None


def load_last(data_dir: Path, name: str = "dhan_quotes") -> dict[str, Any] | None:
    """The newest complete snapshot on disk: {fetched_ms, file, latest, contracts, idx}."""
    files = sorted(folder(data_dir).glob(f"*_{name}.csv"))
    for p in reversed(files):
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        rows = list(csv.DictReader(io.StringIO(text)))
        if not rows:
            continue
        last_ms = max(int(r["fetched_ms"]) for r in rows if r.get("fetched_ms", "").isdigit())
        # one fetch writes the index/stock request and the option request a second apart: keep rows within 2 minutes
        snap = [r for r in rows if r.get("fetched_ms", "").isdigit() and last_ms - int(r["fetched_ms"]) <= 120_000]
        latest, contracts, idx = {}, {}, {}
        for r in snap:
            k = r["key"]
            latest[k] = {"ltp": _num(r["ltp"]), "open": _num(r["open"]), "high": _num(r["high"]), "low": _num(r["low"]),
                         "prev_close": _num(r["prev_close"]), "volume": _num(r["volume"]), "oi": _num(r["oi"]),
                         "t": int(r["fetched_ms"])}
            if r["group"] == "INDEX":
                idx[r["name"]] = k
            else:
                contracts[k] = {"seg": r["segment"], "sid": r["security_id"], "group": r["group"],
                                "underlying": r["underlying"], "kind": r["kind"], "expiry": r["expiry"] or None,
                                "strike": _num(r["strike"]), "symbol": r["name"] if r["kind"] in ("EQ", "FUT") else None}
        return {"fetched_ms": last_ms, "file": p.name, "latest": latest, "contracts": contracts, "idx": idx}
    return None
