"""CSV copies of recorded DhanHQ sessions, with plain names, for later use and backtests.

The recorder keeps its own files (JSONL, gzipped on close); those stay the source for
replay. This module writes a readable copy of each closed session to

  <data>/csv/sessions/<session>/
    <date>_<INDEX>_ticks.csv            every tick of the index, its futures and options
    <date>_<INDEX>_1min.csv             1-minute OHLC per instrument, built from those ticks
    <date>_<INDEX>_option_chain.csv     every option chain snapshot, one row per strike and side
    <date>_market_board_ticks.csv       stocks, ETFs, MCX and the monthly option boards
    <date>_market_board_1min.csv        1-minute OHLC for those
    <date>_depth20.csv                  20-level depth (one row per side per update)
    README.txt                          what each file holds and where it came from

Simulated sessions get a SIMULATED_ prefix on the folder and every file, so synthetic
data can never be mistaken for DhanHQ data. Nothing here changes the recorded files.
"""
from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ..p01_acquisition.recorder_source import chain_from_record, iter_jsonl, load_manifest, load_universe
from .market_hours import IST

VERSION = "csv-1.0.0"
TICK_COLS = ["time_ist", "receive_ms", "exchange_ms", "instrument", "segment", "security_id", "kind", "expiry",
             "strike", "ltp", "bid", "ask", "bid_qty", "ask_qty", "volume", "oi", "prev_close", "prev_oi"]
BOARD_COLS = ["group", "underlying"] + TICK_COLS
OHLC_COLS = ["minute_ist", "instrument", "segment", "security_id", "kind", "expiry", "strike", "open", "high", "low",
             "close", "ticks", "volume", "oi"]
CHAIN_COLS = ["time_ist", "captured_ms", "underlying", "expiry", "spot", "strike", "type", "ltp", "bid", "ask", "bid_qty",
              "ask_qty", "oi", "volume", "iv", "delta", "gamma", "theta", "vega", "security_id"]
DEPTH_COLS = ["time_ist", "receive_ms", "instrument", "segment", "security_id", "side"] + [
    f"L{i}_{k}" for i in range(1, 21) for k in ("price", "qty", "orders")]


def ist(ms: int | None, minute: bool = False) -> str:
    if ms is None:
        return ""
    t = datetime.fromtimestamp(ms / 1000, IST)
    return t.strftime("%Y-%m-%d %H:%M") if minute else t.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def csv_root(data_dir: Path) -> Path:
    return Path(data_dir) / "csv"


def out_dir(data_dir: Path, session_dir: Path) -> Path:
    sim = bool(load_manifest(session_dir).get("simulated"))
    return csv_root(data_dir) / "sessions" / (("SIMULATED_" if sim else "") + Path(session_dir).name)


def _source_sig(session_dir: Path) -> dict[str, int]:
    sig = {}
    for p in sorted(Path(session_dir).iterdir()):
        if p.suffix in (".jsonl", ".gz", ".json") and p.is_file():
            sig[p.name] = p.stat().st_size
    return sig


