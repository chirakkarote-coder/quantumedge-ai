"""FastAPI service: runs a session (simulated day or recorded DhanHQ session)
through the platform and serves the six dashboard workspaces (spec Section 11).

    uvicorn qe.api.main:app --port 8000

PAPER TRADING ONLY. There is no endpoint that places, modifies or routes an
order to a broker, and none can be added without failing the live-lock check.
"""
from __future__ import annotations

import json
import logging
from collections import deque
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from ..common.clock import ist_iso
from ..config import env, get_config
from ..p01_acquisition.recorder_source import iter_session, load_manifest, load_universe
from ..pipeline import Platform
from ..sim.synthetic import SCRIPTS, SimSession
from ..store.bus import EventBus
from ..store.db import EventStore
from ..context.service import ContextService
from ..context.dhan_quotes import DhanQuotes, _latest_master, index_ids
from ..board import board as board_mod
from ..board.board import Board
from ..board.rest_board import RestBoardService
from ..analytics.chain_history import ChainHistory
from ..datalib.last_chain import LastChains
from ..datalib import replay_calendar
from ..research import backtest as bt
from ..research import rules as user_rules
from ..p07_strategy.payoff import payoff_profile
from . import dhan_credentials, views

log = logging.getLogger("qe.api")
logging.basicConfig(level=os.environ.get("QE_LOG_LEVEL", "INFO"))

APP_ROOT = Path(__file__).resolve().parents[3]           # .../QuantumEdge AI™
FRONTEND_DIST = APP_ROOT / "frontend" / "dist"


def _data_dir() -> Path:
    """Where recorded sessions live: QE_DATA_DIR, else the first with a sessions folder of
    <app>/data, <app>/../QuantumEdge-data, <app>/../data, <app>/../recorder/data."""
    if env("QE_DATA_DIR"):
        return Path(env("QE_DATA_DIR"))
    from ..datalib import install_carry
    shared = install_carry.shared_data(APP_ROOT)
    prev = install_carry.previous_data(APP_ROOT) if install_carry.is_build_folder(APP_ROOT) else None
    for c in (APP_ROOT / "data", shared, *([prev] if prev else []), APP_ROOT.parent / "data", APP_ROOT.parent / "recorder" / "data"):
        if (c / "sessions").is_dir():
            return c
    # A zip build (QuantumEdge-AI-* folder) keeps its data beside the builds, so the next build finds it.
    return shared if install_carry.is_build_folder(APP_ROOT) else APP_ROOT / "data"


DATA_DIR = _data_dir()
os.environ.setdefault("QE_INTEL_STATE_DIR", str(DATA_DIR / "regime_intel"))   # warm start of the advisory regime engine
os.environ.setdefault("QE_USER_SETTINGS", str(DATA_DIR / "settings" / "user_settings.json"))  # paper capital etc. (9 Dec 2026)
get_config.cache_clear()


class RunRequest(BaseModel):
    mode: str = "simulate"          # simulate | replay | live
    script: str = "staircase"
    seed: int = 7
    session: str | None = None      # folder name under <data>/sessions for replay
    speed: float = 120.0            # x real time; 0 = as fast as possible
    paused: bool = False            # replay: start paused (play / step from the Replay controls)
    start_at_ms: int | None = None  # replay: run straight to this moment (as fast as possible), then pause or play


chain_history = ChainHistory()


class FeedRate:
    """Counts records the engine has taken in, for the data-rate counter (wall-clock rates)."""

    def __init__(self) -> None:
        self.total = 0
        self.by_kind: dict[str, int] = {}
        self.samples: deque = deque(maxlen=400)       # (wall_s, total) about every 0.5 s
        self.last_ts: int | None = None
        self.last_wall: float | None = None

    def add(self, kind: str, ts: int) -> None:
        self.total += 1
        self.by_kind[kind] = self.by_kind.get(kind, 0) + 1
        self.last_ts, now = ts, time.time()
        self.last_wall = now
        if not self.samples or now - self.samples[-1][0] >= 0.5:
            self.samples.append((now, self.total))

    def per_s(self, window_s: float) -> float | None:
        now = time.time()
        old = [x for x in self.samples if now - x[0] <= window_s]
        if not old:
            return 0.0 if self.samples else None
        t0, n0 = old[0]
        span = max(now - t0, 1.0)
        return round((self.total - n0) / span, 1)


_OH: dict[str, tuple[float, list]] = {}


def oracle_history(u: str) -> list:
    """Index 1-minute history days for the ORACLE validation model (rolling file, cached by modification time)."""
    from ..p06_oracle.validation import history_from_csv
    p = DATA_DIR / "csv" / "history" / "rolling" / f"{u}_1min.csv"
    mt = p.stat().st_mtime if p.exists() else 0.0
    if u not in _OH or _OH[u][0] != mt:
        _OH[u] = (mt, history_from_csv(p))
    return _OH[u][1]


class Runner:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.platform: Platform | None = None
        self.thread: threading.Thread | None = None
        self.start_lock = threading.RLock()      # one start at a time (autostart, supervisor and screen can overlap)
        self.stop_wait_s = 5.0
        self.stop_flag = threading.Event()       # belongs to one run: a new run gets a new one
        self.info: dict[str, Any] = {"state": "IDLE"}
        self.ctl: dict[str, Any] = {"paused": False, "speed": 0.0, "target_ms": None, "after_target": "pause", "epoch": 0}
        self.session_dir: Path | None = None     # recorder session behind the run (None when simulated)
        self.board: Board | None = None
        self.feed: dict[str, Any] = {}           # follow-mode counters (live_source.follow_session fills it)
        self.rate = FeedRate()
        self.bus = EventBus(env("REDIS_URL"))
        self.store = EventStore(env("DATABASE_URL"))
        if self.store.conn is not None:
            self.bus.subscribe(self.store)

    def start(self, req: RunRequest) -> dict[str, Any]:
        with self.start_lock:
            return self._start(req)

    def _start(self, req: RunRequest) -> dict[str, Any]:
        self.stop()
        self.stop_flag = threading.Event()
        cfg = get_config()
        self.bus.clear()
        sdir = None
        if req.mode == "simulate":
            if req.script not in SCRIPTS:
                raise HTTPException(400, f"unknown script; choose from {sorted(SCRIPTS)}")
            d = date.today()
            sim = SimSession(d, seed=req.seed, script=req.script)
            platform = Platform(cfg, sim.universe, d, bus=self.bus,
                                deterministic_seed=f"sim/{d}/{req.seed}/{req.script}", allow_synthetic=True)
            events = sim.events()
            label = f"Simulated day ({req.script}, seed {req.seed}) - SYNTHETIC data"
        elif req.mode == "replay":
            if not req.session:
                raise HTTPException(400, "session is required for replay")
            sdir = DATA_DIR / "sessions" / req.session
            if not sdir.is_dir():
                raise HTTPException(404, f"session not found: {sdir}")
            manifest = load_manifest(sdir)
            d = date.fromisoformat(manifest.get("trading_date") or req.session[:10])
            platform = Platform(cfg, load_universe(sdir), d, bus=self.bus,
                                deterministic_seed=f"replay/{req.session}",
                                allow_synthetic=bool(manifest.get("simulated")),
                                allow_modelled=bool(manifest.get("modelled_spreads")))
            from ..research.replay_analysis import ReplayAnalysis
            platform.study = ReplayAnalysis(cfg, platform.strategy, d.isoformat())   # complete trade analysis (research)
            events = iter_session(sdir)
            if not manifest.get("simulated") and "_HIST_" not in sdir.name and not sdir.name.endswith(("_DAY", "_INDEX")):
                events = _with_morning(events, d, load_universe(sdir))
            label = f"Replay of recorded session {req.session}" + (" (simulated)" if manifest.get("simulated") else "")
        elif req.mode == "live":
            # Follow the session the DhanHQ recorder is writing right now (real time).
            from ..p01_acquisition.live_source import follow_session, is_recording, latest_recording
            sdir = (DATA_DIR / "sessions" / req.session) if req.session else latest_recording(DATA_DIR, _today())
            if sdir is None or not sdir.is_dir() or not sdir.name.startswith(_today()) or not is_recording(sdir):
                raise HTTPException(409, f"No recording of today in progress in {DATA_DIR / 'sessions'}. "
                                         "Start run.bat option 2 (LIVE) first (it needs DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in .env).")
            if not (sdir / "universe.json").exists():
                raise HTTPException(409, "The recorder has not written universe.json yet; try again in a few seconds.")
            d = date.today()
            platform = Platform(cfg, load_universe(sdir), d, bus=self.bus, deterministic_seed=None,
                                allow_synthetic=bool(load_manifest(sdir).get("simulated")))
            self.feed = {}
            import itertools
            from ..p01_acquisition.morning import morning_prefix
            # From 09:15: DhanHQ minute candles before the first recording, then earlier recordings
            # of today, then the live session (catch-up mode: no strategy on old bars).
            events = itertools.chain(morning_prefix(DATA_DIR, sdir, d, ENV_FILE, stats=self.feed),
                                     follow_session(sdir, stop=self.stop_flag.is_set, stats=self.feed))
            label = f"LIVE: following DhanHQ recording {sdir.name}"
            req.speed = 0
        else:
            raise HTTPException(400, "mode must be simulate, replay or live")
        v = os.environ.get("QE_ENTRY_RECHECK") or dhan_credentials.read_env(ENV_FILE).get("QE_ENTRY_RECHECK") or "1"
        platform.entry_recheck = v.strip() != "0"           # 10-second entry re-check (QE_ENTRY_RECHECK=0 turns it off)
        platform.ofv.history = oracle_history
        if (env("QE_ORACLE_HEADS", "1") or "1") != "0":
            platform.heads.history = oracle_history     # 1M-60M heads (off with QE_ORACLE_HEADS=0)
        if req.mode == "live":
            platform.ofv.store_root = lambda u, _d=platform.session_date: DATA_DIR / "oracle" / _d.isoformat() / u
        _journal_hook(platform, req.mode, req.session, label,
                      bool(load_manifest(sdir).get("modelled_spreads")) if (sdir is not None and req.mode == "replay") else False,
                      bool(load_manifest(sdir).get("simulated")) if sdir is not None else req.mode == "simulate")
        if req.mode == "live":
            try:     # loss limits, losing streak and cooldown carry on across an app restart (22 Dec 2026)
                platform.risk.carry_over(journal_store.trades(), platform.session_date.isoformat())
            except Exception:  # noqa: BLE001
                log.exception("saved trades could not be read for the loss limits; they start from zero")
        chain_history.reset()
        self.session_dir = sdir
        self.board = Board(sdir) if sdir is not None else None
        if req.mode != "live":
            self.feed = {}
        self.rate = FeedRate()
        info = {"state": "RUNNING", "label": label, "mode": req.mode, "speed": req.speed, "started_wall": time.time()}
        # Replay controls (play / pause / speed / step / jump). Live follows real time and ignores them.
        self.ctl = {"paused": bool(req.paused) and req.mode != "live", "speed": req.speed, "target_ms": None,
                    "after_target": "pause", "epoch": 0}
        if req.start_at_ms and req.mode != "live":
            self.ctl.update(target_ms=int(req.start_at_ms), after_target="pause" if req.paused else "play", paused=False)
        return self._launch(platform, events, req.speed, info)

    def _launch(self, platform: Platform, events, speed: float, info: dict[str, Any]) -> dict[str, Any]:
        """Run the engine in its own thread. The thread keeps its own stop flag and info: an earlier engine that was
        too busy to stop in time still stops, and never touches the new run (23 Dec 2026: two engines ran at once)."""
        if self.stop_flag.is_set():
            self.stop_flag = threading.Event()
        self.platform, self.info = platform, info
        self.thread = threading.Thread(target=self._loop, args=(platform, events, speed, info, self.stop_flag), daemon=True)
        self.thread.start()
        return info

    def control(self, action: str, speed: float | None = None, target_ms: int | None = None) -> dict[str, Any]:
        """Replay controls: play, pause, speed, step / seek (run as fast as possible up to target_ms, then
        pause after a step, or carry on playing after a seek from play). Forward only: going back is a
        restart of the day (the caller handles that)."""
        c = self.ctl
        if action == "pause":
            c["paused"] = True
        elif action == "play":
            c["paused"] = False
        elif action == "speed":
            c["speed"] = max(0.0, float(speed or 0))
            self.info["speed"] = c["speed"]
        elif action in ("step", "seek"):
            if target_ms is None:
                raise ValueError("target time missing")
            c["after_target"] = "pause" if (action == "step" or c["paused"]) else "play"
            c["target_ms"] = int(target_ms)
            c["paused"] = False
        else:
            raise ValueError("action must be play, pause, speed, step or seek")
        c["epoch"] += 1
        return dict(c)

    def _wait_paused(self, info: dict[str, Any], stop: threading.Event) -> None:
        while self.ctl.get("paused") and not stop.is_set():
            info["paused"] = True
            time.sleep(0.05)
        info["paused"] = False

    def _loop(self, p: Platform, events, speed: float, info: dict[str, Any], stop: threading.Event) -> None:
        first_ts = wall0 = None
        epoch = self.ctl.get("epoch", 0)
        n = 0
        yielded = time.monotonic()
        try:
            for ts, kind, item in events:
                n += 1
                c = self.ctl
                tgt = c.get("target_ms")
                if tgt is not None and ts >= tgt:          # reached a step / jump target
                    c["target_ms"] = None
                    c["paused"] = c.get("after_target") == "pause"
                    c["epoch"] += 1
                if c.get("paused"):
                    self._wait_paused(info, stop)
                if c.get("epoch", 0) != epoch:             # speed changed, paused or jumped: re-anchor the clock
                    epoch, first_ts = c.get("epoch", 0), None
                speed = 0.0 if c.get("target_ms") is not None else float(c.get("speed", speed) or 0)
                if (p.catching_up or c.get("target_ms") is not None or speed <= 0) and time.monotonic() - yielded > 0.05:
                    # Catch-up, jumps and Max speed replay records as fast as they can. Python's lock is not fair:
                    # without a pause the replay re-takes it at once and page requests waiting for it never get a
                    # turn, so panels sit on "Loading" (catch-up 5 Dec; Max-speed replay 7 Dec). Pause at least
                    # 20 times a second so every waiting request gets the lock.
                    time.sleep(0.003)
                    yielded = time.monotonic()
                if stop.is_set():
                    break
                if kind == "catchup":           # live mode started mid-session: replaying the morning
                    with self.lock:
                        p.catching_up = bool(item)
                    info["catching_up"] = bool(item)
                    continue
                self.rate.add(kind, ts)
                if kind == "universe":          # live mode: recorder re-centred strikes
                    with self.lock:
                        for k, v in item.items():
                            p.universe.setdefault(k, v)
                    continue
                if speed > 0:
                    if first_ts is None:
                        first_ts, wall0 = ts, time.monotonic()
                    due = wall0 + (ts - first_ts) / 1000 / speed
                    # Sleep in short slices so pause, speed, step and stop take effect at once.
                    while not stop.is_set():
                        delay = due - time.monotonic()
                        if delay <= 0 or self.ctl.get("epoch", 0) != epoch:
                            break
                        time.sleep(min(delay, 0.2))
                    if self.ctl.get("paused"):
                        self._wait_paused(info, stop)
                    if self.ctl.get("epoch", 0) != epoch:
                        epoch, first_ts = self.ctl.get("epoch", 0), None
                with self.lock:
                    p.step(ts, kind, item)
                if kind == "chain":
                    chain_history.add(item)      # display-only history, after the pipeline has the snapshot
                    try:
                        last_chains.remember(item)   # newest REAL chain per index, for "last available" panels
                    except Exception:  # noqa: BLE001
                        log.exception("last chain save failed")
            with self.lock:
                p.end_of_session()
            info["state"] = "STOPPED" if stop.is_set() else "FINISHED"
            if info["state"] == "FINISHED" and isinstance(info.get("label"), str):
                info["label"] = info["label"].replace("replaying to its end at Max speed.", "replayed to its end.")
            if info.get("replay_day") and info["state"] == "FINISHED" and not info.get("auto"):
                try:
                    _export_replay_analysis()
                except Exception:  # noqa: BLE001
                    log.exception("replay analysis CSV export failed")
        except Exception as exc:  # noqa: BLE001
            log.exception("run failed")
            info.update(state="FAILED", error=str(exc))

    def stop(self) -> None:
        if self.thread and self.thread.is_alive():
            self.stop_flag.set()
            self.thread.join(timeout=self.stop_wait_s)

    def p(self) -> Platform:
        if self.platform is None:
            raise HTTPException(409, "No session running. POST /api/run first.")
        return self.platform


runner = Runner()


def _live_window(now: datetime | None = None) -> bool:
    """A trading day between 08:45 and 15:35 IST: the only time a LIVE follow has anything to follow."""
    from ..datalib.market_hours import IST, is_trading_day
    n = (now or datetime.now(IST)).astimezone(IST)
    return is_trading_day(n.date()) and (8, 45) <= (n.hour, n.minute) < (15, 35)


def _autostart_live(wait_s: float = 180.0, step_s: float = 3.0, clock=time.monotonic, sleep=time.sleep,
                    in_window=_live_window) -> bool:
    """QE_AUTOSTART=live (set by run.bat option 2): follow the recorder as soon as it is writing.
    Never falls back to simulated data, so a LIVE launch can't quietly show synthetic prices.
    Outside market hours (evening, weekend, holiday) there is nothing live: it shows the last market day
    from DhanHQ instead. On 4 Dec 2026 a LIVE start after midnight followed an empty Saturday recording,
    so BANK NIFTY had no data and the feed looked weeks old."""
    if not in_window():
        _autostart_default()
        runner.info["label"] = "Market closed, so no LIVE feed: " + runner.info.get("label", "")
        return False
    runner.info = {"state": "WAITING", "mode": "live", "label": "Waiting for the DhanHQ recorder to start writing"}
    end = clock() + wait_s
    while clock() < end:
        try:
            with runner.start_lock:
                if runner.info.get("mode") == "live" and runner.info.get("state") == "RUNNING":
                    return True                  # the supervisor got there first: do not restart its run
                runner.start(RunRequest(mode="live"))
            return True
        except HTTPException:
            sleep(step_s)
    runner.info = {"state": "IDLE", "mode": "live",
                   "label": "No live recording found. Check the recorder window, then pick LIVE in the Session panel."}
    return False


