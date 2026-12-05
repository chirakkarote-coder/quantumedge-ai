"""Last available real option chain per index, for display when the running session has none.

When a past day is replayed from DhanHQ minute history (index candles only) or the app has just
started, the session holds no option chain. Rather than leave the option panels blank, the API
shows the most recent REAL chain it can find, stamped with its time and source:

1. a chain seen in an earlier run of the app (saved to data/last_chain/<INDEX>.json whenever a
   real chain passes through the engine),
2. the last chain snapshot of the newest recorded DhanHQ session (data/sessions/*),
3. a fresh call to the DhanHQ option chain API (needs the token in .env; outside market hours it
   returns the last traded values), at most once every REFRESH_S per index, in the background.

Synthetic (simulated) chains are never saved or shown here. Display only: nothing in this module
feeds the regime, strategy or risk engines.
"""
from __future__ import annotations

import csv
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

IST = timezone(timedelta(hours=5, minutes=30))
UNDERLYING_IDS = {"NIFTY": "13", "BANKNIFTY": "25"}
BASE = "https://api.dhan.co/v2"
SAVE_EVERY_MS = 30_000      # save a live chain at most every 30 s per index
REFRESH_S = 300             # DhanHQ refresh at most every 5 minutes per index (1 minute in market hours)
REFRESH_OPEN_S = 60
TAIL_BYTES = 6_000_000      # read at most the last 6 MB of a session's chain file


def _stamp(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%d %b %Y %H:%M:%S IST") if ms else "—"


def _tail_lines(path: Path) -> list[str]:
    import gzip
    if path.suffix == ".gz":
        try:
            from collections import deque
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return list(deque(f, maxlen=400))
        except OSError:
            return []
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - TAIL_BYTES))
        data = f.read().decode("utf-8", "replace")
    lines = data.splitlines()
    return lines[1:] if size > TAIL_BYTES else lines