def is_exported(data_dir: Path, session_dir: Path) -> bool:
    try:
        m = json.loads((out_dir(data_dir, session_dir) / "export.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return m.get("version") == VERSION and m.get("source") == _source_sig(session_dir)


class _Writers:
    def __init__(self, folder: Path, prefix: str) -> None:
        self.folder, self.prefix = folder, prefix
        self.files: dict[str, Any] = {}
        self.w: dict[str, csv.writer] = {}
        self.rows: dict[str, int] = {}

    def row(self, name: str, cols: list[str], values: list[Any]) -> None:
        if name not in self.w:
            fh = open(self.folder / f"{self.prefix}{name}", "w", newline="", encoding="utf-8")
            self.files[name], self.w[name], self.rows[name] = fh, csv.writer(fh), 0
            self.w[name].writerow(cols)
        self.w[name].writerow(["" if v is None else v for v in values])
        self.rows[name] += 1

    def close(self) -> None:
        for fh in self.files.values():
            fh.close()


def _safe(s: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(s)).strip("_") or "UNKNOWN"


def export_session(data_dir: Path, session_dir: Path) -> dict[str, Any]:
    """Write the CSV copy of one session. Overwrites an older copy of the same session."""
    sdir = Path(session_dir)
    man = load_manifest(sdir)
    sim = bool(man.get("simulated"))
    day = man.get("trading_date") or sdir.name[:10]
    folder = out_dir(data_dir, sdir)
    tmp = folder.with_name(folder.name + ".partial")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    prefix = ("SIMULATED_" if sim else "") + f"{day}_"
    W = _Writers(tmp, prefix)
    try:
        uni = load_universe(sdir) if (sdir / "universe.json").exists() else {}
    except (OSError, ValueError, KeyError):
        uni = {}
    try:
        seg = json.loads((sdir / "extra_segments.json").read_text(encoding="utf-8")).get("contracts", {})
    except (OSError, ValueError):
        seg = {}
    by_sid = {(i.segment, str(i.security_id)): i for i in uni.values()}
    bars: dict[tuple[str, str], dict[str, list]] = {}       # (file, instrument) -> minute -> bar
    meta: dict[tuple[str, str], list] = {}
    try:
        for r in iter_jsonl(sdir / "observations.jsonl"):
            ms = r.get("exchange_ms") or r.get("receive_ms")
            iid = r.get("instrument_id")
            inst = uni.get(iid) if iid else by_sid.get((r.get("segment"), str(r.get("security_id"))))
            if inst is not None:
                name, und = inst.instrument_id, _safe(inst.underlying)
                base = [ist(ms), r.get("receive_ms"), r.get("exchange_ms"), name, inst.segment, inst.security_id,
                        inst.kind, inst.expiry, inst.strike]
                tick_file, bar_file, cols = f"{und}_ticks.csv", f"{und}_1min.csv", TICK_COLS
                lead: list[Any] = []
            else:
                c = seg.get(f"{r.get('segment')}:{r.get('security_id')}") or {}
                name = c.get("symbol") or (f"{c['underlying']} {c.get('expiry', '')} {c.get('strike', '')} {c.get('kind', '')}".strip()
                                           if c.get("underlying") else f"{r.get('segment')}:{r.get('security_id')}")
                base = [ist(ms), r.get("receive_ms"), r.get("exchange_ms"), name, r.get("segment"), r.get("security_id"),
                        c.get("kind"), c.get("expiry"), c.get("strike")]
                tick_file, bar_file, cols = "market_board_ticks.csv", "market_board_1min.csv", BOARD_COLS
                lead = [c.get("group", "UNLISTED"), c.get("underlying")]
            W.row(tick_file, cols, lead + base + [r.get(k) for k in ("ltp", "bid", "ask", "bid_qty", "ask_qty", "volume",
                                                                    "oi", "prev_close", "prev_oi")])
            ltp = r.get("ltp")
            if ltp is not None and ms:
                key = (bar_file, name)
                meta.setdefault(key, base[3:9])
                mins = bars.setdefault(key, {})
                m = ist(ms, minute=True)
                b = mins.get(m)
                if b is None:
                    mins[m] = [ltp, ltp, ltp, ltp, 1, r.get("volume"), r.get("oi")]
                else:
                    b[1], b[2], b[3], b[4] = max(b[1], ltp), min(b[2], ltp), ltp, b[4] + 1
                    if r.get("volume") is not None:
                        b[5] = r["volume"]
                    if r.get("oi") is not None:
                        b[6] = r["oi"]
        for (bar_file, name), mins in sorted(bars.items()):
            for m in sorted(mins):
                W.row(bar_file, OHLC_COLS, [m] + meta[(bar_file, name)] + mins[m])
        for r in iter_jsonl(sdir / "chain_snapshots.jsonl"):
            try:
                snap = chain_from_record(r, sim)
            except (KeyError, ValueError, TypeError):
                continue
            for row in sorted(snap.rows, key=lambda x: (x.strike, x.kind)):
                W.row(f"{_safe(snap.underlying)}_option_chain.csv", CHAIN_COLS,
                      [ist(snap.captured_ms), snap.captured_ms, snap.underlying, snap.expiry, snap.spot, row.strike,
                       row.kind, row.ltp, row.bid, row.ask, row.bid_qty, row.ask_qty, row.oi, row.volume, row.iv,
                       row.delta, row.gamma, row.theta, row.vega, row.security_id])
        for r in iter_jsonl(sdir / "depth20.jsonl"):
            lv = []
            for p_q_o in (r.get("levels") or [])[:20]:
                lv += list(p_q_o)[:3]
            lv += [None] * (60 - len(lv))
            W.row("depth20.csv", DEPTH_COLS, [ist(r.get("receive_ms")), r.get("receive_ms"), r.get("instrument_id"),
                                              r.get("segment"), r.get("security_id"), r.get("side")] + lv)
    finally:
        W.close()
    files = {f"{prefix}{k}": v for k, v in sorted(W.rows.items())}
    (tmp / "README.txt").write_text(_readme(sdir.name, day, sim, files), encoding="utf-8")
    info = {"version": VERSION, "session": sdir.name, "trading_date": day, "simulated": sim,
            "exported": datetime.now(IST).isoformat(timespec="seconds"), "files": files, "source": _source_sig(sdir)}
    (tmp / "export.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    shutil.rmtree(folder, ignore_errors=True)
    tmp.rename(folder)
    return info


def _readme(session: str, day: str, sim: bool, files: dict[str, int]) -> str:
    lines = [f"QuantumEdge AI - CSV copy of recorded session {session} (trading date {day})", "",
             ("SIMULATED DATA: this session was produced by the simulator, not DhanHQ. Do not use it as market evidence."
              if sim else "Source: DhanHQ live market feed and option chain API, captured by the QuantumEdge recorder."),
             "Times are IST. Prices in rupees. Empty cells mean the feed did not send that field.",
             "The recorder's own files in data/sessions stay the source for replay in the app.", "", "Files (rows):"]
    lines += [f"  {k}: {v:,}" for k, v in files.items()]
    return "\n".join(lines) + "\n"


def list_sessions(data_dir: Path) -> list[dict[str, Any]]:
    from ..p01_acquisition.live_source import is_recording
    root = Path(data_dir) / "sessions"
    out = []
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir(), reverse=True):
        if not d.is_dir() or not ((d / "universe.json").exists() or (d / "observations.jsonl").exists()
                                  or (d / "observations.jsonl.gz").exists()):
            continue
        m = load_manifest(d)
        rec = is_recording(d)
        info = None
        try:
            info = json.loads((out_dir(data_dir, d) / "export.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        out.append({"name": d.name, "trading_date": m.get("trading_date") or d.name[:10], "simulated": bool(m.get("simulated")), "source": m.get("source"),
                    "recording": rec, "counts": m.get("counts"), "replayable": (d / "universe.json").exists(),
                    "csv": None if not info else {"folder": str(out_dir(data_dir, d).relative_to(csv_root(data_dir))).replace("\\", "/"),
                                                  "files": info.get("files", {}), "exported": info.get("exported"),
                                                  "current": (not rec) and is_exported(data_dir, d)}})
    return out


def export_pending(data_dir: Path) -> list[str]:
    """Export every closed session that has no up-to-date CSV copy. Returns the sessions done."""
    from ..p01_acquisition.live_source import is_recording
    done = []
    root = Path(data_dir) / "sessions"
    if not root.is_dir():
        return done
    for d in sorted(root.iterdir()):
        if d.is_dir() and not d.name.endswith(("_DAY", "_INDEX")) and not is_recording(d) and any((d / f).exists() for f in ("observations.jsonl.gz", "observations.jsonl")):
            if not is_exported(data_dir, d):
                export_session(data_dir, d)
                done.append(d.name)
    return done


class Exporter:
    """Background CSV export: every few minutes, copies newly closed sessions to CSV."""

    def __init__(self, data_dir: Path, interval_s: float = 300.0) -> None:
        import threading
        self.data_dir, self.interval_s = Path(data_dir), interval_s
        self._stop = threading.Event()
        self._thread: Any = None
        self.lock = threading.Lock()
        self.busy: str | None = None
        self.last: dict[str, Any] = {}

    def run_once(self, only: str | None = None) -> list[str]:
        with self.lock:
            done = []
            try:
                if only:
                    d = Path(self.data_dir) / "sessions" / only
                    self.busy = only
                    export_session(self.data_dir, d)
                    done = [only]
                else:
                    self.busy = "pending sessions"
                    done = export_pending(self.data_dir)
                self.last = {"ts": datetime.now(IST).isoformat(timespec="seconds"), "exported": done, "error": None}
            except Exception as e:  # noqa: BLE001
                self.last = {"ts": datetime.now(IST).isoformat(timespec="seconds"), "exported": done,
                             "error": f"{type(e).__name__}: {e}"[:300]}
            finally:
                self.busy = None
            return done

    def _loop(self) -> None:
        self.run_once()
        while not self._stop.wait(self.interval_s):
            self.run_once()

    def start(self) -> None:
        import threading
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="csv-export", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        return {"running": bool(self._thread and self._thread.is_alive()), "busy": self.busy, "last": self.last,
                "interval_s": self.interval_s}