def _with_morning(events, d: date, universe: dict):
    """A recording that started after the open or stopped before the close: fill the missing part of the
    day with the DhanHQ 1-minute index history of that day (index prices only), so a replayed day runs
    from 09:15 to 15:30 whenever the history is on disk."""
    import itertools
    from ..datalib import index_day
    from ..p01_acquisition.recorder_source import observation_from_record
    it = iter(events)
    first = next(it, None)
    if first is None:
        return iter(())
    t0 = first[0]
    pre: list = []
    for u in index_day.UNDERLYINGS:
        if f"NSE_IDX_{u}" not in universe:
            continue
        pre += [r for r in index_day._index_obs(index_day.rolling_path(DATA_DIR, u), u, d.isoformat())
                if r["receive_ms"] < t0 - 60_000]
    pre.sort(key=lambda r: r["receive_ms"])
    head = ((r["receive_ms"], "obs", observation_from_record(r)) for r in pre)

    def body():
        last = t0
        for e in itertools.chain([first], it):
            last = e[0]
            yield e
        # ...and after the last recorded tick (a recording stopped before the close), the rest of the day
        tail: list = []
        for u in index_day.UNDERLYINGS:
            if f"NSE_IDX_{u}" in universe:
                tail += [r for r in index_day._index_obs(index_day.rolling_path(DATA_DIR, u), u, d.isoformat())
                         if r["receive_ms"] > last + 60_000]
        tail.sort(key=lambda r: r["receive_ms"])
        for r in tail:
            yield r["receive_ms"], "obs", observation_from_record(r)
    return itertools.chain(head, body())


def _recorded_sessions() -> dict[str, str]:
    """{trading date: newest closed, non-simulated RECORDED session} (history-built days excluded)."""
    from ..p01_acquisition.live_source import is_recording
    root = DATA_DIR / "sessions"
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        if not d.is_dir() or "_HIST_" in d.name or d.name.endswith(("_DAY", "_INDEX")) or not (d / "universe.json").exists():
            continue
        m = load_manifest(d)
        if m.get("simulated") or is_recording(d):
            continue
        out[str(m.get("trading_date") or d.name[:10])] = d.name
    return out


def _last_real_session() -> str | None:
    """Newest closed, non-simulated recorded session that can be replayed."""
    rec = _recorded_sessions()
    return rec[max(rec)] if rec else None


def _start_day(day: str, speed: float = 0, auto: bool = False, history_first: bool = False,
               paused: bool = False, start_at_ms: int | None = None) -> dict:
    """Replay one past market day: the DhanHQ recording of that day when there is one (index, options,
    futures, depth), otherwise the day rebuilt from the local 1-minute index history (index only)."""
    from ..datalib import index_day
    rec = _recorded_sessions()
    if history_first and index_day.last_day(DATA_DIR) == day:
        rec = {}                     # the recording lacks an index: rebuild the day from DhanHQ history instead
    if day in rec:
        runner.start(RunRequest(mode="replay", session=rec[day], speed=speed, paused=paused, start_at_ms=start_at_ms))
        what = f"DhanHQ recording {rec[day]}"
        runner.info["day_source"] = "RECORDED"
    else:
        try:
            sdir = index_day.build_day(DATA_DIR, day)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        runner.start(RunRequest(mode="replay", session=sdir.name, speed=speed, paused=paused, start_at_ms=start_at_ms))
        content = load_manifest(sdir).get("content") or {}
        if "OPTION_HISTORY" in content.values():
            what = "DhanHQ history (" + ", ".join(f"{u}: {'options' if v == 'OPTION_HISTORY' else 'index only'}"
                                                  for u, v in content.items()) + "; option bid/ask modelled)"
            runner.info["day_source"] = "OPTION_HISTORY"
        else:
            what = "DhanHQ 1-minute index history (index only: no options, futures or depth that day)"
            runner.info["day_source"] = "INDEX_HISTORY"
    shown = date.fromisoformat(day).strftime("%a %d %b %Y")
    runner.info["label"] = (f"{'Market closed: last market day' if auto else 'Replay of'} {shown} from {what}"
                            + (", replaying to its end at Max speed." if not speed else f", at {speed:g}x."))
    runner.info["replay_day"] = day
    runner.info["fidelity"] = replay_calendar.fidelity_of(runner.info.get("day_source"))
    runner.info["last_available"] = auto
    runner.info["auto"] = auto
    return runner.info


def _autostart_default() -> None:
    """Default start: the LAST MARKET DAY with real data, replayed to its end. That is the newest of
    (a) the last recorded DhanHQ session and (b) the last day in the local 1-minute index history.
    Only when neither exists does it fall back to a simulated (SYNTHETIC, clearly labelled) day."""
    from ..datalib import index_day
    rec = _recorded_sessions()
    days = [d for d in (max(rec) if rec else None, index_day.last_day(DATA_DIR)) if d]
    if days:
        try:
            _start_day(max(days), 0, auto=True)
            return
        except Exception:  # noqa: BLE001 - never leave the app without a session
            logging.getLogger("qe.api").exception("could not start the last market day")
    runner.start(RunRequest())
    runner.info["auto"] = True
    runner.info["label"] = ("Simulated day - SYNTHETIC data: no recorded DhanHQ day and no 1-minute index "
                            "history in the data folder yet. Add the DhanHQ token so history can be fetched.")


_lastday_stop = threading.Event()


def _newest_day() -> str | None:
    from ..datalib import index_day
    rec = _recorded_sessions()
    days = [d for d in (max(rec) if rec else None, index_day.last_day(DATA_DIR)) if d]
    return max(days) if days else None


def _lastday_watch(stop: threading.Event) -> None:
    """While the app shows an automatic (not user-chosen) view and is not live, move it to the newest
    market day as soon as one arrives (e.g. after the 15:45 history fetch, or the first token save)."""
    while not stop.wait(20):
        _maybe_lastday()


_switch_lock = threading.Lock()


def _index_missing() -> bool:
    try:
        with runner.lock:
            p = runner.platform
            if p is None:
                return False
            h = p.cvmd.health(p.now_ms)
            return any("DQ_NO_DATA" in (h.get(u) or {}).get("reasons", []) for u in p.underlyings)
    except Exception:  # noqa: BLE001
        return False


def _maybe_lastday() -> bool:
    """Move an automatic (not user-chosen), not-live view to the newest real market day if there is a newer one.
    A simulated automatic view is always replaced as soon as any real DhanHQ day is on disk."""
    with _switch_lock:
        try:
            info = runner.info
            if info.get("mode") == "live" and info.get("state") in ("STOPPED", "FINISHED") and _index_missing():
                # A LIVE follow that ended with an index that never received data (seen 5 Dec: BANK NIFTY
                # "DQ_NO_DATA" after the recording stopped) is replaced by the last full DhanHQ day.
                new = _newest_day()
                if new:
                    _start_day(new, 0, auto=True, history_first=True)
                    runner.info["label"] = ("An index received no data in the LIVE recording, so the app shows the last "
                                            "full market day instead. " + runner.info.get("label", ""))
                    return True
                return False
            if not info.get("auto") or info.get("mode") == "live":
                return False
            if info.get("state") == "RUNNING" and info.get("mode") != "simulate":
                return False
            new = _newest_day()
            if new and (info.get("mode") == "simulate" or (info.get("replay_day") or "") < new):
                _start_day(new, 0, auto=True)
                return True
        except Exception:  # noqa: BLE001
            logging.getLogger("qe.api").exception("last-day switch")
        return False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    auto = (env("QE_AUTOSTART", "1") or "1").strip().lower()
    if auto == "live":
        threading.Thread(target=_autostart_live, name="autostart-live", daemon=True).start()
    elif auto != "0":
        _autostart_default()
    if auto != "0":
        threading.Thread(target=_lastday_watch, args=(_lastday_stop,), name="last-day", daemon=True).start()
    live_supervisor.start()  # goes live by itself in market hours when .env has a DhanHQ token
    if _csv_export_on():
        csv_exporter.start()     # CSV copies of closed recorded sessions (data/csv/sessions)
    if (env("QE_CONTEXT_FEEDS", "1") or "1") != "0":
        context.start()      # Yahoo, FRED and RSS polling (display only)
    if (env("QE_AUTOMATION", "1") or "1") != "0":
        automation.start()   # paper-only workflows (no action can touch an order)
    threading.Thread(target=last_chains.backfill_iv, name="iv-backfill", daemon=True).start()
    if (env("QE_HISTORY_AUTO", "1") or "1") != "0":
        history_keeper.start()   # rolling 1-month DhanHQ 1-minute history, updated after each close
    threading.Thread(target=_session_loop, args=(_session_stop,), name="market-session", daemon=True).start()
    if (env("QE_AUTO_BACKTEST", "1") or "1") != "0":
        threading.Thread(target=_auto_backtest_loop, args=(_auto_bt_stop,), name="auto-backtest", daemon=True).start()
    if (env("QE_ORACLE_WEEKLY", "1") or "1") != "0":
        threading.Thread(target=_learning_loop, args=(_learning_stop,), name="oracle-weekly", daemon=True).start()
    yield
    _session_stop.set()
    _learning_stop.set()
    _lastday_stop.set()
    _auto_bt_stop.set()
    history_keeper.stop()
    live_supervisor.stop()
    csv_exporter.stop()
    automation.stop()
    context.stop()
    runner.stop()


