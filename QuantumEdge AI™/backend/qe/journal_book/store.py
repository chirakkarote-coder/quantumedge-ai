"""Saved trade journal (Manoj, 8 Dec 2026): files under <data>/journal/, no database server.

The app keeps all its data as files in ../QuantumEdge-data (CSV and JSON), so the journal does the same:

  journal/trades/<day>/<trade_id>.json   full record of one closed paper trade (row + entry snapshot + 10 s marks)
  journal/trades.csv                     one flat row per trade (rebuilt on every save; open in Excel)
  journal/trade_signals.csv              one row per trade per signal at entry (attribution data set)
  journal/annotations.csv                Manoj's manual entries per trade (grade, setup tag, psychology, notes)
  journal/daily.csv                      Manoj's manual entries per day (sleep, stress, focus, pre-market view)
  journal/screenshots/<trade_id>/<kind>.<ext>   uploaded screenshots

Only trades on REAL or recorded/history data are saved; simulated (synthetic) sessions are never written.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

TRADE_COLS = ["trade_id", "status", "source", "day", "session", "underlying", "strategy_id", "engine_id", "strategy_name", "option_kind",
              "direction", "legs", "qty", "entry_ist", "exit_ist", "held_min", "entry_value", "exit_value", "initial_stop",
              "final_stop", "target", "R", "risk_rupees", "last_value", "open_pnl", "gross_pnl", "costs", "net_pnl", "r_multiple", "mfe", "mae",
              "exit_reason", "regime_code", "regime_family", "score", "entry_slippage", "entry_delay_s", "exit_delay_s",
              "ratchet_steps", "provenance", "validation", "saved_at"]
GRADES = ["A+", "A", "B", "C", "D", "F"]
ANNOT_COLS = ["trade_id", "grade", "setup_tag", "emotional_state", "confidence", "followed_plan", "revenge", "fomo",
              "impulsive", "rule_violation", "scale_in", "scale_out", "hedge", "mistakes", "lesson", "notes", "updated"]
DAILY_COLS = ["date", "sleep", "stress", "focus", "premarket_forecast", "actual_open", "global_cues", "notes", "updated"]
YESNO = {"followed_plan", "revenge", "fomo", "impulsive", "rule_violation", "scale_in", "scale_out", "hedge"}
SHOT_KINDS = ["entry_chart", "exit_chart", "option_chain", "regime", "forecast", "other"]
MAX_SHOT_BYTES = 8 * 1024 * 1024
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def _safe(s: str) -> str:
    return _SAFE.sub("_", str(s))[:80]


class JournalStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.lock = threading.RLock()
        self._cache: tuple[float, int, list[dict]] | None = None

    # ------------------------------------------------------------------ trades
    def save_trade(self, row: dict[str, Any], source: str, session: str | None, day: str, run_key: str | None = None) -> Path:
        """Write (or overwrite) one trade. Called on entry, while open and on close, so the file always holds the
        newest state; run_key tells which app run owned it (an OPEN trade of an older run was cut off by a restart)."""
        rec = {**row, "source": source, "session": session, "day": day, "run_key": run_key,
               "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        d = self.root / "trades" / _safe(day)
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{_safe(row['trade_id'])}.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rec, default=str), encoding="utf-8")
            tmp.replace(path)
            self._cache = None
            self._write_csvs()
        return path

    def trades(self) -> list[dict[str, Any]]:
        base = self.root / "trades"
        if not base.is_dir():
            return []
        with self.lock:
            files = sorted(base.glob("*/*.json"))
            stamp = max((f.stat().st_mtime for f in files), default=0.0)
            if self._cache and self._cache[0] == stamp and self._cache[1] == len(files):
                return self._cache[2]
            out = []
            for f in files:
                try:
                    out.append(json.loads(f.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
            out.sort(key=lambda r: r.get("entry_ms") or 0)
            self._cache = (stamp, len(files), out)
            return out

    # ------------------------------------------------------------------ decisions (9 Dec 2026)
    def append_event(self, day: str, rec: dict[str, Any]) -> None:
        """One selection or decision record per line: <journal>/decisions/<day>.jsonl (append only)."""
        d = self.root / "decisions"
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            with (d / f"{_safe(day)}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, default=str) + "\n")

    def events(self, day: str) -> list[dict[str, Any]]:
        f = self.root / "decisions" / f"{_safe(day)}.jsonl"
        if not f.exists():
            return []
        out = []
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def event_days(self) -> list[str]:
        d = self.root / "decisions"
        return sorted((f.stem for f in d.glob("*.jsonl")), reverse=True) if d.is_dir() else []

    def trade(self, trade_id: str) -> dict[str, Any] | None:
        return next((t for t in self.trades() if t.get("trade_id") == trade_id), None)

    def _write_csvs(self) -> None:
        rows = self.trades()
        self.root.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        w = csv.DictWriter(buf, TRADE_COLS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            risk = (r.get("R") or 0) * (r.get("qty") or 0)
            w.writerow({**r, "legs": " / ".join(r.get("legs") or []), "ratchet_steps": len(r.get("ratchet_steps") or []),
                        "r_multiple": round(r["net_pnl"] / risk, 3) if r.get("net_pnl") is not None and risk > 0 else ""})
        (self.root / "trades.csv").write_text(buf.getvalue(), encoding="utf-8")
        buf = io.StringIO()
        w2 = csv.writer(buf)
        w2.writerow(["trade_id", "day", "group", "signal", "value"])
        for r in rows:
            s = r.get("entry_snapshot") or {}
            for grp, src in (("sub_score", (s.get("strategy") or {}).get("sub_scores") or {}),
                             ("feature_evidence", s.get("features") or {}), ("family_F", s.get("families") or {}),
                             ("market", {k: v for k, v in (s.get("market") or {}).items() if isinstance(v, (int, float))})):
                for k, v in src.items():
                    w2.writerow([r.get("trade_id"), r.get("day"), grp, k, "" if v is None else v])
            if (s.get("strategy") or {}).get("score") is not None:
                w2.writerow([r.get("trade_id"), r.get("day"), "strategy", "score", s["strategy"]["score"]])
            for eng, o in (s.get("oracle") or {}).items():
                w2.writerow([r.get("trade_id"), r.get("day"), "oracle", f"{eng}_confidence", o.get("confidence")])
        (self.root / "trade_signals.csv").write_text(buf.getvalue(), encoding="utf-8")

    # ------------------------------------------------------------------ manual entries
    def _read(self, name: str, key: str) -> dict[str, dict[str, str]]:
        p = self.root / name
        if not p.exists():
            return {}
        with open(p, encoding="utf-8", newline="") as fh:
            return {r[key]: r for r in csv.DictReader(fh) if r.get(key)}

    def _write(self, name: str, cols: list[str], rows: dict[str, dict]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        p = self.root / name
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, cols, extrasaction="ignore")
            w.writeheader()
            for k in sorted(rows):
                w.writerow(rows[k])
        tmp.replace(p)

    def annotations(self) -> dict[str, dict[str, str]]:
        with self.lock:
            return self._read("annotations.csv", "trade_id")

    def annotate(self, trade_id: str, fields: dict[str, Any]) -> dict[str, str]:
        clean = clean_annotation(fields)
        with self.lock:
            rows = self._read("annotations.csv", "trade_id")
            cur = rows.get(trade_id, {"trade_id": trade_id})
            cur.update(clean)
            cur["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            rows[trade_id] = cur
            self._write("annotations.csv", ANNOT_COLS, rows)
            return cur

    def daily(self) -> dict[str, dict[str, str]]:
        with self.lock:
            return self._read("daily.csv", "date")

    def set_daily(self, day: str, fields: dict[str, Any]) -> dict[str, str]:
        clean = clean_daily(fields)
        with self.lock:
            rows = self._read("daily.csv", "date")
            cur = rows.get(day, {"date": day})
            cur.update(clean)
            cur["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
            rows[day] = cur
            self._write("daily.csv", DAILY_COLS, rows)
            return cur

    # ------------------------------------------------------------------ screenshots
    def shots(self, trade_id: str) -> list[dict[str, Any]]:
        d = self.root / "screenshots" / _safe(trade_id)
        if not d.is_dir():
            return []
        return [{"kind": f.stem, "file": f.name, "bytes": f.stat().st_size,
                 "saved": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.stat().st_mtime))}
                for f in sorted(d.iterdir()) if f.is_file()]

    def save_shot(self, trade_id: str, kind: str, data_url: str) -> dict[str, Any]:
        if kind not in SHOT_KINDS:
            raise ValueError(f"kind must be one of {SHOT_KINDS}")
        m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", data_url or "", re.S)
        if not m:
            raise ValueError("send a PNG, JPEG or WEBP image")
        raw = base64.b64decode(m.group(2), validate=False)
        if len(raw) > MAX_SHOT_BYTES:
            raise ValueError("image is larger than 8 MB")
        ext = "jpg" if m.group(1) == "jpeg" else m.group(1)
        d = self.root / "screenshots" / _safe(trade_id)
        with self.lock:
            d.mkdir(parents=True, exist_ok=True)
            for old in d.glob(f"{kind}.*"):
                old.unlink()
            (d / f"{kind}.{ext}").write_bytes(raw)
        return {"kind": kind, "file": f"{kind}.{ext}", "bytes": len(raw)}

    def shot_path(self, trade_id: str, file: str) -> Path | None:
        p = self.root / "screenshots" / _safe(trade_id) / _safe(file)
        return p if p.is_file() else None


def _yn(v: Any) -> str:
    if v in (True, "Y", "y", "yes", "Yes", "YES", "true", 1, "1"):
        return "Y"
    if v in (False, "N", "n", "no", "No", "NO", "false", 0, "0"):
        return "N"
    return ""


def _int_in(v: Any, lo: int, hi: int) -> str:
    try:
        x = int(float(v))
    except (TypeError, ValueError):
        return ""
    return str(x) if lo <= x <= hi else ""


def clean_annotation(f: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in f.items():
        if k not in ANNOT_COLS or k in ("trade_id", "updated"):
            continue
        if k in YESNO:
            out[k] = _yn(v)
        elif k == "grade":
            out[k] = v if v in GRADES else ""
        elif k == "confidence":
            out[k] = _int_in(v, 1, 10)
        else:
            out[k] = str(v or "")[:2000].replace("\r", " ")
    return out


def clean_daily(f: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in f.items():
        if k not in DAILY_COLS or k in ("date", "updated"):
            continue
        out[k] = _int_in(v, 1, 5) if k in ("sleep", "stress", "focus") else str(v or "")[:2000].replace("\r", " ")
    return out