class LastChains:
    def __init__(self, data_dir: Path, env_path: Path, analytics: Callable[[Any, int], dict],
                 post: Callable[..., tuple[int, bytes]] | None = None, clock: Callable[[], float] = time.time,
                 market_open: Callable[[], bool] | None = None, sleep: Callable[[float], None] = time.sleep,
                 background: bool = True) -> None:
        self.dir = Path(data_dir) / "last_chain"
        self.data_dir, self.env_path = Path(data_dir), Path(env_path)
        self.analytics, self.post, self.clock = analytics, post, clock
        self.market_open = market_open or (lambda: False)
        self.sleep, self.background = sleep, background
        self.lock = threading.Lock()
        self.mem: dict[str, dict] = {}
        self.saved_ms: dict[str, int] = {}
        self.fetching: set[str] = set()
        self.tried: dict[str, float] = {}
        self.last_error: dict[str, str] = {}
        self.miss: dict[str, float] = {}
        from .iv_history import IvHistory
        self.iv = IvHistory(self.data_dir)

    # ------------------------------------------------------------------ saving from the engine
    def remember(self, snap: Any) -> None:
        """Called for every chain the engine processes; keeps the newest REAL one per index on disk."""
        prov = getattr(getattr(snap, "provenance", None), "value", "")
        if prov != "REAL" or not getattr(snap, "rows", None):
            return
        u = snap.underlying
        if snap.captured_ms - self.saved_ms.get(u, 0) < SAVE_EVERY_MS:
            return
        self.saved_ms[u] = snap.captured_ms
        view = self.analytics(snap, snap.captured_ms)
        self._store(u, view, snap.captured_ms, "DhanHQ option chain (recorded by this app)")

    def _store(self, u: str, view: dict, ts_ms: int, source: str) -> None:
        rec = {"underlying": u, "as_of_ms": ts_ms, "source": source, "view": view}
        self.iv.record(u, ts_ms, view.get("atm_iv"), view.get("expiry", ""), source)
        with self.lock:
            cur = self.mem.get(u)
            if cur and cur["as_of_ms"] > ts_ms:
                return
            self.mem[u] = rec
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / f"{u}.json.tmp"
            tmp.write_text(json.dumps(rec), encoding="utf-8")
            tmp.replace(self.dir / f"{u}.json")
        except OSError:
            pass

    # ------------------------------------------------------------------ reading
    def _from_file(self, u: str) -> dict | None:
        p = self.dir / f"{u}.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except (OSError, ValueError):
            return None

    def backfill_iv(self) -> int:
        """Daily ATM IV from every recorded real session (last chain of each index per session)."""
        from ..p01_acquisition.recorder_source import load_manifest
        root = self.data_dir / "sessions"
        n = 0
        if not root.exists():
            return 0
        for sdir in sorted(d for d in root.iterdir() if d.is_dir()):
            try:
                if load_manifest(sdir).get("simulated"):
                    continue
            except (OSError, ValueError):
                continue
            for u in UNDERLYING_IDS:
                r = self._last_in_session(sdir, u)
                if r:
                    self.iv.record(u, r["as_of_ms"], r["view"].get("atm_iv"), r["view"].get("expiry", ""), r["source"])
                    n += 1
        return n

    def _from_sessions(self, u: str) -> dict | None:
        from ..p01_acquisition.recorder_source import chain_from_record, load_manifest
        root = self.data_dir / "sessions"
        if not root.exists():
            return None
        for sdir in sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)[:20]:
            try:
                if load_manifest(sdir).get("simulated"):
                    continue
            except (OSError, ValueError):
                continue
            r = self._last_in_session(sdir, u)
            if r:
                return r
        return None

    def _last_in_session(self, sdir: Path, u: str) -> dict | None:
        from ..p01_acquisition.recorder_source import chain_from_record
        for f in (sdir / "chain_snapshots.jsonl", sdir / "chain_snapshots.jsonl.gz"):
            if not f.exists():
                continue
            for line in reversed(_tail_lines(f)):
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("underlying") != u:
                    continue
                try:
                    snap = chain_from_record(rec)
                except (KeyError, ValueError, TypeError):
                    continue
                if not snap.rows:
                    continue
                return {"underlying": u, "as_of_ms": snap.captured_ms, "view": self.analytics(snap, snap.captured_ms),
                        "source": f"DhanHQ option chain recorded in session {sdir.name}"}
        return None

    def get(self, u: str, now_ms: int | None = None) -> dict | None:
        """Newest real chain for `u` from memory, disk or recordings; starts a DhanHQ refresh when due."""
        u = u.upper()
        with self.lock:
            rec = self.mem.get(u)
        if rec is None and self.clock() - self.miss.get(u, -1e9) > 120:
            cands = [x for x in (self._from_file(u), self._from_sessions(u)) if x]
            if not cands:
                self.miss[u] = self.clock()          # don't rescan the disk on every poll
            rec = max(cands, key=lambda x: x["as_of_ms"]) if cands else None
            if rec:
                with self.lock:
                    self.mem.setdefault(u, rec)
        self._maybe_refresh(u, rec)
        with self.lock:
            rec = self.mem.get(u, rec)
        if rec is None:
            return None
        now_ms = now_ms or int(self.clock() * 1000)
        view = dict(rec["view"])
        view.update(last_available=True, as_of_ms=rec["as_of_ms"], as_of=_stamp(rec["as_of_ms"]),
                    source=rec["source"], age_ms=int(self.clock() * 1000) - rec["as_of_ms"])
        return view

    def status(self, u: str) -> dict:
        return {"fetching": u in self.fetching, "error": self.last_error.get(u)}

    # ------------------------------------------------------------------ DhanHQ refresh
    def _maybe_refresh(self, u: str, rec: dict | None) -> None:
        if self.post is None or u not in UNDERLYING_IDS or u in self.fetching:
            return
        gap = REFRESH_OPEN_S if self.market_open() else REFRESH_S
        if self.clock() - self.tried.get(u, 0) < gap:
            return
        from ..api import dhan_credentials as dc
        vals = dc.read_env(self.env_path)
        if not vals.get("DHAN_CLIENT_ID") or not vals.get("DHAN_ACCESS_TOKEN"):
            self.last_error[u] = "No DhanHQ token in .env, so no fresh chain can be fetched."
            return
        self.tried[u] = self.clock()
        self.fetching.add(u)
        args = (u, vals["DHAN_CLIENT_ID"], vals["DHAN_ACCESS_TOKEN"])
        if self.background:
            threading.Thread(target=self._refresh, args=args, daemon=True).start()
        else:
            self._refresh(*args)

    def _call(self, path: str, body: dict, cid: str, tok: str) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}
        code, raw = self.post(BASE + path, json.dumps(body).encode(), headers, 15.0)
        if code != 200:
            raise RuntimeError(f"DhanHQ {path} returned HTTP {code}")
        return json.loads(raw or b"{}")

    def _refresh(self, u: str, cid: str, tok: str) -> None:
        from ..p01_acquisition.recorder_source import chain_from_record
        try:
            sid = int(UNDERLYING_IDS[u])
            exps = sorted(self._call("/optionchain/expirylist", {"UnderlyingScrip": sid, "UnderlyingSeg": "IDX_I"}, cid, tok).get("data") or [])
            if not exps:
                raise RuntimeError("DhanHQ returned no expiries")
            self.sleep(3.1)                      # DhanHQ allows one option-chain call every 3 seconds
            exp = exps[0]
            resp = self._call("/optionchain", {"UnderlyingScrip": sid, "UnderlyingSeg": "IDX_I", "Expiry": exp}, cid, tok)
            now = int(self.clock() * 1000)
            rec = {"snapshot_id": f"{u}_{exp}_{now}", "underlying": u, "expiry": exp, "captured_ms": now, "response": resp}
            snap = chain_from_record(rec)
            if not snap.rows:
                raise RuntimeError("DhanHQ returned an empty chain")
            self._store(u, self.analytics(snap, now), now, "DhanHQ option chain API (fetched by this app)")
            self._save_csv(u, snap)
            self.last_error.pop(u, None)
        except Exception as e:  # noqa: BLE001
            self.last_error[u] = f"{type(e).__name__}: {str(e)[:160]}"
        finally:
            self.fetching.discard(u)

    def _save_csv(self, u: str, snap: Any) -> None:
        """Every DhanHQ fetch is kept as CSV too (data/csv/option_chain/<date>_<INDEX>_option_chain.csv)."""
        d = datetime.fromtimestamp(snap.captured_ms / 1000, IST)
        path = self.data_dir / "csv" / "option_chain" / f"{d:%Y-%m-%d}_{u}_option_chain.csv"
        cols = ["captured_ist", "underlying", "expiry", "spot", "strike", "kind", "ltp", "bid", "ask", "oi", "volume",
                "iv", "delta", "gamma", "theta", "vega"]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            new = not path.exists()
            with open(path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(cols)
                for r in sorted(snap.rows, key=lambda r: (r.strike, r.kind)):
                    w.writerow([f"{d:%Y-%m-%d %H:%M:%S}", u, snap.expiry, snap.spot, r.strike, r.kind, r.ltp, r.bid, r.ask,
                                r.oi, r.volume, r.iv, r.delta, r.gamma, r.theta, r.vega])
        except OSError:
            pass