app = FastAPI(title="QuantumEdge AI", version="0.1.0", lifespan=lifespan,
              description="Intraday NIFTY/BANKNIFTY options decision platform. PAPER TRADING ONLY.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "operating_mode": "PAPER", "run": runner.info.get("state")}


@app.get("/api/status")
def status() -> dict:
    if runner.platform is None:
        return {"run": runner.info, "operating_mode": "PAPER"}
    with runner.lock:
        s = runner.p().status()
        s["run"] = runner.info
        s["daily_pnl"] = round(runner.p().risk.book.realised_today, 2)
        return s


_rec_bytes: deque = deque(maxlen=120)


@app.get("/api/feed")
def feed() -> dict:
    """Data-rate counter: how fast records reach the engine, and when the last one arrived.
    Read without the engine lock so it answers instantly even while the engine is busy."""
    r, f = runner.rate, dict(runner.feed)
    now = time.time()
    rec = None
    if f.get("bytes_total"):
        _rec_bytes.append((now, f["bytes_total"]))
        old = [x for x in _rec_bytes if now - x[0] <= 60]
        if len(old) >= 2 and old[-1][0] > old[0][0]:
            rec = round((old[-1][1] - old[0][1]) / (old[-1][0] - old[0][0]) / 1024, 1)
    total, done = f.get("bytes_total") or 0, f.get("bytes_read") or 0
    last_ms = r.last_ts
    return {
        "mode": runner.info.get("mode"), "state": runner.info.get("state"),
        "records": r.total, "by_kind": r.by_kind,
        "per_s_10s": r.per_s(10), "per_s_60s": r.per_s(60),
        "last_data_ms": last_ms, "last_data_ist": ist_iso(last_ms) if last_ms else None,
        "last_data_age_s": round(now - last_ms / 1000, 1) if last_ms and runner.info.get("mode") == "live" else None,
        "last_received_age_s": round(now - r.last_wall, 1) if r.last_wall else None,
        "catching_up": bool(runner.info.get("catching_up")),
        "catchup_behind_s": round(f["behind_ms"] / 1000) if f.get("behind_ms") is not None else None,
        "catchup_pct": round(100 * done / total, 1) if total else None,
        "skipped_old": f.get("skipped", 0),
        "recorder_kb_per_s": rec, "session": f.get("session"),
        "backfill": {**(f.get("backfill") or {}),
                     "from_ist": ist_iso(f["backfill"]["from_ms"]) if (f.get("backfill") or {}).get("from_ms") else None},
        "dhan_rest": dhan_credentials.rest_stats(),
    }


@app.post("/api/run")
def run(req: RunRequest) -> dict:
    return runner.start(req)


@app.post("/api/stop")
def stop() -> dict:
    runner.stop()
    return runner.info


class ReplayDayIn(BaseModel):
    day: str
    speed: float = 0


@app.get("/api/replay_days")
def replay_days() -> dict:
    """Past market days that can be replayed: recorded DhanHQ sessions and days in the 1-minute index history."""
    from ..datalib import index_day
    rec = _recorded_sessions()
    av = {d["day"]: d for d in index_day.available_days(DATA_DIR)}
    days = sorted(set(rec) | set(av), reverse=True)
    return {"days": [{"day": d, "recorded": rec.get(d), "index_bars": (av.get(d) or {}).get("bars"),
                      "options": (av.get(d) or {}).get("options") or [],
                      "source": "RECORDED" if d in rec else "OPTION_HISTORY" if (av.get(d) or {}).get("options")
                      else "INDEX_HISTORY"} for d in days],
            "current": runner.info.get("replay_day")}


@app.post("/api/replay_day")
def replay_day(req: ReplayDayIn) -> dict:
    try:
        date.fromisoformat(req.day)
    except ValueError as e:
        raise HTTPException(400, "day must be YYYY-MM-DD") from e
    return _start_day(req.day, max(0.0, req.speed))


@app.get("/api/sessions")
def sessions() -> dict:
    root = DATA_DIR / "sessions"
    items = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if (d / "universe.json").exists():
                m = load_manifest(d)
                items.append({"name": d.name, "trading_date": m.get("trading_date"),
                              "recording": (d / "observations.jsonl").exists() and not m.get("closed"),
                              "simulated": bool(m.get("simulated")), "counts": m.get("counts"), "source": m.get("source")})
    return {"data_dir": str(DATA_DIR), "sessions": items, "scripts": sorted(SCRIPTS)}


@app.get("/api/market")
def market() -> dict:
    """Workspace 1: market data and data quality."""
    with runner.lock:
        p = runner.p()
        now = p.now_ms
        quotes = []
        for u in p.underlyings:
            for iid in (f"NSE_IDX_{u}", p.fut_ids.get(u)):
                o = p.cvmd.latest.get(iid) if iid else None
                if o:
                    quotes.append({"instrument_id": iid, "ltp": o.ltp, "bid": o.bid, "ask": o.ask,
                                   "volume": o.volume, "oi": o.oi, "age_ms": now - o.quote_ms, "trade_ms": o.exchange_ms,
                                   "provenance": o.provenance.value, "quality": o.quality.value})
        chains = []
        for (u, e), ch in p.cvmd.chains.items():
            spot = ch.spot or 0
            rows = sorted(ch.rows, key=lambda r: (r.strike, r.kind))
            near = [r for r in rows if abs(r.strike - spot) <= 6 * (50 if u == "NIFTY" else 100)]
            chains.append({"underlying": u, "expiry": e, "age_ms": now - ch.captured_ms, "spot": ch.spot,
                           "provenance": ch.provenance.value,
                           "rows": [r.__dict__ for r in near]})
        return {"now_ms": now, "quotes": quotes, "chains": chains, "health": p.cvmd.health(now),
                "features": p.latest_features, "gaps": p.cvmd.gaps[-20:]}


@app.get("/api/candles/{underlying}")
def candles(underlying: str, tf: int = 5, sec: int | None = None) -> dict:
    """Chart bars. tf = 1/5/15 minutes from the main candle book; sec = any chart interval in
    seconds (5 s to 15 min) built from the recorded index prints, for shorter or 3-minute bars."""
    from ..p04_features.candles import CHART_INTERVALS_S, bars_from_ticks
    iid = f"NSE_IDX_{underlying.upper()}"
    with runner.lock:
        p = runner.p()
        if sec is not None and (sec not in (60, 300, 900)):
            if sec not in CHART_INTERVALS_S:
                raise HTTPException(400, f"interval must be one of {CHART_INTERVALS_S} seconds")
            ticks = list(getattr(p, "index_ticks", {}).get(iid, []))
            return {"underlying": underlying, "tf": sec / 60, "interval_s": sec, "bars": bars_from_ticks(iid, ticks, sec),
                    "source": "index prints", "n_prints": len(ticks), "as_of_ms": p.now_ms}
        if sec is not None:
            tf = sec // 60
        s = p.candles.get(iid, tf)
        bars = [c.to_dict() for c in (s.closed if s else [])]
        if s and s.current:
            bars.append(s.current.to_dict())
        return {"underlying": underlying, "tf": tf, "interval_s": tf * 60, "bars": bars, "source": "candle book",
                "as_of_ms": p.now_ms}


@app.get("/api/indicators/{underlying}")
def indicators_ep(underlying: str, tf: int = 5, sec: int | None = None) -> dict:
    """Indicator series for the charts (computed from closed bars; display only).
    sec = a chart interval in seconds outside the 1/5/15-minute book (bars from the index prints, no volume)."""
    from types import SimpleNamespace
    from ..p04_features import indicators as ind
    from ..p04_features.candles import CHART_INTERVALS_S, bars_from_ticks
    if sec is not None and sec in (60, 300, 900):
        tf, sec = sec // 60, None
    if sec is not None and sec not in CHART_INTERVALS_S:
        raise HTTPException(400, f"interval must be one of {CHART_INTERVALS_S} seconds")
    with runner.lock:
        p = runner.p()
        u = underlying.upper()
        if sec is not None:
            iid = f"NSE_IDX_{u}"
            ticks = list(getattr(p, "index_ticks", {}).get(iid, []))
            bars = [SimpleNamespace(**b) for b in bars_from_ticks(iid, ticks, sec)[:-1]]
            fut = {}
        else:
            s = p.candles.get(f"NSE_IDX_{u}", tf)
            bars = list(s.closed) if s else []
            fid = p.fut_ids.get(u)
            fs = p.candles.get(fid, tf) if fid else None
            fut = {b.start_ms: b for b in (fs.closed if fs else [])}
    if not bars:
        return {"underlying": u, "tf": tf, "t": []}
    t = [b.start_ms for b in bars]
    h, l, c = [b.high for b in bars], [b.low for b in bars], [b.close for b in bars]
    vol = [(fut[x].volume or 0) if x in fut else 0 for x in t]
    macd_line, macd_sig, macd_hist = ind.macd(c)
    adx_v, di_p, di_m = ind.adx(h, l, c)
    bb_mid, bb_up, bb_lo, _bw = ind.bollinger(c)
    r = lambda xs: [None if v is None else round(v, 3) for v in xs]  # noqa: E731
    return {"underlying": u, "tf": tf if sec is None else sec / 60, "t": t,
            "ema20": r(ind.ema(c, 20)), "ema50": r(ind.ema(c, 50)),
            "vwap": r(ind.vwap(h, l, c, vol)) if any(vol) else [None] * len(t),
            "bb_up": r(bb_up), "bb_mid": r(bb_mid), "bb_lo": r(bb_lo),
            "rsi": r(ind.rsi(c)), "macd": r(macd_line), "macd_signal": r(macd_sig), "macd_hist": r(macd_hist),
            "adx": r(adx_v), "di_plus": r(di_p), "di_minus": r(di_m),
            "atr": r(ind.atr(h, l, c)), "supertrend": ind.supertrend(h, l, c), "volume": vol,
            "volume_source": "futures" if any(vol) else "unavailable"}


@app.get("/api/studies/{underlying}")
def studies_ep(underlying: str, tf: int = 5) -> dict:
    """Indicator Studio: every indicator series plus Ichimoku, candlestick patterns, Fibonacci,
    Gann and Elliott wave. Research and display only (decision_use = False)."""
    from ..studies.studies import build
    with runner.lock:
        p = runner.p()
        u = underlying.upper()
        s = p.candles.get(f"NSE_IDX_{u}", tf)
        bars = list(s.closed) if s else []
        fid = p.fut_ids.get(u)
        fs = p.candles.get(fid, tf) if fid else None
        fut = {b.start_ms: b for b in (fs.closed if fs else [])}
    return {"underlying": u, **build(bars, fut, tf)}


@app.get("/api/regime")
def regime() -> dict:
    """Workspace 2: regime and ORACLE."""
    with runner.lock:
        p = runner.p()
        fc = {u: [v.to_dict() for v in p.oracle.latest(u)] for u in p.underlyings}
        hist = {u: [h for h in p.regime.history.get(u, []) if not h.get("same")][-30:] for u in p.underlyings}
        full = {u: [{"ts_ms": h["ts_ms"], "code": h.get("code"), "D": h.get("D"), "confidence": h.get("confidence")}
                    for h in p.regime.history.get(u, [])][-120:] for u in p.underlyings}
        mats = {u: views.transition_matrix(p.regime.history.get(u, [])) for u in p.underlyings}
        for u in p.underlyings:
            mats[u]["commentary"] = views.transition_commentary(p.regime.history.get(u, []), p.latest_regime.get(u))
        return {"regime": p.latest_regime, "forecasts": fc, "transitions": hist, "history": full, "transition_matrix": mats,
                "forecast_accuracy": p.oracle.tracker.summary()}


def _kpi_info() -> dict:
    """Run info for the KPI tiles, plus when the last record reached the engine (wall clock) to spot a stalled feed."""
    return {**runner.info, "last_received_wall": getattr(runner.rate, "last_wall", None)}


@app.get("/api/ribbon")
def ribbon_ep(scope: str = "global", underlying: str = "NIFTY") -> dict:
    """Summary-ribbon KPIs (UI spec v2.0): scope = global | tab:<section id> | sub:<subtab name>.
    One backend definition per KPI; UNAVAILABLE / NOT COMPUTED are returned as such, never as zero."""
    from . import kpis
    u = underlying.upper()
    keys = kpis.ribbon_keys(scope, u)
    breadth = None
    if "breadth" in keys:
        try:
            breadth = board_markets().get("breadth")
        except Exception:  # noqa: BLE001
            breadth = None
    cx = context.markets_view() if "global" in keys else None
    nw = context.news_view(limit=40) if "sentiment" in keys else None

    def last_bt():
        done = [j for j in backtests.jobs.values() if j.get("state") == "FINISHED"]
        if done:
            return backtests.public(max(done, key=lambda j: j["started"]))
        r = backtests.running()
        n_days = len(_research_days())
        return {"_none": (f"Research backtest running: {r['done']} of {r['total']} days" if r else
                          f"No backtest yet. One runs by itself after the close (15:50 IST) over the newest {min(n_days, AUTO_BT_DAYS)} "
                          f"real days on disk, or start one in Strategy Research" if n_days else
                          "No real market day on disk yet to backtest; the first recorded or history day makes one possible")}
    if runner.platform is None:
        return {"scope": scope, "underlying": u, "items": [kpis._na(k, k, "No session running") for k in keys]}
    with runner.lock:
        return kpis.ribbon(runner.p(), _kpi_info(), scope, u, breadth=lambda: breadth,
                           backtest=last_bt, context=lambda: cx, news=lambda: nw, last_chain=last_chains.get,
                           iv_rank=last_chains.iv.rank, last_index=_last_index_value)


@app.get("/api/ribbon_split")
def ribbon_split_ep() -> dict:
    """Global ribbon as two columns, NIFTY | BANK NIFTY, plus shared tiles (India VIX, risk, P&L, data, system)."""
    from . import kpis
    breadth = None
    try:
        breadth = board_markets().get("breadth")
    except Exception:  # noqa: BLE001
        breadth = None
    nw = context.news_view(limit=40)
    if runner.platform is None:
        na = lambda keys, u="": [kpis._na(k, k, "No session running") for k in keys]  # noqa: E731
        return {"scope": "global_split", "indices": list(kpis.SPLIT_INDICES), "shared": na(kpis.SPLIT_SHARED),
                "per": {u: na([k.replace("{u}", u) for k in kpis.SPLIT_PER]) for u in kpis.SPLIT_INDICES}}
    with runner.lock:
        return kpis.ribbon_split(runner.p(), _kpi_info(), breadth=lambda: breadth, context=lambda: None,
                                 news=lambda: nw, last_chain=last_chains.get, iv_rank=last_chains.iv.rank,
                                 last_index=_last_index_value)


@app.get("/api/verification")
def verification_ep() -> dict:
    """Implementation and validation status of every dashboard metric (spec v2.1 sections 18 and 24)."""
    from . import kpis
    return kpis.verification(runner.info)


@app.get("/api/regime_intelligence")
def regime_intelligence() -> dict:
    """Regime spec v1.0 advisory engine: layer/level scores, transition stage, hysteresis state. decision_use False."""
    with runner.lock:
        p = runner.p()
        v = p.intel.view()
        v["errors"] = getattr(p, "intel_errors", 0)
        return v


@app.get("/api/strategy")
def strategy() -> dict:
    """Workspace 3: strategy intelligence."""
    with runner.lock:
        p = runner.p()
        return {"candidates": p.latest_candidates, "selections": p.selections[-40:][::-1]}


@app.get("/api/execution")
def execution() -> dict:
    """Workspace 4: trade execution and positions."""
    with runner.lock:
        p = runner.p()
        orders = []
        for t in p.trades.values():
            for o in (t.entry_order, t.exit_order):
                if o is not None:
                    orders.append({"order_id": o.order_id, "trade_id": o.trade_id, "purpose": o.purpose,
                                   "status": o.status, "reason": o.reason, "created": ist_iso(o.created_ms),
                                   "legs": [{"instrument_id": l.instrument_id, "side": l.side, "qty": l.qty,
                                             "filled": l.filled, "limit": l.limit} for l in o.legs]})
        ratchet = [e["payload"] for e in p.bus.latest("qe.ratchet.event.v1", 200)]
        exits = [e["payload"] for e in p.bus.latest("qe.exit.event.v1", 200)]
        return {"positions": p.positions(), "orders": orders[::-1], "fills": p.ledger.fills[-100:][::-1],
                "ratchet_events": ratchet[::-1], "exits": exits[::-1], "decisions": p.decisions[-60:][::-1],
                "pnl_series": p.pnl_series, "realtime": p.realtime_check()}


@app.get("/api/analytics")
def analytics_ep() -> dict:
    """Workspace 5: reconciliation and analytics."""
    with runner.lock:
        p = runner.p()
        return {"trades": p.trade_records()[::-1], "analytics": p.analytics(), "pnl_series": p.pnl_series}


@app.get("/api/learning")
def learning() -> dict:
    """Workspace 6: AI learning and governance (read-only; promotion is a stub)."""
    from ..p11_learning.journal import NEVER_SELF_CHANGED, PROMOTION_STEPS
    with runner.lock:
        p = runner.p()
        trades = p.trade_records()
        elig = [{"trade_id": t["trade_id"], **t["learning"]} for t in trades if "learning" in t]
        return {"eligibility": elig, "forecast_accuracy": p.oracle.tracker.summary(),
                "promotion_steps": PROMOTION_STEPS, "never_self_changed": NEVER_SELF_CHANGED,
                "models": [{"model": "regime", "version": "rule-1.0.0", "stage": "PAPER_CHAMPION"},
                           {"model": "forecast", "version": "rw-baseline-1.0.0", "stage": "PAPER_CHAMPION"},
                           {"model": "forecast-qgbm", "version": None, "stage": "NOT_BUILT"}],
                "decision_fingerprint": p.journal.fingerprint()[:16], "alerts": p.alerts[-50:][::-1]}


@app.get("/api/config")
def config_ep() -> dict:
    """Read-only view of the starting values in qe_config.yaml (no secrets live there)."""
    cfg = get_config()
    return {"config_hash": cfg.hash, "operating_mode": "PAPER", "config": dict(cfg)}


class PaperCapitalRequest(BaseModel):
    capital: float | None = None      # None = go back to the qe_config.yaml value


def _paper_capital_state() -> dict:
    from ..config import load_config, read_user_settings, user_settings_path, PAPER_CAPITAL_MIN, PAPER_CAPITAL_MAX
    yaml_cap = float(load_config()["risk"]["paper_capital"])
    ov = read_user_settings().get("risk.paper_capital")
    with runner.lock:
        p = runner.platform
        running = float(p.risk.book.capital) if p is not None else None
    eff = ov if ov is not None else yaml_cap
    return {"capital": eff, "yaml_capital": yaml_cap, "override": ov,
            "source": "app setting" if ov is not None else "qe_config.yaml",
            "settings_file": str(user_settings_path()), "yaml_file": "backend/config/qe_config.yaml › risk.paper_capital",
            "running_session_capital": running,
            "pending_restart": running is not None and abs(running - eff) > 0.005,
            "min": PAPER_CAPITAL_MIN, "max": PAPER_CAPITAL_MAX, "mode": "PAPER"}


@app.get("/api/settings/paper-capital")
def paper_capital_get() -> dict:
    return _paper_capital_state()


@app.post("/api/settings/paper-capital")
def paper_capital_set(body: PaperCapitalRequest, request: Request) -> dict:
    """Change the paper trading capital (paper only; there is no live money anywhere in the app). Saved to
    <data>/settings/user_settings.json, so it survives app updates; a running session keeps its capital until
    the next session start, because its risk limits and open positions were sized on the old value."""
    _local_only(request)
    from ..config import set_paper_capital
    try:
        set_paper_capital(body.capital)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    log.info("paper capital set to %s", "yaml value" if body.capital is None else f"{body.capital:,.0f}")
    return _paper_capital_state()


@app.get("/api/lifecycle/{correlation_id}")
def lifecycle(correlation_id: str) -> dict:
    with runner.lock:
        return {"correlation_id": correlation_id, "records": runner.p().journal.lifecycle(correlation_id)}


@app.get("/api/options/{underlying}")
def options_ep(underlying: str) -> dict:
    """Options analytics (QEA-UI-001 tab 04) for every loaded expiry of one index."""
    with runner.lock:
        p = runner.p()
        u = underlying.upper()
        chains = [views.options_analytics(ch, p.now_ms) for (cu, _e), ch in sorted(p.cvmd.chains.items()) if cu == u]
    if chains:
        return {"underlying": u, "chains": chains, "last_available": False}
    # No chain in this session: show the last real chain found (stamped with its time and source), never a made-up one.
    last = last_chains.get(u)
    return {"underlying": u, "chains": [last] if last else [], "last_available": bool(last),
            "last_status": last_chains.status(u)}


@app.get("/api/scalping/{underlying}")
def scalping_ep(underlying: str) -> dict:
    """Scalping identification (Manoj's top-10 spec): setups, score, permission, shadow outcomes. Display only."""
    with runner.lock:
        p = runner.p()
        u = underlying.upper()
        trades = [t.record for t in p.trades.values()
                  if t.record.get("entry_trigger") == "SCALP_TRIGGER" and t.record.get("underlying") == u]
        return {**p.scalping.view(u), "decision_use": False,
                "paper": {"enabled": p.scalp_paper, "validation": "UNVALIDATED",
                          "attempts": [r for r in p.scalp_log if r["underlying"] == u][::-1][:30],
                          "trades": trades[::-1][:30]}}


@app.get("/api/glossary")
def glossary_ep() -> dict:
    """Plain-language meaning of every code the app shows (regimes, strategies, scalping setups, terms)."""
    from ..p05_regime.glossary import glossary
    return glossary()


@app.get("/api/oracle_session/{underlying}")
def oracle_session(underlying: str, every_min: int = 30) -> dict:
    """Open-to-close view: today's ORACLE vintages per horizon, one every `every_min` minutes plus the latest.
    Calibrated quantiles where the horizon is calibrated, raw otherwise (flagged). Display only."""
    u = underlying.upper()
    every = max(5, min(int(every_min), 120)) * 60_000
    with runner.lock:
        p = runner.p()
        vs = [v for v in p.oracle.vintages if v.underlying == u]
        session = str(p.session_date)
    out: dict[str, list] = {}
    last_ts = max((v.vintage_ms for v in vs), default=None)
    seen: dict[str, set] = {}
    for v in sorted(vs, key=lambda v: v.vintage_ms):
        slot = v.vintage_ms // every
        if v.vintage_ms != last_ts and slot in seen.setdefault(v.horizon, set()):
            continue
        seen[v.horizon].add(slot)
        c = v.calibrated or {}
        cal = c.get("status") == "CALIBRATED_IN_SESSION"
        q = {k: (c[k] if cal else getattr(v, k)) for k in ("p10", "p25", "p50", "p75", "p90")}
        out.setdefault(v.horizon, []).append({"issued_ms": v.vintage_ms, "until_ms": v.valid_until_ms, "spot": v.spot,
                                              "calibrated": cal, "k": c.get("k"), "latest": v.vintage_ms == last_ts, **q})
    return {"underlying": u, "session": session, "every_min": every // 60_000, "horizons": out, "decision_use": False,
            "model": "random-walk baseline (blended realised and ATM implied volatility), in-session calibration"}


@app.get("/api/oracle_windows/{underlying}")
def oracle_windows(underlying: str) -> dict:
    """ORACLE 1M-60M heads today: one forecast per interval window (15M = 09:15-09:30, 09:30-09:45 ...), each
    checked against the actual close at its end. Display only."""
    u = underlying.upper()
    with runner.lock:
        p = runner.p()
    return p.heads.view(u)


@app.get("/api/oracle_validation/{underlying}")
def oracle_validation_ep(underlying: str, limit: int = 60) -> dict:
    """ORACLE validation: frozen Market-Open ORACLE, rolling 1M/5M/15M forecasts with actuals, metrics,
    scenario survival, drift and decay. Display only; nothing here feeds strategies."""
    u = underlying.upper()
    with runner.lock:
        p = runner.p()
        out = p.ofv.view(u, max(10, min(limit, 400)))
        out["errors"] = getattr(p, "ofv_errors", [])
        out["catching_up"] = bool(p.catching_up)
    return out


@app.get("/api/patterns/{underlying}")
def patterns_ep(underlying: str, tf: int = 1) -> dict:
    """Rule-based chart patterns (not AI): pivots, support/resistance, double tops/bottoms, triangles,
    flags and candlestick patterns on closed index bars. Display only, UNVALIDATED."""
    from ..analytics import patterns
    if tf not in (1, 5, 15):
        raise HTTPException(400, "tf must be 1, 5 or 15")
    u = underlying.upper()
    with runner.lock:
        s = runner.p().candles.get(f"NSE_IDX_{u}", tf)
        bars = list(s.closed) if s else []
    out = patterns.analyse(bars, tf)
    out["underlying"] = u
    out["bars_ohlc"] = [{"t": c.start_ms, "o": c.open, "h": c.high, "l": c.low, "c": c.close} for c in bars]
    return out


@app.get("/api/pcr/{underlying}")
def pcr_ep(underlying: str, expiry: str | None = None, interval_s: int = 0) -> dict:
    """PCR at every option-chain snapshot (about every 3 s per expiry cycle), or resampled."""
    from ..analytics.chain_history import PCR_INTERVALS_S
    if interval_s not in PCR_INTERVALS_S:
        raise HTTPException(400, f"interval_s must be one of {PCR_INTERVALS_S}")
    return chain_history.pcr_view(underlying.upper(), expiry, interval_s)


@app.get("/api/options_history/{underlying}")
def options_history_ep(underlying: str, expiry: str | None = None) -> dict:
    """OI change and build-up by strike, unusual volume, PCR and ATM IV through this run (display only)."""
    return chain_history.view(underlying.upper(), expiry)


# ---- Research Lab (paper only; separate Platform instances, never the running session) ----
backtests = bt.BacktestJobs(DATA_DIR)


class BacktestIn(BaseModel):
    sessions: list[str] = []
    sims: list[dict] = []


AUTO_BT_DAYS = int(env("QE_AUTO_BACKTEST_DAYS", "10") or "10")
_auto_bt_stop = threading.Event()


def _research_days(n: int = AUTO_BT_DAYS) -> list[str]:
    """The newest n real market days on disk as session folders: the DhanHQ recording of a day when there is
    one, else the day built from DhanHQ history (<day>_DAY). Oldest first."""
    from ..datalib import index_day
    root = DATA_DIR / "sessions"
    rec = _recorded_sessions()
    days = dict(rec)
    if root.is_dir():
        for d in root.iterdir():
            if d.is_dir() and d.name.endswith(index_day.SUFFIX) and d.name[:10] not in days and (d / "universe.json").exists():
                days[d.name[:10]] = d.name
    return [days[k] for k in sorted(days)[-n:]]


def _auto_backtest_once() -> dict | None:
    """Outside market hours, keep a research backtest of the newest real days up to date (Research Lab KPIs)."""
    from ..datalib.market_hours import IST, is_trading_day
    n = datetime.now(IST)
    if is_trading_day(n.date()) and (9, 0) <= (n.hour, n.minute) < (15, 50):
        return None                                   # never compete with the live session for CPU
    if backtests.running():
        return None
    days = _research_days()
    if not days:
        return None
    done = [j for j in backtests.jobs.values() if j.get("state") == "FINISHED"]
    if any(sorted(j.get("sessions") or []) == sorted(days) and not j.get("sims") for j in done):
        return None
    return backtests.start(days, [], auto=True)


def _auto_backtest_loop(stop: threading.Event) -> None:
    if stop.wait(120):                                 # let the app settle first
        return
    while True:
        try:
            _auto_backtest_once()
        except Exception:  # noqa: BLE001
            logging.getLogger("qe.api").exception("auto backtest")
        if stop.wait(600):
            return


@app.post("/api/backtest")
def backtest_start(body: BacktestIn) -> dict:
    try:
        return backtests.start(body.sessions, body.sims)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@app.get("/api/backtest")
def backtest_list() -> dict:
    return {"jobs": backtests.list(), "scripts": sorted(SCRIPTS)}


@app.get("/api/backtest/{jid}")
def backtest_get(jid: str, full: bool = False) -> dict:
    j = backtests.get(jid, full)
    if j is None:
        raise HTTPException(404, "no such backtest")
    return j


@app.post("/api/backtest/{jid}/stop")
def backtest_stop(jid: str) -> dict:
    backtests.stop(jid)
    return {"ok": True}


@app.get("/api/research/current")
def research_current() -> dict:
    """Signal validation and mistake analytics for the running session."""
    with runner.lock:
        p = runner.p()
        trades = p.trade_records()
        return {"signals": bt.signal_validation(p), "mistakes": bt.mistakes(trades), "decision_use": False}


@app.get("/api/research/trades")
def research_trades() -> dict:
    """Every trade record from the running session and from backtests in this app session."""
    cur = []
    with runner.lock:
        if runner.platform is not None:
            cur = [{**t, "source": "Current session"} for t in runner.platform.trade_records()]
    return {"trades": cur + backtests.trades(), "decision_use": False}


class PayoffIn(BaseModel):
    legs: list[dict]
    qty: int = 1
    spot: float
    costs: float = 0.0


@app.post("/api/research/payoff")
def research_payoff(body: PayoffIn) -> dict:
    """Strategy builder: payoff at expiry and now (Black-76) for hand-built legs. Display only."""
    if not 1 <= len(body.legs) <= 6:
        raise HTTPException(422, "between 1 and 6 legs")
    legs = []
    for l in body.legs:
        try:
            legs.append({"side": str(l["side"]).upper(), "kind": str(l["kind"]).upper(), "strike": float(l["strike"]),
                         "expiry": str(l["expiry"]), "entry": float(l["entry"]),
                         "iv": float(l["iv"]) if l.get("iv") not in (None, "") else None,
                         "mid": float(l["entry"])})
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "each leg needs side, kind, strike, expiry and entry premium") from None
        if legs[-1]["side"] not in ("BUY", "SELL") or legs[-1]["kind"] not in ("CE", "PE"):
            raise HTTPException(422, "side is BUY or SELL; kind is CE or PE")
    with runner.lock:
        now = runner.platform.now_ms if runner.platform is not None and runner.platform.now_ms else int(time.time() * 1000)
    pf = payoff_profile(legs, body.qty, body.spot, now, costs=body.costs)
    sells = sum(1 for l in legs if l["side"] == "SELL")
    buys = len(legs) - sells
    pf["undefined_risk"] = sells > 0 and not all(
        any(b["side"] == "BUY" and b["kind"] == s["kind"] for b in legs) for s in legs if s["side"] == "SELL") or sells > buys
    pf["decision_use"] = False
    return pf


class RulesIn(BaseModel):
    rules: list[dict]


@app.get("/api/rules")
def rules_get() -> dict:
    """User alert rules with their current state (display only: rules never act on orders)."""
    rules = user_rules.load(DATA_DIR)
    with runner.lock:
        ev = user_rules.evaluate(runner.platform, rules)
    return {"rules": ev, "metrics": user_rules.METRICS, "ops": list(user_rules.OPS), "max": user_rules.MAX_RULES,
            "decision_use": False}


@app.post("/api/rules")
def rules_save(body: RulesIn) -> dict:
    try:
        saved = user_rules.save(DATA_DIR, body.rules)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    from ..research import governance as _gov
    _gov.audit(DATA_DIR, "Alert rules saved", ", ".join(r["name"] for r in saved), _gov.profile(DATA_DIR)["name"])
    return rules_get()


class _RingLog(logging.Handler):
    """Keeps the last log records in memory for Operational Logs (the console still gets them)."""

    def __init__(self, n: int = 2000) -> None:
        super().__init__(level=logging.INFO)
        from collections import deque
        self.buf: Any = deque(maxlen=n)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.buf.append({"t": int(record.created * 1000), "level": record.levelname, "logger": record.name,
                             "message": self.format(record)[:2000]})
        except Exception:  # noqa: BLE001
            pass


ring_log = _RingLog()
ring_log.setFormatter(logging.Formatter("%(message)s"))
logging.getLogger().addHandler(ring_log)
if logging.getLogger().level > logging.INFO or logging.getLogger().level == logging.NOTSET:
    logging.getLogger().setLevel(logging.INFO)


@app.get("/api/logs")
def logs_ep(limit: int = 300) -> dict:
    """Recent app log records and the recorder's events for the followed session."""
    limit = max(1, min(limit, 2000))
    app_logs = list(ring_log.buf)[-limit:][::-1]
    rec_events: list[dict] = []
    sdir = runner.session_dir
    if sdir is not None and (sdir / "events.jsonl").exists():
        try:
            with open(sdir / "events.jsonl", "rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 200_000))
                lines = fh.read().decode("utf-8", "replace").splitlines()[-limit:]
            import json as _json
            for ln in reversed(lines):
                try:
                    rec_events.append(_json.loads(ln))
                except ValueError:
                    continue
        except OSError:
            pass
    return {"app": app_logs, "recorder": rec_events, "session": sdir.name if sdir else None,
            "note": "Credentials are never logged. Older records are in the run.bat console window."}


@app.get("/api/portfolio")
def portfolio_ep() -> dict:
    with runner.lock:
        return views.portfolio(runner.p())


@app.get("/api/intermarket")
def intermarket_ep() -> dict:
    with runner.lock:
        return views.intermarket(runner.p())


@app.get("/api/activity")
def activity_ep(underlying: str | None = None) -> dict:
    with runner.lock:
        return views.activity(runner.p(), underlying.upper() if underlying else None)


@app.get("/api/catalogue")
def catalogue_ep() -> dict:
    return views.catalogue()


@app.get("/api/execution_analytics")
def execution_analytics_ep() -> dict:
    with runner.lock:
        return views.execution_analytics(runner.p())


@app.get("/api/system")
def system_ep() -> dict:
    with runner.lock:
        return views.system(runner.platform, runner.info, runner.bus, runner.store)


@app.get("/api/release")
def release_ep() -> dict:
    return views.release(APP_ROOT, app.version, get_config())


# ---- DhanHQ credentials (market data only; saved to the local .env) ----------------
ENV_FILE = APP_ROOT / ".env"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


class CredentialsIn(BaseModel):
    client_id: str | None = None        # None keeps the saved value; "" removes it
    access_token: str | None = None


def _local_only(request: Request) -> None:
    """Credential endpoints accept only same-machine requests from this app's own page:
    the Host must be localhost (stops DNS rebinding) and any Origin must be localhost too
    (stops another website posting to this port), and the body must be JSON."""
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    origin = request.headers.get("origin")
    o_host = (origin.split("://", 1)[-1].rsplit(":", 1)[0].lower()) if origin else None
    if host not in _LOCAL_HOSTS or (o_host is not None and o_host not in _LOCAL_HOSTS):
        raise HTTPException(403, "Credentials can only be changed from the app on this PC.")
    if request.method == "POST" and not (request.headers.get("content-type") or "").startswith("application/json"):
        raise HTTPException(415, "JSON body required.")


@app.get("/api/dhan/credentials", dependencies=[Depends(_local_only)])
def dhan_credentials_get() -> dict:
    """DhanHQ credential status (masked; the token is never returned)."""
    return dhan_credentials.status(ENV_FILE)


@app.post("/api/dhan/credentials", dependencies=[Depends(_local_only)])
def dhan_credentials_save(body: CredentialsIn) -> dict:
    """Save the DhanHQ client ID and access token to the local .env (market data only)."""
    try:
        dhan_credentials.save(ENV_FILE, body.client_id, body.access_token, example=APP_ROOT / ".env.example")
    except dhan_credentials.CredentialError as e:
        raise HTTPException(422, str(e)) from None
    log.info("DhanHQ credentials updated in the local .env (values not logged)")
    if _backfill_missing():
        threading.Thread(target=_rebuild_live, args=("token saved",), daemon=True).start()
    elif runner.info.get("mode") != "live":
        # Fetch the missing DhanHQ history now; the app then moves from a simulated day to the last real one.
        threading.Thread(target=history_keeper.run_once, daemon=True, name="history-on-token").start()
    return dhan_credentials.status(ENV_FILE)


def _backfill_missing() -> bool:
    """A live run that started without a token never fetched the minutes before its recording."""
    bf = (runner.feed or {}).get("backfill") or {}
    return (runner.info.get("mode") == "live" and runner.info.get("state") == "RUNNING"
            and not bf.get("from_ms") and any("No DhanHQ token" in n or "could not reach" in n or "HTTP" in n
                                               for n in bf.get("dhan") or []))


def _rebuild_live(why: str) -> str | None:
    """Restart live follow so the day is rebuilt from 09:15 (only with no open paper position)."""
    p = runner.platform
    if p is not None and any(t.status in ("ORDERED", "OPEN", "EXITING") for t in p.trades.values()):
        return "A paper position is open; rebuild after it closes."
    log.info("Rebuilding the live day from market open (%s)", why)
    return _follow_live()


@app.post("/api/dhan/test", dependencies=[Depends(_local_only)])
def dhan_test() -> dict:
    """Test the saved DhanHQ credentials with one market-data request (NIFTY 50 LTP)."""
    r = dhan_credentials.test_connection(ENV_FILE)
    log.info("DhanHQ market-data test: %s", r.get("result"))
    return r


# ---- Market board: stocks, ETFs, MCX and monthly options from the recorder (display only) ----
def _board() -> Board | None:
    with runner.lock:
        b = runner.board
        if b is None:
            return None
        # a replay in progress shows only what was known at the replay clock; live and finished runs show all
        replaying = runner.info.get("mode") == "replay" and runner.info.get("state") == "RUNNING"
        now = runner.platform.now_ms if replaying and runner.platform is not None else None
    b.advance(now)
    return b


rest_board = RestBoardService(ENV_FILE, DATA_DIR, APP_ROOT, background=True)


def _board_or_rest() -> tuple[Board | None, dict | None]:
    """The live/replay board when its session has segment data; otherwise a DhanHQ quote snapshot."""
    b = _board()
    if b is not None and b.has_segments():
        return b, None
    return rest_board.get()


def _no_board(st: dict | None, simulated: bool) -> str:
    msg = (st or {}).get("message") or board_mod.UNAVAILABLE_NOTE
    return ("Simulated session, and " + msg[0].lower() + msg[1:]) if simulated else msg


@app.get("/api/board/options/{group}")
def board_options(group: str) -> dict:
    """Monthly index options (group=index) or stock options (group=stock), ATM +/- 5, calls and puts."""
    if group not in ("index", "stock"):
        raise HTTPException(404, "group must be index or stock")
    b, st = _board_or_rest()
    if b is None:
        return {"group": group, "blocks": [], "available": False, "decision_use": False,
                "note": _no_board(st, runner.board is None), "rest": st}
    with b.lock:
        v = board_mod.options_view(b, group)
    if st:
        v.update(available=True, note=None, rest=st, source="DhanHQ Data API market quote (REST snapshot)")
    return v


@app.get("/api/board/markets")
def board_markets() -> dict:
    """NIFTY 50 stocks with breadth, ETFs and MCX futures."""
    b, st = _board_or_rest()
    if b is None:
        return {"stocks": [], "etfs": [], "mcx": [], "fx": [], "available": False, "decision_use": False,
                "breadth": board_mod.breadth([]), "missing": {}, "limits": {},
                "note": _no_board(st, runner.board is None), "rest": st}
    if st is None:
        _fill_prev_close(b)
    with b.lock:
        v = board_mod.markets_view(b)
    if st:
        v.update(available=True, note=None, rest=st)
    elif not v["stocks"] or not v["etfs"] or _unpriced(v["stocks"]):
        # The recording in progress has no stock/ETF subscriptions (for example a recorder started by an
        # older version that could not read the detailed instrument master), or it has them but no prices
        # arrived (11 Dec 2026: the recorder could not connect, so breadth showed N/A all morning).
        # Fill from the DhanHQ quote snapshot (real REST prices, every 10 s).
        rb, st2 = rest_board.get()
        if rb is not None:
            with rb.lock:
                r = board_mod.markets_view(rb)
            filled = [k for k in ("stocks", "etfs") if (not v[k] or _unpriced(v[k])) and r[k] and not _unpriced(r[k])]
            for k in filled:
                v[k] = r[k]
            if "stocks" in filled:
                v["breadth"] = r["breadth"]
            if filled:
                v["rest"] = st2
                v["note"] = (f"{' and '.join(filled).capitalize()} come from the DhanHQ quote snapshot (every 10 s): the recording "
                             "in progress has no subscriptions for them. Restart the recorder (run.bat option 2, or stop it in "
                             "Administration › Data Library) to stream them live.")
    return v


def _unpriced(rows: list[dict]) -> bool:
    """Fewer than half of the rows have a price change (no live prices for them yet)."""
    return bool(rows) and sum(1 for r in rows if r.get("change") is not None) < len(rows) / 2


def _fill_prev_close(b: Board) -> None:
    """The live feed sends each stock's previous close once, when the recorder subscribes. If the board
    never saw it (late start, restart), take it from the DhanHQ quote snapshot (net change → previous close)."""
    with b.lock:
        keys = [k for k, c in b._contracts(lambda c: c.get("group") == "STOCK")
                if b._quote(k).get("prev_close") is None]
    if not keys:
        return
    rb, st = rest_board.get()
    if rb is None:
        return
    with b.lock:
        for k in keys:
            pc = (rb.latest.get(k) or {}).get("prev_close")
            if pc is not None:
                b.latest.setdefault(k, {})["prev_close"] = pc


class OptionStocksIn(BaseModel):
    stocks: list[str]


@app.get("/api/board/option_stocks")
def board_option_stocks() -> dict:
    return {"stocks": board_mod.read_option_stocks(DATA_DIR), "max": board_mod.MAX_OPTION_STOCKS,
            "defaults": board_mod.DEFAULT_OPTION_STOCKS}


@app.post("/api/board/option_stocks", dependencies=[Depends(_local_only)])
def board_save_option_stocks(body: OptionStocksIn) -> dict:
    """Save the stock-option list; a running recorder picks it up within a minute."""
    try:
        stocks = board_mod.save_option_stocks(DATA_DIR, body.stocks)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    from ..research import governance as _gov
    _gov.audit(DATA_DIR, "Stock option list saved", ", ".join(stocks), _gov.profile(DATA_DIR)["name"])
    return {"stocks": stocks, "max": board_mod.MAX_OPTION_STOCKS, "defaults": board_mod.DEFAULT_OPTION_STOCKS}


# ---- Context data (display only; never a decision input) -------------------------
context = ContextService(env)
dhan_quotes = DhanQuotes(ENV_FILE, DATA_DIR, APP_ROOT)
last_chains = LastChains(DATA_DIR, ENV_FILE, views.options_analytics,
                         post=None if env("QE_LAST_CHAIN_FETCH") == "0" else dhan_credentials._default_post,
                         market_open=lambda: _live_window())


class FredKeyIn(BaseModel):
    api_key: str = ""


@app.get("/api/indices")
def indices_ep() -> dict:
    """Other Indian indices from the DhanHQ feed (display only)."""
    with runner.lock:
        return views.extra_indices(runner.p())


@app.get("/api/dhan/quotes")
def dhan_quotes_ep() -> dict:
    """Last prices of NIFTY, BANK NIFTY and the extra indices from the DhanHQ REST quote API
    (cached one minute). For when no live session is running. Display only."""
    return dhan_quotes.snapshot()


@app.get("/api/context/markets")
def context_markets() -> dict:
    """Global indices, futures, currencies, commodities (Yahoo) and US yields (FRED). Context only."""
    return context.markets_view()


@app.get("/api/context/news")
def context_news(topic: str | None = None, region: str | None = None, limit: int = 60) -> dict:
    """RSS headlines (headline and link only), with keyword tone tags; region = India or Global."""
    return context.news_view(topic, max(1, min(limit, 200)), region)


@app.get("/api/context/radar")
def context_radar() -> dict:
    """Event radar: upcoming official events and the option expiries in use, with start times for countdowns."""
    exp = {}
    for u in ("NIFTY", "BANKNIFTY"):
        try:
            v = last_chains.get(u)
        except Exception:  # noqa: BLE001
            v = None
        if v and v.get("expiry"):
            exp[u] = v["expiry"]
    return context.radar_view(exp)


@app.get("/api/context/correlation")
def context_correlation() -> dict:
    """NIFTY 50 vs global instruments: correlation of daily returns (display only)."""
    return context.corr_view()


@app.get("/api/context/calendar")
def context_calendar() -> dict:
    """Official economic event calendar from the local, source-checked file."""
    return context.calendar_view()


@app.get("/api/context/sources")
def context_sources() -> dict:
    """Status of every context source (last success, last error)."""
    return context.sources_view()


@app.post("/api/context/fred_key", dependencies=[Depends(_local_only)])
def context_fred_key(body: FredKeyIn) -> dict:
    """Save a free FRED API key to the local .env (never returned or logged)."""
    try:
        dhan_credentials.save_fred_key(ENV_FILE, body.api_key, example=APP_ROOT / ".env.example")
    except dhan_credentials.CredentialError as e:
        raise HTTPException(422, str(e)) from None
    context.refresh("fred")
    return context.sources_view()


@app.post("/api/context/refresh", dependencies=[Depends(_local_only)])
def context_refresh() -> dict:
    """Fetch every context source again now."""
    context.refresh()
    return {"ok": True}


@app.get("/api/routes")
def routes_ep() -> dict:
    """API Management: the read-only endpoint list. No endpoint can route an order to a broker."""
    out = []
    for r in app.routes:
        path = getattr(r, "path", "")
        if path.startswith("/api/"):
            out.append({"path": path, "methods": sorted(getattr(r, "methods", []) or []), "summary": (getattr(r, "endpoint", None).__doc__ or "").strip().split("\n")[0]})
    return {"routes": out}


# ---- Batch C: portfolio optimizer, custom indicators, automation, governance, local user ----
from ..research import automation as wf_mod  # noqa: E402
from ..research import custom_indicators as cind  # noqa: E402
from ..research import governance as gov  # noqa: E402
from ..research import sizing  # noqa: E402


class SizingIn(BaseModel):
    candidates: list[dict]
    capital: float | None = None


@app.post("/api/portfolio/optimize")
def portfolio_optimize(body: SizingIn) -> dict:
    """Portfolio optimizer: lots per candidate within the configured paper risk limits. Display only."""
    if not 1 <= len(body.candidates) <= 10:
        raise HTTPException(422, "between 1 and 10 candidate positions")
    if body.capital is not None and not 10_000 <= body.capital <= 1e10:
        raise HTTPException(422, "capital must be between 10,000 and 10,000,000,000")
    return sizing.allocate(get_config(), body.candidates, body.capital)


@app.get("/api/portfolio/limits")
def portfolio_limits() -> dict:
    return {"limits": sizing.limits(get_config()), "decision_use": False}


class IndicatorsIn(BaseModel):
    indicators: list[dict]


def _indicator_view(items: list[dict], u: str, tf: int) -> dict:
    with runner.lock:
        bars = cind.bars_of(runner.platform, u, tf)
    out = []
    for it in items:
        try:
            out.append({**it, "values": cind.evaluate(it["formula"], bars), "error": None})
        except (cind.FormulaError, KeyError) as e:
            out.append({**it, "values": [], "error": str(e)})
    return {"underlying": u, "tf": tf, "t": bars["t"], "close": bars["close"], "indicators": out,
            "functions": {k: v[0] for k, v in cind.FUNCS.items()}, "series": list(cind.SERIES),
            "max": cind.MAX_INDICATORS, "decision_use": False,
            "note": "Custom indicators are drawn for research only; they never feed scoring, regime, strategy or orders."}


@app.get("/api/custom_indicators")
def indicators_custom(underlying: str = "NIFTY", tf: int = 5) -> dict:
    """Custom indicator builder: saved formulas evaluated on the index's closed candles."""
    if tf not in (1, 5, 15):
        raise HTTPException(422, "tf is 1, 5 or 15")
    return _indicator_view(cind.load(DATA_DIR), underlying.upper(), tf)


class FormulaIn(BaseModel):
    formula: str
    underlying: str = "NIFTY"
    tf: int = 5


@app.post("/api/custom_indicators/preview")
def indicators_preview(body: FormulaIn) -> dict:
    if body.tf not in (1, 5, 15):
        raise HTTPException(422, "tf is 1, 5 or 15")
    try:
        cind.check(body.formula)
    except cind.FormulaError as e:
        raise HTTPException(422, str(e)) from None
    return _indicator_view([{"id": "preview", "name": "Preview", "formula": body.formula, "pane": "separate"}],
                           body.underlying.upper(), body.tf)


@app.post("/api/custom_indicators", dependencies=[Depends(_local_only)])
def indicators_save(body: IndicatorsIn) -> dict:
    try:
        saved = cind.save(DATA_DIR, body.indicators)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    gov.audit(DATA_DIR, "Custom indicators saved", ", ".join(i["name"] for i in saved), gov.profile(DATA_DIR)["name"])
    return {"indicators": saved}


def _rule_states() -> dict[str, str]:
    rules = user_rules.load(DATA_DIR)
    with runner.lock:
        return {r["id"]: r["state"] for r in user_rules.evaluate(runner.platform, rules)}


def _latest_closed_session() -> str | None:
    from ..p01_acquisition.live_source import is_recording
    root = DATA_DIR / "sessions"
    if not root.is_dir():
        return None
    done = [d.name for d in root.iterdir() if d.is_dir() and not d.name.endswith(("_DAY", "_INDEX")) and not is_recording(d)
            and (d / "manifest.json").exists()]
    return max(done) if done else None


automation = wf_mod.Automation(DATA_DIR, _rule_states, _latest_closed_session,
                               lambda s: backtests.start([s], [])["id"])


class WorkflowsIn(BaseModel):
    workflows: list[dict]


@app.get("/api/automation")
def automation_get() -> dict:
    """Paper-only automation workflows and their run history. No action can touch an order."""
    return {"workflows": wf_mod.load(DATA_DIR), "actions": wf_mod.ACTIONS, "max": wf_mod.MAX_WORKFLOWS,
            "rules": [{"id": r["id"], "name": r["name"]} for r in user_rules.load(DATA_DIR)],
            "monitor": automation.status(), "decision_use": False}


@app.post("/api/automation", dependencies=[Depends(_local_only)])
def automation_save(body: WorkflowsIn) -> dict:
    try:
        saved = wf_mod.save(DATA_DIR, body.workflows, {r["id"] for r in user_rules.load(DATA_DIR)})
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    gov.audit(DATA_DIR, "Automation workflows saved",
              "; ".join(f"{w['name']} ({'on' if w['enabled'] else 'off'})" for w in saved), gov.profile(DATA_DIR)["name"])
    return automation_get()


class ReviewIn(BaseModel):
    job_id: str
    status: str
    note: str = ""


@app.get("/api/governance")
def governance_get() -> dict:
    """Research governance: review register for backtests and the audit of settings changes."""
    reviews = gov.load(DATA_DIR)
    pending = []
    for j in backtests.list():
        if j["state"] == "FINISHED" and j["id"] not in reviews:
            full = backtests.get(j["id"])
            if full:
                pending.append({**gov.snapshot(full), "status": "PENDING REVIEW"})
    return {"reviews": sorted(reviews.values(), key=lambda r: -r["ts"]), "pending": pending,
            "statuses": list(gov.STATUSES), "audit": gov.audit_tail(DATA_DIR), "decision_use": False,
            "rules": ["Results that include simulated days cannot be accepted as evidence.",
                      f"A signal sample under {bt.MIN_SAMPLE} cannot be accepted as evidence.",
                      "Accepting or rejecting needs a note.",
                      "Accepting a result changes nothing in the engine; changes still go through the review gates."]}


@app.post("/api/governance/review", dependencies=[Depends(_local_only)])
def governance_review(body: ReviewIn) -> dict:
    job = backtests.get(body.job_id)
    if job is None:
        raise HTTPException(404, "That backtest is no longer in memory; run it again to review it.")
    who = gov.profile(DATA_DIR)["name"]
    try:
        rec = gov.review(DATA_DIR, job, body.status, body.note, who)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    gov.audit(DATA_DIR, f"Research review: {body.status}", f"backtest {body.job_id}: {rec['note'][:200]}", who)
    return governance_get()


class ProfileIn(BaseModel):
    name: str


@app.get("/api/user")
def user_get() -> dict:
    """Local user management: one local user (Owner); settings changes are accepted only from this PC."""
    return {"profile": gov.profile(DATA_DIR), "mode": "SINGLE LOCAL USER", "audit": gov.audit_tail(DATA_DIR, 50),
            "access": ["The app serves this PC; settings, credentials and lists can only be changed from it.",
                       "There is no login: anyone using this PC's browser is the Owner.",
                       "Live order placement is locked for every user."]}


@app.post("/api/user", dependencies=[Depends(_local_only)])
def user_save(body: ProfileIn) -> dict:
    old = gov.profile(DATA_DIR)["name"]
    try:
        p = gov.save_profile(DATA_DIR, body.name)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    gov.audit(DATA_DIR, "Profile name changed", f"{old} -> {p['name']}", p["name"])
    return user_get()


# ---- Data library: market status, CSV copies, DhanHQ history fetches, replay of saved days ----
from ..datalib import csv_export as csvx  # noqa: E402
from ..datalib import history as hist  # noqa: E402
from ..datalib import market_hours  # noqa: E402

csv_exporter = csvx.Exporter(DATA_DIR)


def _csv_export_on() -> bool:
    """QE_CSV_EXPORT=0 turns off every automatic CSV copy (the export buttons still work)."""
    return (env("QE_CSV_EXPORT", "1") or "1") != "0"


history_jobs = hist.HistoryJobs(ENV_FILE, DATA_DIR)
CSV_KINDS = ("sessions", "quotes", "history", "options_history")


@app.get("/api/market_status")
def market_status_ep() -> dict:
    """NSE market state for the top panel (OPEN / PRE-OPEN / CLOSED) and the next open."""
    return market_hours.status()


# ---------------------------------------------------------------- QEA-MSH-001: market session, calendar, clocks
from ..datalib.market_session import MarketSession  # noqa: E402
from ..datalib.institutional import InstitutionalActivity  # noqa: E402

market_session = MarketSession(DATA_DIR)
institutional = InstitutionalActivity()
_session_stop = threading.Event()


def _expiry_today() -> bool | None:
    """True when a REAL option chain says today is NIFTY's or BANK NIFTY's expiry (None when no real chain)."""
    today = datetime.now(market_hours.IST).date().isoformat()
    seen = False
    for u in ("NIFTY", "BANKNIFTY"):
        try:
            v = last_chains.get(u)
        except Exception:  # noqa: BLE001
            v = None
        if v and v.get("expiry"):
            seen = True
            if str(v["expiry"])[:10] == today:
                return True
    return False if seen else None


def _session_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            market_session.tick()
        except Exception:  # noqa: BLE001
            logging.getLogger("qe.api").exception("market session tick")
        stop.wait(15)


@app.get("/api/market/status")
def market_status_v2(segment: str = "NSE_EQUITY_DERIVATIVES") -> dict:
    """Segment-aware NSE status (QEA-MSH-001 5.2): calendar first, then the versioned schedule. Display only."""
    return market_session.status(segment, expiry_today=_expiry_today() if segment == "NSE_EQUITY_DERIVATIVES" else None)


@app.get("/api/market/status/all")
def market_status_all() -> dict:
    return market_session.status_all(expiry_today=_expiry_today())


@app.get("/api/market/calendar")
def market_calendar(from_date: str | None = None, to_date: str | None = None) -> dict:
    try:
        a = date.fromisoformat(from_date) if from_date else None
        b = date.fromisoformat(to_date) if to_date else None
    except ValueError:
        raise HTTPException(400, "dates must be YYYY-MM-DD")
    return market_session.calendar_view(a, b)


@app.get("/api/market/sessions/special")
def market_special() -> dict:
    return {"sessions": market_session.special_sessions(), "decision_use": False}


@app.get("/api/market/schedule")
def market_schedule() -> dict:
    """Every configured schedule version with its verification state (for the Market Status panel)."""
    cfg = market_session.config().get("segments") or {}
    out = []
    for seg, c in cfg.items():
        for v in c.get("versions") or []:
            d = date.fromisoformat(str(v["effective_from"]))
            cur, _ = market_session.version(seg, d)
            out.append({"segment": seg, **{k: (str(x) if k == "effective_from" else x) for k, x in (cur or v).items()}})
    return {"versions": out, "verifications": market_session.verifications(), "decision_use": False}


class VerifyIn(BaseModel):
    segment: str
    effective_from: str
    circular: str
    verified_by: str = "user"


@app.post("/api/market/verify", dependencies=[Depends(_local_only)])
def market_verify(body: VerifyIn) -> dict:
    """A person confirms a schedule version after reading the NSE circular (audit record; the YAML is untouched)."""
    try:
        return market_session.verify(body.segment, body.effective_from, body.circular, body.verified_by)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/market/events")
def market_events(limit: int = 50) -> dict:
    return {"events": market_session.events(min(max(limit, 1), 500)), "authority": "NONE (audit record only)"}


@app.get("/api/markets/status/all")
def markets_status_all() -> dict:
    """Global market clocks (QEA-MSH-001 module N), east to west, from the IANA time-zone database."""
    return market_session.global_status()


@app.get("/api/institutional-activity/summary")
def ia_summary() -> dict:
    return institutional.summary()


@app.get("/api/institutional-activity/bulk-deals")
def ia_bulk(from_date: str | None = None, to_date: str | None = None, symbol: str | None = None,
            side: str | None = None, minimum_value: float | None = None, page: int = 1) -> dict:
    return institutional.deals("BULK", from_date, to_date, symbol, side, minimum_value, page)


@app.get("/api/institutional-activity/block-deals")
def ia_block(from_date: str | None = None, to_date: str | None = None, symbol: str | None = None,
             side: str | None = None, minimum_value: float | None = None, page: int = 1) -> dict:
    return institutional.deals("BLOCK", from_date, to_date, symbol, side, minimum_value, page)


@app.get("/api/institutional-activity/large-deals")
def ia_large(from_date: str | None = None, to_date: str | None = None, symbol: str | None = None,
             side: str | None = None, minimum_value: float | None = None, page: int = 1) -> dict:
    return institutional.deals("LARGE", from_date, to_date, symbol, side, minimum_value, page)


@app.get("/api/economic-events")
def economic_events() -> dict:
    """Event radar (module O): official calendar events plus option expiries in use."""
    return context_radar()


def _csv_files(kind: str) -> list[dict]:
    root = csvx.csv_root(DATA_DIR) / kind
    out = []
    if root.is_dir():
        for f in sorted(root.glob("*.csv"), reverse=True):
            st = f.stat()
            out.append({"path": f"{kind}/{f.name}", "name": f.name, "bytes": st.st_size, "modified_ms": int(st.st_mtime * 1000)})
    return out


@app.get("/api/datalib")
def datalib_ep() -> dict:
    """Saved data: recorded days (replayable, with their CSV copies), quote snapshots and fetched history."""
    return {"data_dir": str(DATA_DIR), "csv_dir": str(csvx.csv_root(DATA_DIR)), "sessions": csvx.list_sessions(DATA_DIR),
            "quotes": _csv_files("quotes"), "history": _csv_files("history"), "options_history": _csv_files("options_history"),
            "exporter": csv_exporter.status(), "jobs": history_jobs.list(), "intervals": list(hist.INTERVALS),
            "segments": list(hist.SEGMENTS), "instruments": list(hist.INSTRUMENTS),
            "indices": {k: v for k, v in index_ids(DATA_DIR, APP_ROOT)[0].items()}, "decision_use": False}


class ExportIn(BaseModel):
    session: str | None = None


@app.post("/api/datalib/export", dependencies=[Depends(_local_only)])
def datalib_export(body: ExportIn) -> dict:
    """Write (or rewrite) the CSV copy of one recorded session, or of every closed session without one."""
    if body.session is not None:
        if "/" in body.session or "\\" in body.session or ".." in body.session or not (DATA_DIR / "sessions" / body.session).is_dir():
            raise HTTPException(404, "session not found")
    if csv_exporter.busy:
        raise HTTPException(409, f"An export is already running ({csv_exporter.busy}).")
    threading.Thread(target=csv_exporter.run_once, args=(body.session,), daemon=True, name="csv-export-now").start()
    return {"ok": True, "started": body.session or "all pending"}


def _csv_path(path: str) -> Path:
    root = csvx.csv_root(DATA_DIR).resolve()
    parts = path.replace("\\", "/").split("/")
    if not parts or parts[0] not in CSV_KINDS or any(x in ("", ".", "..") for x in parts):
        raise HTTPException(404, "file not found")
    p = (root / Path(*parts)).resolve()
    if root not in p.parents or not p.is_file() or p.suffix not in (".csv", ".txt", ".json"):
        raise HTTPException(404, "file not found")
    return p


@app.get("/api/datalib/file", dependencies=[Depends(_local_only)])
def datalib_file(path: str) -> FileResponse:
    """Download one saved CSV file."""
    p = _csv_path(path)
    return FileResponse(p, filename=p.name, media_type="text/csv" if p.suffix == ".csv" else "text/plain")


@app.get("/api/datalib/preview")
def datalib_preview(path: str, column: str = "close", limit: int = 1500) -> dict:
    """The first rows and a thinned series of one column, for a quick look in the app."""
    import csv as _csv
    p = _csv_path(path)
    limit = max(10, min(limit, 5000))
    with open(p, newline="", encoding="utf-8") as fh:
        rdr = _csv.reader(fh)
        header = next(rdr, [])
        rows = list(rdr)
    head = rows[:20]
    series = []
    if column in header and "epoch_s" in header:
        ci, ti = header.index(column), header.index("epoch_s")
        step = max(1, len(rows) // limit)
        for r in rows[::step]:
            try:
                series.append({"x": int(r[ti]) * 1000, "y": float(r[ci])})
            except (ValueError, IndexError):
                continue
    return {"path": path, "header": header, "rows": len(rows), "head": head, "series": series, "decision_use": False}


@app.get("/api/datalib/search")
def datalib_search(q: str) -> dict:
    """Find an instrument's DhanHQ security ID in the latest instrument master."""
    m = _latest_master(DATA_DIR)
    if m is None:
        return {"results": [], "note": "No instrument master on disk. Run run.bat option 5 once."}
    return {"results": hist.search_master(m.read_text(encoding="utf-8", errors="replace"), q,
                                          market_hours.datetime.now(market_hours.IST).date()), "master": m.name}


class CandlesIn(BaseModel):
    items: list[dict]
    interval: str = "1"
    from_date: str
    to_date: str
    oi: bool = False


@app.post("/api/datalib/fetch_candles", dependencies=[Depends(_local_only)])
def datalib_fetch_candles(body: CandlesIn) -> dict:
    """Fetch DhanHQ historical candles into data/csv/history (paced under DhanHQ's 5 requests a second)."""
    try:
        return history_jobs.start_candles(body.items, body.interval, body.from_date, body.to_date, body.oi)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


class OptionsIn(BaseModel):
    underlying: str
    security_id: str
    instrument: str = "OPTIDX"
    expiry_flag: str = "MONTH"
    expiry_code: int = 1
    strikes: int = 2
    sides: list[str] = ["CALL", "PUT"]
    interval: str = "1"
    from_date: str
    to_date: str


@app.post("/api/datalib/fetch_options", dependencies=[Depends(_local_only)])
def datalib_fetch_options(body: OptionsIn) -> dict:
    """Fetch DhanHQ expired-options minute data (strikes relative to ATM) into data/csv/options_history."""
    try:
        return history_jobs.start_options(body.underlying, body.security_id, body.instrument, body.expiry_flag,
                                          body.expiry_code, body.strikes, body.sides, body.interval,
                                          body.from_date, body.to_date)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@app.post("/api/datalib/jobs/{jid}/stop", dependencies=[Depends(_local_only)])
def datalib_job_stop(jid: str) -> dict:
    history_jobs.stop(jid)
    history_days.stop(jid)
    return {"ok": True}


from ..datalib import history_session as hsess  # noqa: E402

history_days = hsess.HistorySessions(ENV_FILE, DATA_DIR)


class HistoryDaysIn(BaseModel):
    underlyings: list[str] = ["NIFTY", "BANKNIFTY"]
    from_date: str
    to_date: str


@app.post("/api/datalib/history_days", dependencies=[Depends(_local_only)])
def datalib_history_days(body: HistoryDaysIn) -> dict:
    """Build replayable days from DhanHQ history (1-minute index candles + expired options, modelled bid/ask)."""
    try:
        return history_days.start(body.underlyings, body.from_date, body.to_date)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None


@app.get("/api/datalib/history_days")
def datalib_history_days_list() -> dict:
    return {"jobs": history_days.list()}


# ---- Replay session: any past market day, bar by bar, with play / pause / speed / step / jump ----
_IST_TZ = timezone(timedelta(hours=5, minutes=30))
_replay_pending: dict[str, Any] = {}


def _ist_ms(day: str, hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":")[:2])
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("time must be HH:MM")
    d = date.fromisoformat(day)
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=_IST_TZ).timestamp() * 1000)


class ReplayStartIn(BaseModel):
    day: str
    speed: float = 60.0
    paused: bool = True            # open the day paused at start_at (or 09:15) so the user presses Play
    start_at: str | None = None    # "HH:MM" IST: jump straight to this time first
    fetch: bool = True             # fetch DhanHQ option history for the day when none is on disk
    underlyings: list[str] = ["NIFTY", "BANKNIFTY"]


class ReplayControlIn(BaseModel):
    action: str                    # play | pause | speed | step | seek | restart
    speed: float | None = None
    minutes: float | None = None   # step size (default 1 minute)
    time: str | None = None        # seek target "HH:MM" IST


def _replay_launch(day: str, speed: float, paused: bool, start_at: str | None, note: str | None = None) -> dict:
    tgt = _ist_ms(day, start_at) if start_at else None
    info = _start_day(day, speed, paused=paused, start_at_ms=tgt)
    if note:
        info["replay_note"] = note
    return info


def _replay_wait_and_launch(job_id: str, day: str, speed: float, paused: bool, start_at: str | None) -> None:
    while True:
        j = next((x for x in history_days.list() if x["id"] == job_id), None)
        if j is None or j["state"] != "RUNNING":
            break
        _replay_pending.update(done=j["done"], total=j["total"])
        time.sleep(0.5)
    errs = (j or {}).get("errors") or []
    _replay_pending.update(state="BUILDING", errors=errs[-6:])
    try:
        try:
            if _csv_export_on():
                csv_exporter.run_once()   # CSV copy of the fetched history days (data/csv/sessions)
        except Exception:  # noqa: BLE001
            logging.getLogger("qe.api").exception("csv export after replay fetch")
        note = None
        if (j or {}).get("state") == "FAILED":
            note = f"DhanHQ fetch failed ({j.get('error')}); replaying what is on disk."
        _replay_launch(day, speed, paused, start_at, note)
        _replay_pending.update(state="STARTED")
    except HTTPException as e:
        _replay_pending.update(state="FAILED", error=str(e.detail))
    except Exception as e:  # noqa: BLE001
        _replay_pending.update(state="FAILED", error=str(e))


@app.get("/api/replay/sources")
def replay_sources() -> dict:
    """What data each source can give a replayed day (shown on the Replay page)."""
    return {"sources": replay_calendar.SOURCES, "lookback_days": replay_calendar.LOOKBACK_DAYS,
            "requests_per_day_per_index": history_days.requests_per_day(),
            "token": bool(dhan_credentials.read_env(ENV_FILE).get("DHAN_ACCESS_TOKEN"))}


@app.get("/api/replay/calendar")
def replay_calendar_month(month: str | None = None) -> dict:
    from ..datalib.market_hours import IST
    today = datetime.now(IST).date()
    try:
        return replay_calendar.month(DATA_DIR, month or today.strftime("%Y-%m"), today, _recorded_sessions())
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/replay/start")
def replay_start(body: ReplayStartIn) -> dict:
    """Open a past market day for replay. A day with no recording and no option history on disk is
    fetched from DhanHQ first (index + ATM±10 options + futures where listed), saved, then opened."""
    from ..datalib import index_day
    from ..datalib.market_hours import IST, is_trading_day
    try:
        d = date.fromisoformat(body.day)
        if body.start_at:
            _ist_ms(body.day, body.start_at)
    except ValueError as e:
        raise HTTPException(400, f"{e}") from None
    today = datetime.now(IST).date()
    rec = _recorded_sessions()
    if d >= today and body.day not in rec:
        raise HTTPException(422, "Pick a past day: today and later days have nothing to replay yet.")
    if not is_trading_day(d):
        raise HTTPException(422, f"{d.strftime('%a %d %b %Y')} is not an NSE trading day (weekend or holiday).")
    if _replay_pending.get("state") in ("FETCHING", "BUILDING"):
        raise HTTPException(409, f"Still preparing {_replay_pending.get('day')}; wait for it or cancel it.")
    speed = max(0.0, body.speed)
    us = [u.upper() for u in body.underlyings if u.upper() in index_day.UNDERLYINGS] or list(index_day.UNDERLYINGS)
    have = index_day.hist_days(DATA_DIR).get(body.day, {})
    missing = [u for u in us if u not in have]
    if body.day not in rec and missing and body.fetch:
        try:
            job = history_days.start(missing, body.day, body.day)
        except ValueError as e:
            on_disk = any(x["day"] == body.day for x in index_day.available_days(DATA_DIR))
            if not on_disk:
                raise HTTPException(422, f"Nothing on disk for {body.day} and DhanHQ could not be asked: {e}") from None
            info = _replay_launch(body.day, speed, body.paused, body.start_at,
                                  f"Options not fetched ({e}); replaying the index history on disk.")
            return {"started": True, "run": info}
        _replay_pending.clear()
        _replay_pending.update(day=body.day, state="FETCHING", job=job["id"], done=0, total=job["total"],
                               underlyings=missing, eta_min=job.get("eta_min"), started=time.time())
        threading.Thread(target=_replay_wait_and_launch, args=(job["id"], body.day, speed, body.paused, body.start_at),
                         daemon=True, name="replay-fetch").start()
        return {"started": False, "pending": dict(_replay_pending)}
    info = _replay_launch(body.day, speed, body.paused, body.start_at)
    return {"started": True, "run": info}


@app.post("/api/replay/cancel")
def replay_cancel() -> dict:
    if _replay_pending.get("job"):
        history_days.stop(_replay_pending["job"])
    _replay_pending.update(state="CANCELLED")
    return dict(_replay_pending)


@app.post("/api/replay/control")
def replay_control(body: ReplayControlIn) -> dict:
    info = runner.info
    day = info.get("replay_day")
    if info.get("mode") != "replay" or not day:
        raise HTTPException(409, "No replayed day is open. Pick a day on the Replay page first.")
    now_ms = runner.platform.now_ms if runner.platform is not None else 0
    now_ms = now_ms or _ist_ms(day, "09:15") - 1        # nothing played yet: the clock stands at the open
    finished = info.get("state") in ("FINISHED", "STOPPED", "FAILED")
    try:
        if body.action == "restart":
            _start_day(day, float(runner.ctl.get("speed") or info.get("speed") or 0), paused=True)
            return replay_state()
        if body.action in ("step", "seek"):
            if body.action == "step":
                tgt = now_ms + int(max(0.1, body.minutes or 1.0) * 60_000)
                tgt -= tgt % 60_000             # end of the next whole minute bar
                tgt += 59_999
            else:
                if not body.time:
                    raise ValueError("time (HH:MM) is required to jump")
                tgt = _ist_ms(day, body.time)
            if tgt < now_ms or finished:
                # Replays run forward only: going back (or past the end) re-opens the day at that time.
                _start_day(day, float(runner.ctl.get("speed") or info.get("speed") or 0), paused=True,
                           start_at_ms=tgt)
                return replay_state()
            runner.control(body.action, target_ms=tgt)
        elif body.action == "play" and finished:
            raise ValueError("The day has finished. Press Restart or jump to a time.")
        else:
            runner.control(body.action, speed=body.speed)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return replay_state()


def _replay_analysis() -> dict:
    from ..research import replay_analysis as ra
    info = runner.info
    if info.get("mode") != "replay" or not info.get("replay_day") or runner.platform is None:
        raise HTTPException(409, "No replayed day is open. Pick a day on the Replay page first.")
    with runner.lock:
        return ra.analyse(runner.platform, info["replay_day"],
                          info.get("fidelity") or replay_calendar.fidelity_of(info.get("day_source")))


def _export_replay_analysis() -> dict:
    from ..research import replay_analysis as ra
    res = _replay_analysis()
    folder = DATA_DIR / "csv" / "replay" / res["day"]
    files = ra.export_csv(res, folder)
    return {"folder": str(folder), "files": files}


@app.get("/api/replay/analysis")
def replay_analysis() -> dict:
    """Complete trade analysis of the replayed day up to the replay clock (UNVALIDATED research)."""
    return _replay_analysis()


@app.post("/api/replay/analysis/export")
def replay_analysis_export() -> dict:
    return _export_replay_analysis()


@app.get("/api/replay/state")
def replay_state() -> dict:
    """Replay clock, progress, controls and the fidelity of the open day."""
    info = runner.info
    day = info.get("replay_day")
    out: dict[str, Any] = {"pending": dict(_replay_pending) if _replay_pending else None,
                           "active": info.get("mode") == "replay" and bool(day), "state": info.get("state"),
                           "label": info.get("label"), "mode": info.get("mode"), "auto": bool(info.get("auto"))}
    if not out["active"]:
        return out
    p = runner.platform
    now_ms = p.now_ms if p is not None else 0
    o, c = _ist_ms(day, "09:15"), _ist_ms(day, "15:30")
    man = load_manifest(runner.session_dir) if runner.session_dir is not None else {}
    ctl = runner.ctl
    out.update(day=day, fidelity=info.get("fidelity") or replay_calendar.fidelity_of(info.get("day_source")),
               day_source=info.get("day_source"), clock_ms=now_ms or None,
               clock_ist=ist_iso(now_ms) if now_ms else None,
               progress=round(min(1.0, max(0.0, (now_ms - o) / (c - o))), 4) if now_ms else 0.0,
               paused=bool(ctl.get("paused")),
               seeking=ctl.get("target_ms") is not None,
               speed=ctl.get("speed", info.get("speed")), session=runner.session_dir.name if runner.session_dir else None,
               modelled_spreads=bool(man.get("modelled_spreads")), content=man.get("content"),
               notes=man.get("notes") or [], note=info.get("replay_note"),
               greeks="DhanHQ" if info.get("day_source") == "RECORDED" else "MODELLED (Black-76 from DhanHQ IV)",
               bid_ask="REAL (recorded)" if info.get("day_source") == "RECORDED" else "MODELLED")
    return out


from ..datalib.keeper import HistoryKeeper  # noqa: E402

history_keeper = HistoryKeeper(DATA_DIR, ENV_FILE, lambda us, f, t: history_days.start(us, f, t),
                               on_update=lambda: _maybe_lastday())


class OracleWFIn(BaseModel):
    underlying: str
    candidates: list[int] | None = None
    val_days: int = 20
    test_days: int = 20
    embargo: int = 0


_WF: dict[str, Any] = {"pool": None, "futures": {}}
WF_ROOT = DATA_DIR / "oracle" / "research"


@app.post("/api/oracle_research/walk_forward", dependencies=[Depends(_local_only)])
def oracle_wf_start(body: OracleWFIn) -> dict:
    """ORACLE walk-forward on the index 1-minute history (ORACLE-TECH-001 v2.0 Part XII). Runs in a separate
    process so the app stays responsive. Research only; nothing is promoted."""
    from concurrent.futures import ProcessPoolExecutor
    from ..p06_oracle.replay import run_from_csv
    u = body.underlying.upper()
    if u not in ("NIFTY", "BANKNIFTY"):
        raise HTTPException(400, "underlying must be NIFTY or BANKNIFTY")
    if any(not f.done() for f in _WF["futures"].values()):
        raise HTTPException(409, "a walk-forward run is already going; wait for it to finish")
    cands = tuple(sorted({max(5, min(int(c), 500)) for c in (body.candidates or [20, 60, 120])}))
    cfg = {"candidates": cands, "val_days": max(5, min(body.val_days, 60)), "test_days": max(5, min(body.test_days, 60)),
           "embargo": max(0, min(body.embargo, 10))}
    rid = time.strftime("%Y%m%d_%H%M%S") + "_" + u
    out = WF_ROOT / rid
    out.mkdir(parents=True, exist_ok=True)
    (out / "progress.json").write_text('{"note": "starting", "done": 0, "total": 1}', encoding="utf-8")
    if _WF["pool"] is None:
        import multiprocessing as _mp
        _WF["pool"] = ProcessPoolExecutor(max_workers=1, mp_context=_mp.get_context("spawn"))  # spawn: no inherited sockets or locks
    csvp = DATA_DIR / "csv" / "history" / "rolling" / f"{u}_1min.csv"
    _WF["futures"][rid] = _WF["pool"].submit(run_from_csv, u, str(csvp), str(out), cfg)
    return {"id": rid, "state": "RUNNING", "config": {**cfg, "candidates": list(cands)}}


def _wf_registry():
    from ..p06_oracle.governance import Registry
    return Registry(DATA_DIR / "oracle")


def _wf_state(rid: str) -> str:
    f = _WF["futures"].get(rid)
    man = WF_ROOT / rid / "manifest.json"
    if man.exists():
        try:
            return "FAILED" if json.loads(man.read_text(encoding="utf-8")).get("status") == "FAILED" else "FINISHED"
        except ValueError:
            return "FAILED"
    if f is not None and not f.done():
        return "RUNNING"
    return "INTERRUPTED"


@app.get("/api/oracle_research/walk_forward")
def oracle_wf_list() -> dict:
    runs = []
    if WF_ROOT.exists():
        for d in sorted(WF_ROOT.iterdir(), reverse=True)[:30]:
            if not d.is_dir():
                continue
            st = _wf_state(d.name)
            row = {"id": d.name, "state": st}
            try:
                row["progress"] = json.loads((d / "progress.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            if st == "FINISHED":
                try:
                    r = json.loads((d / "results.json").read_text(encoding="utf-8"))
                    _wf_registry().add_run(d.name, r)      # challengers + evidence (idempotent)
                    row.update(underlying=r["underlying"], grade=r["grade"], folds=len(r["folds"]), days=r["n_days"],
                               first_day=r["first_day"], last_day=r["last_day"])
                except (OSError, ValueError, KeyError):
                    pass
            elif st == "FAILED":
                try:
                    row["error"] = json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("error")
                except (OSError, ValueError):
                    pass
            runs.append(row)
    return {"runs": runs, "decision_use": False}


@app.get("/api/oracle_research/walk_forward/{rid}")
def oracle_wf_get(rid: str) -> dict:
    if "/" in rid or "\\" in rid or ".." in rid:
        raise HTTPException(400, "bad id")
    p = WF_ROOT / rid / "results.json"
    if not p.exists():
        raise HTTPException(404, "no finished run with that id")
    r = json.loads(p.read_text(encoding="utf-8"))
    try:
        r["manifest"] = json.loads((WF_ROOT / rid / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    r["decision_use"] = False
    return r


class HorizonsIn(BaseModel):
    underlying: str = "NIFTY"
    horizons: list[int] | None = None
    train_days: int = 120
    test_days: int = 20
    embargo: int = 1


HZ_ROOT = DATA_DIR / "oracle" / "horizons"


@app.post("/api/oracle_research/horizons", dependencies=[Depends(_local_only)])
def oracle_hz_start(body: HorizonsIn) -> dict:
    """Multi-horizon ORACLE heads (1M-60M architecture, 5 Dec): walk-forward with embargo and an untouched
    holdout, in a separate process. Default heads 5M and 15M (the build order). Research only."""
    from concurrent.futures import ProcessPoolExecutor
    from ..p06_oracle.horizons import BUILD_ORDER, HORIZONS, run_from_csv
    u = body.underlying.upper()
    if u not in ("NIFTY", "BANKNIFTY"):
        raise HTTPException(400, "underlying must be NIFTY or BANKNIFTY")
    if any(not f.done() for f in _WF["futures"].values()):
        raise HTTPException(409, "a research run is already going; wait for it to finish")
    hs = [h for h in (body.horizons or list(BUILD_ORDER[:2])) if h in HORIZONS]
    cfg = {"horizons": hs, "train_days": max(20, min(body.train_days, 500)), "test_days": max(5, min(body.test_days, 60)),
           "embargo": max(0, min(body.embargo, 10)), "holdout_frac": 0.15}
    rid = time.strftime("%Y%m%d_%H%M%S") + "_" + u
    out = HZ_ROOT / rid
    out.mkdir(parents=True, exist_ok=True)
    (out / "progress.json").write_text('{"note": "starting", "done": 0, "total": 1}', encoding="utf-8")
    if _WF["pool"] is None:
        import multiprocessing as _mp
        _WF["pool"] = ProcessPoolExecutor(max_workers=1, mp_context=_mp.get_context("spawn"))
    csvp = DATA_DIR / "csv" / "history" / "rolling" / f"{u}_1min.csv"
    _WF["futures"]["hz_" + rid] = _WF["pool"].submit(run_from_csv, u, str(csvp), str(out), cfg)
    return {"id": rid, "state": "RUNNING", "config": cfg}


@app.get("/api/oracle_research/horizons")
def oracle_hz_list() -> dict:
    import importlib.util
    from ..p06_oracle.horizons import BUILD_ORDER, RESEARCH_RANGE
    runs = []
    if HZ_ROOT.exists():
        for d in sorted(HZ_ROOT.iterdir(), reverse=True)[:20]:
            if not d.is_dir():
                continue
            row: dict[str, Any] = {"id": d.name}
            try:
                row["progress"] = json.loads((d / "progress.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            f = _WF["futures"].get("hz_" + d.name)
            res = d / "results.json"
            if res.exists():
                try:
                    r = json.loads(res.read_text(encoding="utf-8"))
                    row["state"] = "FAILED" if r.get("status") == "FAILED" else "FINISHED"
                    row["result"] = r
                except ValueError:
                    row["state"] = "FAILED"
            else:
                row["state"] = "RUNNING" if (f is not None and not f.done()) else "INTERRUPTED"
            runs.append(row)
    return {"runs": runs, "build_order": [f"{h}M" for h in BUILD_ORDER],
            "research_range_pct": {f"{h}M": v for h, v in RESEARCH_RANGE.items()},
            # find_spec only looks for the package: importing LightGBM (and scikit-learn for its OpenMP DLL) on a
            # page poll took over 20 s on Manoj's PC while a replay ran (7 Dec 2026). Training imports it as before.
            "lightgbm": "installed" if importlib.util.find_spec("lightgbm") else "NOT INSTALLED (awaiting approval)",
            "decision_use": False}


@app.get("/api/oracle_research/registry")
def oracle_registry() -> dict:
    """Champion, challengers with their walk-forward evidence, and promotion requests. No automatic promotion."""
    return _wf_registry().view()


class PromoteIn(BaseModel):
    run_id: str
    model: str
    note: str = ""


@app.post("/api/oracle_research/registry/request", dependencies=[Depends(_local_only)])
def oracle_registry_request(body: PromoteIn) -> dict:
    try:
        return _wf_registry().request(body.run_id, body.model, "local user", body.note)
    except ValueError as e:
        raise HTTPException(400, str(e))


def _learning_loop(stop: threading.Event) -> None:
    """Weekly evaluation (spec 29.2): after Friday's close, run a fresh walk-forward per index once a week.
    Off with QE_ORACLE_WEEKLY=0. Results only add challengers; nothing is promoted."""
    from datetime import datetime as _dt
    from ..datalib.market_hours import IST as _IST
    while not stop.wait(1800):
        try:
            n = _dt.now(_IST)
            if n.weekday() != 4 or (n.hour, n.minute) < (16, 30):
                continue
            tag = n.strftime("%Y%m%d")
            done = {d.name[:8] for d in WF_ROOT.iterdir()} if WF_ROOT.exists() else set()
            if tag in done or any(not f.done() for f in _WF["futures"].values()):
                continue
            for u in ("NIFTY", "BANKNIFTY"):
                while any(not f.done() for f in _WF["futures"].values()):
                    if stop.wait(60):
                        return
                oracle_wf_start(OracleWFIn(underlying=u))
        except Exception:  # noqa: BLE001  the learning loop must never affect the app
            logging.getLogger("qe").exception("weekly ORACLE evaluation failed")


_learning_stop = threading.Event()


class HistoryAutoIn(BaseModel):
    enabled: bool | None = None
    days: int | None = None
    index_days: int | None = None
    backtest_days: bool | None = None
    underlyings: list[str] | None = None


@app.get("/api/datalib/history_auto")
def history_auto_status() -> dict:
    """Rolling history store: settings, last update, and the 1-minute files it keeps."""
    return history_keeper.status()


@app.post("/api/datalib/history_auto", dependencies=[Depends(_local_only)])
def history_auto_save(body: HistoryAutoIn) -> dict:
    history_keeper.save(**{k: v for k, v in body.model_dump().items() if v is not None})
    return history_keeper.status()


@app.post("/api/datalib/history_auto/run", dependencies=[Depends(_local_only)])
def history_auto_run() -> dict:
    """Update now (fetches only what is missing)."""
    threading.Thread(target=lambda: history_keeper.run_once(force=True), daemon=True, name="history-keeper-now").start()
    return history_keeper.status()



# ---- Automatic live start: the app runs the DhanHQ recorder in market hours and follows it ----
from ..datalib.live_supervisor import LiveSupervisor  # noqa: E402


def _follow_live() -> str | None:
    """Follow today's newest recording. When the app already follows it, nothing is restarted: a restart would drop
    the engine's open paper positions."""
    with runner.start_lock:                       # waits for a start that is still in progress
        rec = _latest_recording(DATA_DIR)
        i = runner.info
        if rec is not None and i.get("mode") == "live" and i.get("state") == "RUNNING" and runner.session_dir == rec:
            return None
        try:
            runner.start(RunRequest(mode="live"))
        except HTTPException as e:
            return str(e.detail)
        runner.info["auto"] = True
    return None


def _latest_recording(d: Path) -> Path | None:
    from ..p01_acquisition.live_source import latest_recording
    return latest_recording(d, _today())


live_supervisor = LiveSupervisor(APP_ROOT, DATA_DIR, ENV_FILE, lambda: runner.info, _follow_live, _latest_recording)


@app.get("/api/live_status")
def live_status_ep() -> dict:
    """Why the app is or is not on real-time DhanHQ data, and the recorder it runs."""
    from ..config import CARRY_NOTES
    return {**live_supervisor.status(), "run": {k: runner.info.get(k) for k in ("mode", "state", "label", "auto")},
            "data_dir": str(DATA_DIR), "install_notes": CARRY_NOTES}


@app.post("/api/live/recorder/start", dependencies=[Depends(_local_only)])
def live_recorder_start() -> dict:
    """Start the DhanHQ recorder now (market data only) and follow it."""
    live_supervisor.manual_start()
    return live_status_ep()


@app.post("/api/live/recorder/stop", dependencies=[Depends(_local_only)])
def live_recorder_stop() -> dict:
    """Ask the recorder to save and stop; it is not restarted by itself today."""
    live_supervisor.stop_recorder()
    return live_status_ep()


@app.post("/api/live/follow", dependencies=[Depends(_local_only)])
def live_follow() -> dict:
    """Switch the screens to the recording in progress."""
    err = _follow_live()
    if err:
        raise HTTPException(409, err)
    live_supervisor.tick()
    return live_status_ep()


@app.post("/api/live/rebuild", dependencies=[Depends(_local_only)])
def live_rebuild() -> dict:
    """Rebuild today from 09:15 (DhanHQ minute candles + all of today's recordings), then follow live."""
    err = _rebuild_live("requested")
    if err:
        raise HTTPException(409, err)
    return {"ok": True, "run": runner.info}


# ---- real-time commentary -----------------------------------------------------
from . import live_commentary as lcm  # noqa: E402


@app.get("/api/commentary/{topic}")
def commentary_ep(topic: str, underlying: str = "NIFTY") -> dict:
    """Plain-language reading of an analysis page, rebuilt from the current numbers on each call."""
    if topic not in lcm.TOPICS:
        raise HTTPException(404, f"topic must be one of {lcm.TOPICS}")
    u = underlying.upper()
    getters = {"regime": regime, "strategy": strategy, "status": status, "execution": execution,
               "analytics": analytics_ep, "learning": learning, "market": market, "markets": board_markets,
               "intermarket": intermarket_ep, "portfolio": portfolio_ep,
               f"options:{u}": lambda: options_ep(u), f"options_history:{u}": lambda: options_history_ep(u),
               f"scalping:{u}": lambda: scalping_ep(u), f"patterns:{u}": lambda: patterns_ep(u, 1),
               f"pcr:{u}": lambda: pcr_ep(u), "calendar": context_calendar, "news": lambda: context_news(None, None, 60), "feed": feed}
    cache: dict[str, Any] = {}

    def src(key: str) -> Any:
        if key == "now_ms":
            p = runner.platform
            return getattr(p, "now_ms", None) or int(time.time() * 1000)
        if key not in cache:
            fn = getters.get(key)
            try:
                cache[key] = fn() if fn else None
            except HTTPException:
                cache[key] = None
            except Exception:  # noqa: BLE001
                log.exception("commentary source %s failed", key)
                cache[key] = None
        return cache[key]

    out = lcm.build(topic, u, src)
    if runner.info.get("catching_up"):
        f = runner.feed
        behind = round((f.get("behind_ms") or 0) / 60000)
        out["lines"].insert(0, lcm.L("Catching up", f"The app started mid-session and is reading this morning's recording "
                                        f"({behind} min behind real time). Charts and regime fill in as it goes; "
                                        f"no trades are taken until it is live.", "warn"))
    out["mode"] = runner.info.get("mode")
    out["state"] = runner.info.get("state")
    return out


# ---- static dashboard -----------------------------------------------------------
if FRONTEND_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")


def _last_index_value(u: str) -> dict | None:
    """Newest REAL index value on disk or in the REST cache when the running session has no tick for `u`
    (10 Dec 2026, Manoj: outside market hours show the last available value with its time and source, not NO DATA).
    Candidates: the DhanHQ REST market quote (fresh or last saved CSV) and the last bar of the rolling
    DhanHQ 1-minute history. The newest one wins. Display only."""
    from ..datalib import index_day
    cands: list[dict] = []
    q = dhan_quotes.cache or {}
    row = (q.get("rows") or {}).get(u) or {}
    ts = q.get("fetched_ms") if q.get("status") == "OK" else q.get("saved_ms") if q.get("status") == "SAVED" else None
    if row.get("last") and ts:
        cands.append({"value": float(row["last"]), "ms": int(ts), "change_pct": row.get("change_pct"),
                      "source": "DhanHQ REST market quote" + (" (last saved)" if q.get("status") == "SAVED" else "")})
    p = index_day.rolling_path(DATA_DIR, u)
    try:
        if p.exists():
            with open(p, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 4096))
                lines = [x for x in fh.read().decode("utf-8", "replace").splitlines() if x.strip()]
            parts = lines[-1].split(",") if lines else []
            if len(parts) >= 6 and parts[1].isdigit():
                cands.append({"value": float(parts[5]), "ms": int(parts[1]) * 1000 + 59_000,
                              "source": "DhanHQ 1-minute history (last bar close)"})
    except (OSError, ValueError):
        pass
    return max(cands, key=lambda c: c["ms"]) if cands else None


_HELD_CACHE: dict[str, list[str] | None] = {}


def _session_underlyings() -> list[str] | None:
    """Indices (NIFTY / BANKNIFTY) the running session's universe actually holds; None when not known.
    A history day built for one index (sessions/<day>_HIST_BANKNIFTY) holds only that index."""
    sdir = runner.session_dir
    if sdir is None:
        return None
    key = str(sdir)
    if key not in _HELD_CACHE:
        held: list[str] | None = None
        try:
            ids = set(load_universe(sdir))
            held = [u for u in ("NIFTY", "BANKNIFTY") if f"NSE_IDX_{u}" in ids]
        except Exception:  # noqa: BLE001
            held = None
        _HELD_CACHE[key] = held
    return _HELD_CACHE[key]


def _freshness_session_open(now_ist: datetime) -> bool:
    from ..datalib.market_hours import is_trading_day
    return is_trading_day(now_ist.date()) and (9, 15) <= (now_ist.hour, now_ist.minute) < (15, 30)


@app.get("/api/freshness")
def freshness_ep() -> dict:
    """How current each data source is that the screens use (7 Dec 2026: "ensure the latest info is used").
    One row per source: what it feeds, when it last updated, how old that is, and OK / STALE / OLD DAY / OFF."""
    from ..datalib.market_hours import IST, is_trading_day
    now = time.time()
    now_ist = datetime.now(IST)
    today = now_ist.date().isoformat()
    session_open = _freshness_session_open(now_ist)
    info = runner.info
    mode = info.get("mode")
    live = mode == "live" and info.get("state") in ("RUNNING", "WAITING")
    rows: list[dict[str, Any]] = []

    def add(source: str, feeds: str, ms: int | None, limit_s: float | None, note: str = "", status: str | None = None) -> None:
        age = round(now - ms / 1000, 1) if ms else None
        if status is None:
            if ms is None:
                status = "NO DATA"
            elif datetime.fromtimestamp(ms / 1000, IST).date().isoformat() != today and session_open:
                status = "OLD DAY"
            elif limit_s is not None and session_open and age is not None and age > limit_s:
                status = "STALE"
            else:
                status = "OK"
        rows.append({"source": source, "feeds": feeds, "last_ms": ms, "last_ist": ist_iso(ms) if ms else None,
                     "age_s": age, "status": status, "note": note})

    day_shown = info.get("replay_day") or (today if live else runner.session_dir.name if runner.session_dir else None)
    screens = ("LIVE (today)" if live else f"{'last market day' if info.get('auto') else 'replay'} {day_shown}" if mode == "replay"
               else (mode or "nothing").upper())
    f = feed()
    add("Screens (engine session)", "every chart, signal, strategy, ORACLE and paper trade", f.get("last_data_ms"),
        60 if live else None, screens + (f" · catching up {f.get('catchup_pct')}%" if f.get("catching_up") else ""),
        status=("OK" if live and not f.get("catching_up") else "CATCHING UP" if live else "OLD DAY" if session_open else "OK"))
    p = runner.platform
    if p is not None:
        with runner.lock:
            h = p.cvmd.health(p.now_ms)
            chains = dict(p.cvmd.chains)
        held = _session_underlyings()
        for u in p.underlyings:
            age = (h.get(u) or {}).get("age_ms")
            ms = int(p.now_ms - age) if age is not None and p.now_ms else None
            why = ("not in this session: the day being shown holds " + ", ".join(held) + " only"
                   if held is not None and u not in held else "no tick for this index in the running session")
            if ms is None:
                # No tick in the running session. Show the last REAL value on disk with its time and source
                # (status LAST AVAILABLE); in market hours this stays NO DATA because live data must be today's.
                lv = _last_index_value(u)
                if lv:
                    rows_before = len(rows)
                    add(f"{u} index ticks", "charts, indicators, regime, features", lv["ms"], None,
                        f"{why}. Last real value {lv['value']:,.2f} · {lv['source']}",
                        status="NO DATA" if session_open else "LAST AVAILABLE")
                    rows[rows_before]["value"] = lv["value"]
                else:
                    add(f"{u} index ticks", "charts, indicators, regime, features", None, None,
                        f"{why}; no saved value on disk either")
            else:
                add(f"{u} index ticks", "charts, indicators, regime, features", ms, 30 if live else None,
                    ", ".join((h.get(u) or {}).get("reasons") or []))
            cs = [c for (uu, _e), c in chains.items() if uu == u]
            last = max((c.captured_ms for c in cs), default=None)
            if last is None:
                lc = None
                try:
                    lc = last_chains.get(u)
                except Exception:  # noqa: BLE001
                    lc = None
                if lc and lc.get("as_of_ms"):
                    add(f"{u} option chain", "options analytics, Greeks, strategy candidates, payoff", int(lc["as_of_ms"]), None,
                        f"{why}. Last real chain: {lc.get('source', 'DhanHQ option chain')}"
                        + (f" · expiry {lc['expiry']}" if lc.get("expiry") else ""),
                        status="NO DATA" if session_open else "LAST AVAILABLE")
                else:
                    add(f"{u} option chain", "options analytics, Greeks, strategy candidates, payoff", None, None,
                        f"{why}; no saved chain on disk either")
            else:
                add(f"{u} option chain", "options analytics, Greeks, strategy candidates, payoff", last, 120 if live else None,
                    f"{len(cs)} expiries")
    q = dhan_quotes.cache or {}
    add("DhanHQ REST quotes", "India tiles (NIFTY, BANK NIFTY, SENSEX, VIX)", q.get("fetched_ms") if q.get("status") == "OK" else q.get("saved_ms"),
        180, q.get("message") or q.get("status") or "not fetched yet", status=None if q.get("status") in ("OK", "SAVED") else ("OFF" if q else "NO DATA"))
    ctx = context.markets_view()
    ym = [r.get("received_ms") for r in ctx.get("markets", []) if r.get("received_ms")]
    add("Yahoo Finance (global markets)", "timezone dashboard, futures, currencies, commodities (context only)",
        max(ym) if ym else None, 600, f"{len(ym)} of {len(ctx.get('markets', []))} symbols", status=None if ym else "NO DATA")
    try:
        hk = history_keeper.status()
        lasts = [x.get("last") for x in hk.get("files", []) if x.get("last")]
        last = max(lasts) if lasts else None
        rows.append({"source": "Rolling 1-minute history (DhanHQ)", "feeds": "last-market-day view, backtests, ORACLE training",
                     "last_ms": None, "last_ist": last, "age_s": None, "note": "updated after each close (15:45 IST)",
                     "status": "OK" if last else "NO DATA"})
    except Exception:  # noqa: BLE001
        pass
    worst = next((s for s in ("OLD DAY", "STALE", "CATCHING UP", "NO DATA") if any(r["status"] == s for r in rows)), "OK")
    return {"now_ist": ist_iso(int(now * 1000)), "session_open": session_open, "screens": screens, "overall": worst, "rows": rows,
            "rule": "During market hours every engine source must be from today: OLD DAY means the screens still show an earlier "
                    "day (live data not followed yet); STALE means no update within the limit shown. Outside market hours "
                    "the last market day is shown until the next open."}


@app.post("/api/trades/{trade_id}/exit", dependencies=[Depends(_local_only)])
def manual_exit_ep(trade_id: str) -> dict:
    """Manual exit of an open PAPER position (8 Dec 2026). Places the paper exit order at once; it fills at the
    executable bid like any other exit. Live execution stays locked."""
    with runner.lock:
        p = runner.p()
        err = p.manual_exit(trade_id)
        if err:
            raise HTTPException(409, err)
        t = p.trades[trade_id]
        log.info("Manual paper exit requested for trade %s", trade_id)
        return {"ok": True, "trade_id": trade_id, "status": t.status, "exit_reason": t.position.exit_reason}


@app.get("/api/journal")
def journal_ep() -> dict:
    """Trading journal (7 Dec 2026): every paper trade of the running session with entry and exit times and prices,
    stop, target, each ratchet step, gross P&L, costs and net P&L, and the 10-second marks for its chart."""
    from ..journal_book.rows import ratchet_index, trade_row
    with runner.lock:
        p = runner.p()
        rat = ratchet_index(p)
        rows = [r for r in (trade_row(p, t, rat) for t in p.trades.values()) if r is not None]
        for r in rows:
            r.pop("entry_snapshot", None)
        rows.sort(key=lambda r: r["entry_ms"] or 0)
        closed = [r for r in rows if r["net_pnl"] is not None]
        tot = {"trades": len(rows), "closed": len(closed), "wins": sum(1 for r in closed if r["net_pnl"] > 0),
               "gross": round(sum(r["gross_pnl"] or 0 for r in closed), 2), "costs": round(sum(r["costs"] or 0 for r in closed), 2),
               "net": round(sum(r["net_pnl"] for r in closed), 2)}
        return {"session": runner.info.get("label"), "mode": runner.info.get("mode"), "day": runner.info.get("replay_day"),
                "totals": tot, "trades": rows, "decision_use": False,
                "note": "Paper trades only. Values are per unit of the position (premium, net of legs); P&L is in rupees for the "
                        "filled quantity. Locked P&L = (ratchet stop − entry) × quantity, before costs."}


# ---------------------------------------------------------------- saved trade journal (Manoj, 8 Dec 2026)
# Trading › Trading Journal: Executive, Analytics, Trade Review, Daily notes, Formulas, Schema. Files under
# <data>/journal/ (no database server). Paper trades only; live execution stays locked.
from ..journal_book.store import JournalStore  # noqa: E402
from ..journal_book import service as jsvc  # noqa: E402
from ..journal_book import formulas as jformulas  # noqa: E402

journal_store = JournalStore(DATA_DIR / "journal")
_IST = timezone(timedelta(hours=5, minutes=30))


def _jbook() -> jsvc.Book:
    cfg = get_config()
    return jsvc.Book(journal_store, dict(cfg.risk), dict(cfg.contract), current_run=_journal_run["key"])


_journal_run: dict[str, Any] = {"key": None}


def _journal_hook(platform: Platform, mode: str, session: str | None, label: str, modelled: bool, simulated: bool) -> None:
    """Save every paper trade of a run on real or recorded/history data to <data>/journal/ as it happens: on entry,
    on each ratchet step, every 30 s while open, and on close (8 Dec 2026: a restart must never lose a trade).
    Simulated (synthetic) runs are never saved."""
    try:
        platform.journal_iv_rank = last_chains.iv.rank
    except Exception:  # noqa: BLE001
        platform.journal_iv_rank = None
    src = None if simulated else jsvc.source_of(mode, session, modelled)
    run_key = f"{os.getpid()}-{time.time_ns()}"
    _journal_run["key"] = run_key
    if src is None:
        platform.on_trade_closed = platform.on_trade_update = platform.on_event = None
        return
    from ..journal_book.rows import ratchet_index, trade_row

    def save(t) -> None:
        row = trade_row(platform, t, ratchet_index(platform))
        if row is not None:
            journal_store.save_trade(row, src, label, platform.session_date.isoformat(), run_key)
    platform.on_trade_closed = save
    platform.on_trade_update = save
    platform.on_journal_retry = journal_store.retry_csvs
    try:
        journal_store.refresh()
    except OSError:
        log.exception("the saved trades could not be backed up at the start of the run")

    def event(kind: str, rec: dict) -> None:
        journal_store.append_event(platform.session_date.isoformat(),
                                   {**rec, "kind": kind, "run_key": run_key, "source": src, "session": label})
    platform.on_event = event


def _today() -> str:
    return datetime.now(_IST).date().isoformat()


def _open_rows(source: str) -> list[dict]:
    """Open positions of the running session, when that session belongs to the chosen source."""
    from ..journal_book.rows import ratchet_index, trade_row
    p = runner.platform
    if p is None:
        return []
    src = jsvc.source_of(runner.info.get("mode"), getattr(runner.session_dir, "name", None))
    if src is None or src not in jsvc.SOURCES.get(source, ()):
        return []
    with runner.lock:
        rat = ratchet_index(p)
        out = []
        for t in list(p.trades.values()):
            if t.status in ("OPEN", "EXITING"):
                r = trade_row(p, t, rat)
                if r is not None:
                    out.append({**r, "source": src, "day": p.session_date.isoformat(), "session": runner.info.get("label")})
        return out


@app.get("/api/jbook/counts")
def jbook_counts() -> dict:
    h = journal_store.health()
    unsaved = dict(runner.platform.journal_unsaved) if runner.platform is not None else {}
    return {"counts": _jbook().counts(), "folder": str(DATA_DIR / "journal"),
            "saving": {**h, "ok": h["ok"] and not unsaved, "unsaved_trades": unsaved}}


@app.get("/api/jbook/executive")
def jbook_executive(source: str = "live") -> dict:
    return _jbook().executive(source, _today(), _open_rows(source), jsvc.load_oracle(DATA_DIR))


@app.get("/api/jbook/analytics")
def jbook_analytics(source: str = "live", period: str = "all") -> dict:
    return _jbook().analytics(source, period, _today(), jsvc.load_oracle(DATA_DIR))


@app.get("/api/jbook/trades")
def jbook_trades(source: str = "live", period: str = "all") -> dict:
    from ..journal_book import metrics as jm
    b = _jbook()
    opn = [jm.enrich(r, None) for r in _open_rows(source)]
    ids = {r["trade_id"] for r in opn}
    rows = [r for r in jm.period_filter(b.rows(source), period, _today()) if r["trade_id"] not in ids]
    return {"trades": [b._light(r) for r in sorted(opn + rows, key=lambda r: r.get("entry_ms") or 0, reverse=True)],
            "counts": b.counts(), "grades": jformulas.GRADES}


def _review360(source: str, period: str) -> dict:
    from ..journal_book import metrics as jm
    from ..journal_book import review360 as r360
    b = _jbook()
    opn = _open_rows(source)
    ids = {r["trade_id"] for r in opn}
    rows = [r for r in jm.period_filter(b.rows(source), period, _today()) if r["trade_id"] not in ids]
    return r360.review_all(rows + opn)


@app.get("/api/jbook/review360")
def jbook_review360(source: str = "all", period: str = "all") -> dict:
    """360-degree review of every journal trade (9 Dec 2026): identity, timing, market, regime, signal, option,
    plan, path, outcome and rule-based diagnosis tags. Also written to <data>/journal/review360.csv."""
    from ..journal_book import review360 as r360
    out = _review360(source, period)
    try:
        (DATA_DIR / "journal").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "journal" / "review360.csv").write_text(r360.to_csv(out["trades"]), encoding="utf-8")
        out["csv_file"] = str(DATA_DIR / "journal" / "review360.csv")
    except OSError as e:
        out["csv_file_error"] = str(e)
    return out


@app.get("/api/jbook/daily_report")
def jbook_daily_report(source: str = "all", day: str | None = None) -> dict:
    """Consolidated report per trading day (Manoj, 9 Dec 2026): every day in one table, and the chosen day's
    summary, breakdowns, ratchet behaviour and trades. Built from the 360-degree review; rule-based."""
    from ..journal_book import metrics as jm
    from ..journal_book import review360 as r360
    b = _jbook()
    opn = _open_rows(source)
    ids = {r["trade_id"] for r in opn}
    return r360.daily_report([r for r in b.rows(source) if r["trade_id"] not in ids] + opn, day)


@app.get("/api/jbook/review360.csv")
def jbook_review360_csv(source: str = "all", period: str = "all", day: str | None = None) -> Response:
    from ..journal_book import review360 as r360
    rows = _review360(source, period)["trades"]
    if day:
        rows = [r for r in rows if r["id"]["day"] == day]
        period = day
    return Response(r360.to_csv(rows), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="trade-review-360-{source}-{period}.csv"'})


def _live_rows(source: str) -> list[dict]:
    """Every trade of the running session (open and closed), built fresh from the engine, when that session belongs
    to the chosen source. These replace their saved copies, which can be up to 30 s old."""
    from ..journal_book.rows import ratchet_index, trade_row
    p = runner.platform
    if p is None:
        return []
    src = jsvc.source_of(runner.info.get("mode"), getattr(runner.session_dir, "name", None))
    if src is None or src not in jsvc.SOURCES.get(source, ()):
        return []
    with runner.lock:
        rat = ratchet_index(p)
        out = []
        for t in list(p.trades.values()):
            r = trade_row(p, t, rat)
            if r is not None:
                out.append({**r, "source": src, "day": p.session_date.isoformat(), "session": runner.info.get("label"),
                            "run_key": _journal_run["key"]})
        return out


def _trading_rows(source: str, period: str = "all", day: str | None = None) -> list[dict]:
    from ..journal_book import metrics as jm
    b = _jbook()
    live = _live_rows(source)
    ids = {r["trade_id"] for r in live}
    rows = [r for r in b.rows(source) if r["trade_id"] not in ids] + [b._mark(r) for r in live]
    rows = jm.period_filter(rows, period, _today()) if not day else [r for r in rows if r.get("day") == day]
    return rows


def _quote_limits() -> dict:
    prof = get_config().cvmd["profiles"]
    return {"ENTRY": prof["DQ-07"]["max_age_ms"], "EXIT": prof["DQ-09"]["max_age_ms"]}


def _reconciliation(source: str, period: str) -> dict:
    from ..journal_book import reconcile_book as rb
    from ..p07_strategy.costs import order_cost
    cfg = get_config()
    rows = _trading_rows(source, period)
    realised, closed_ids = None, []
    p = runner.platform
    if p is not None and _live_rows(source):
        with runner.lock:
            realised = float(p.risk.book.realised_today)
            closed_ids = [tid for tid, t in p.trades.items() if t.status == "CLOSED"]
    elif p is not None:
        src = jsvc.source_of(runner.info.get("mode"), getattr(runner.session_dir, "name", None))
        if src is not None and src in jsvc.SOURCES.get(source, ()):
            realised = float(p.risk.book.realised_today)
    return rb.reconcile_all(rows, _journal_run["key"], realised, _today(),
                            cost_fn=lambda side, px, q: order_cost(cfg, side, px, q).to_dict(),
                            cost_version=cfg.costs["version"], engine_closed=closed_ids)


@app.get("/api/jbook/reconciliation")
def jbook_reconciliation(source: str = "all", period: str = "all") -> dict:
    """Trading › Reconciliation (9 Dec 2026): per-trade checks (quantity, price, costs, fill ledger vs journal), the
    session total and the cost build-up. Also written to <data>/journal/reconciliation.csv. Paper only: no broker."""
    from ..journal_book import reconcile_book as rb
    out = _reconciliation(source, period)
    try:
        (DATA_DIR / "journal").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / "journal" / "reconciliation.csv").write_text(rb.to_csv(out), encoding="utf-8")
        out["csv_file"] = str(DATA_DIR / "journal" / "reconciliation.csv")
    except OSError as e:
        out["csv_file_error"] = str(e)
    return out


@app.get("/api/jbook/reconciliation.csv")
def jbook_reconciliation_csv(source: str = "all", period: str = "all") -> Response:
    from ..journal_book import reconcile_book as rb
    return Response(rb.to_csv(_reconciliation(source, period)), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="reconciliation-{source}-{period}.csv"'})


def _trading_days(source: str) -> list[str]:
    days = {r.get("day") for r in _jbook().rows(source)} | set(journal_store.event_days())
    if runner.platform is not None:
        days.add(runner.platform.session_date.isoformat())
    return sorted((d for d in days if d), reverse=True)


@app.get("/api/trading/orders")
def trading_orders(source: str = "all", day: str | None = None) -> dict:
    """Trading › Orders & Fills (9 Dec 2026): saved paper orders with their fills, for one day (default: newest)."""
    from ..journal_book import trading as jt
    days = _trading_days(source)
    d = day or (days[0] if days else _today())
    allowed = jsvc.SOURCES.get(source, jsvc.SOURCES["all"])
    unfilled = [e for e in journal_store.events(d) if e.get("kind") == "order" and e.get("source") in allowed]
    out = jt.orders_view(_trading_rows(source, day=d), _quote_limits(), unfilled)
    return {**out, "day": d, "days": days, "source": source}


@app.get("/api/trading/decisions")
def trading_decisions(source: str = "all", day: str | None = None) -> dict:
    """Trading › Entry & Exit Decisions (9 Dec 2026): every 5-minute evaluation (and 10 s re-check / scalp entry) of
    the day with one final outcome, from <data>/journal/decisions/<day>.jsonl, plus each trade's exit timeline."""
    from ..journal_book import trading as jt
    days = _trading_days(source)
    d = day or (days[0] if days else _today())
    allowed = jsvc.SOURCES.get(source, jsvc.SOURCES["all"])
    events = [e for e in journal_store.events(d) if e.get("source") in allowed]
    trades = _trading_rows(source, day=d)
    out = jt.decisions_view(events, trades)
    rc = get_config().ratchet
    return {**out, "day": d, "days": days, "source": source, "saved": bool(events),
            "ratchet": {k: rc.get(k) for k in ("activate_r", "step_r", "step_keep_share", "lock_r", "lock_stop_r", "strong_r", "strong_keep_share") if k in rc} | {"source": "backend/config/qe_config.yaml › ratchet"},
            "exits": [{"trade_id": t["trade_id"], "underlying": t.get("underlying"), "strategy": f"{t.get('strategy_id', '')} {t.get('strategy_name') or ''}".strip(),
                       "status": t.get("status"), "net_pnl": t.get("net_pnl"), "exit_reason": t.get("exit_reason"),
                       "entry_ms": t.get("entry_ms"), "timeline": jt.exit_timeline(t)} for t in sorted(trades, key=lambda x: x.get("entry_ms") or 0, reverse=True)]}


@app.get("/api/jbook/trade/{trade_id}")
def jbook_trade(trade_id: str) -> dict:
    opn = next((r for r in _open_rows("all") if r["trade_id"] == trade_id), None)
    if opn is None and runner.platform is not None and trade_id in runner.platform.trades:
        from ..journal_book.rows import ratchet_index, trade_row
        with runner.lock:
            p = runner.platform
            opn = trade_row(p, p.trades[trade_id], ratchet_index(p))
            if opn is not None:
                opn.update(source="SESSION (not saved)", day=p.session_date.isoformat())
    r = _jbook().trade(trade_id, opn)
    if r is None:
        raise HTTPException(404, "trade not found in the journal or the running session")
    return r


class JAnnotIn(BaseModel):
    fields: dict[str, Any]


@app.post("/api/jbook/trade/{trade_id}/annotate")
def jbook_annotate(trade_id: str, body: JAnnotIn) -> dict:
    return journal_store.annotate(trade_id, body.fields)


@app.get("/api/jbook/daily/{day}")
def jbook_daily_get(day: str) -> dict:
    return journal_store.daily().get(day) or {"date": day}


@app.post("/api/jbook/daily/{day}")
def jbook_daily_set(day: str, body: JAnnotIn) -> dict:
    try:
        date.fromisoformat(day)
    except ValueError:
        raise HTTPException(400, "day must be YYYY-MM-DD")
    return journal_store.set_daily(day, body.fields)


class JShotIn(BaseModel):
    kind: str
    data_url: str


@app.post("/api/jbook/trade/{trade_id}/shot")
def jbook_shot(trade_id: str, body: JShotIn) -> dict:
    try:
        return journal_store.save_shot(trade_id, body.kind, body.data_url)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/jbook/shot/{trade_id}/{file}")
def jbook_shot_file(trade_id: str, file: str) -> FileResponse:
    p = journal_store.shot_path(trade_id, file)
    if p is None:
        raise HTTPException(404, "no such screenshot")
    return FileResponse(p)


@app.get("/api/jbook/reference")
def jbook_reference() -> dict:
    from ..journal_book import metrics as jm
    return {"formulas": jformulas.FORMULAS, "schema": jformulas.SCHEMA, "no_source": jformulas.NO_SOURCE_FIELDS,
            "min": jm.MIN, "folder": str(DATA_DIR / "journal")}


@app.get("/api/jbook/context")
def jbook_context() -> dict:
    """Market context for the journal's Executive screen: the same fields the entry snapshot records, right now."""
    from ..journal_book.snapshot import NO_SOURCE, regime_family
    p = runner.platform
    out: dict[str, Any] = {"no_source": NO_SOURCE, "indices": {}, "session": runner.info.get("label"), "mode": runner.info.get("mode")}
    if p is None:
        out["status"] = "NO SESSION"
        return out
    with runner.lock:
        for u in p.underlyings:
            f = (p.latest_features.get(u) or {})
            ctx = f.get("ctx") or {}
            rg = p.latest_regime.get(u) or {}
            st = ctx.get("structure") if isinstance(ctx.get("structure"), dict) else {}
            try:
                ivr = last_chains.iv.rank(u, ctx.get("atm_iv"))
            except Exception:  # noqa: BLE001
                ivr = {"status": "NOT COMPUTED"}
            out["indices"][u] = {
                "as_of_ms": f.get("as_of_ms"), "regime": rg.get("regime_name"), "regime_code": rg.get("regime_code"),
                "family": regime_family(rg.get("regime_code")), "status": rg.get("status"), "confidence": rg.get("confidence"),
                "band": rg.get("confidence_band"), "maturity": rg.get("maturity"),
                "spot": ctx.get("close"), "vwap": ctx.get("vwap"), "pcr": ctx.get("pcr"), "max_pain": ctx.get("max_pain"),
                "atm_iv": ctx.get("atm_iv"), "iv_rank": ivr, "adx": ctx.get("adx"), "rvol": ctx.get("rvol"),
                "buildup": ctx.get("buildup"), "trend": st.get("trend"), "support": st.get("support"),
                "resistance": st.get("resistance"), "liquidity": ctx.get("liquidity_state"),
                "families": {k: (v or {}).get("F") for k, v in (f.get("families") or {}).items()}, "D": f.get("D"),
            }
    out["status"] = "OK"
    return out
