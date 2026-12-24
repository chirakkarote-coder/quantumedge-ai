"""Go live automatically: when .env holds a DhanHQ token and the market is in session, the app
starts the DhanHQ recorder itself (market data only, no orders) and follows it in real time.

Before this, real-time data needed run.bat option 2; option 1 (or a plain app start) stayed on
a simulated or replayed day all session. Now any start goes live from 09:00 IST on trading days.

Rules:
- Never starts a second recorder: skips while a recording is in progress or while a recorder's
  pid file (data/recorder.pid) points at a live process.
- Only switches the screens to LIVE when the current run was started automatically (or nothing
  is running). A replay or simulation the user picked today is left alone; one picked before
  09:00 IST that day (e.g. left open overnight) gives way to live.
- With run.bat option 2 it waits OPTION2_GRACE_S for that window's recorder, then starts one itself.
- The recorder runs as its own background process, logs to data/logs/recorder_<date>.log, and
  stops itself at 15:50 IST (F&O to 15:45 from 7 Dec 2026); it keeps recording if the app window is closed. "Stop recorder"
  writes data/recorder.stop, which the recorder sees and then saves and exits.
- At most 3 start attempts a day, at least 3 minutes apart (an expired token fails fast).
- QE_AUTO_LIVE=0 in .env or the environment turns all of this off.
- A recorder reads the DhanHQ token once, when it starts. When the token in .env changes while one is
  running (a refreshed token), the app stops that recorder and starts a new one with the new token.
  On 11 Dec 2026 the recorder started at 09:10 with an expired token, the token was refreshed at ~10:10,
  and the old recorder kept failing to connect (about 740 times) with the old one: no live data all morning.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc
from . import market_hours as mh

MAX_ATTEMPTS = 3
RETRY_S = 180
OPTION2_GRACE_S = 150     # run.bat option 2 opens its own recorder window; after this the app starts one itself
LIVE_STATES = ("OPEN", "PRE-OPEN")


def _record_until() -> tuple[int, int]:
    raw = os.environ.get("QE_RECORD_UNTIL", "15:50")
    try:
        h, m = raw.strip().split(":")[:2]
        return int(h), int(m)
    except ValueError:
        return 15, 50


def live_window(mkt: dict[str, Any], now: datetime) -> bool:
    """True while the recorder should run: pre-open/open, and on a trading day after 15:30 until the
    recorder's own stop time (QE_RECORD_UNTIL, default 15:50), because NSE F&O trades to 15:45 from
    7 Dec 2026. Without this a recorder that died at 15:35 was never restarted ("MARKET CLOSED")."""
    if mkt.get("state") in LIVE_STATES:
        return True
    if mkt.get("reason", "").startswith("After the close"):
        n = now.astimezone(mh.IST)
        return (n.hour, n.minute) < _record_until()
    return False


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32  # type: ignore[attr-defined]
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259          # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def recorder_pid(data_dir: Path) -> int | None:
    try:
        pid = int((Path(data_dir) / "recorder.pid").read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if pid_alive(pid) else None


TOKEN_FILE = "recorder.token"     # fingerprint (not the token) of the token the running recorder started with


def token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] if token else ""


def recorder_token_stale(data_dir: Path, env_path: Path) -> bool:
    """True when a recorder is running with a token older than the one now in .env.
    Recorders from this build write recorder.token at start; for an older recorder without it, the .env file
    being saved after the recorder started (recorder.pid written) is taken as a token change."""
    data_dir, env_path = Path(data_dir), Path(env_path)
    tok = dc.read_env(env_path).get("DHAN_ACCESS_TOKEN", "")
    if not tok:
        return False
    try:
        return (data_dir / TOKEN_FILE).read_text(encoding="utf-8").strip() != token_fingerprint(tok)
    except OSError:
        pass
    try:
        return env_path.stat().st_mtime > (data_dir / "recorder.pid").stat().st_mtime + 5
    except OSError:
        return False


NO_DATA_S = 180       # a running recorder that has written no market data for this long in market hours is restarted
MAX_SILENT_RESTARTS = 3   # no-data restarts a day (a token that is still expired would otherwise loop)
STOP_GRACE_S = 45     # after asking a recorder to stop, force it to end after this long


def kill_pid(pid: int) -> bool:
    """End a recorder process that did not stop when asked (Windows: taskkill /PID <pid> /F)."""
    if pid <= 0:
        return False
    try:
        if os.name == "nt":
            r = subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15,
                               creationflags=0x08000000)
            return r.returncode == 0
        import signal
        os.kill(pid, signal.SIGTERM)
        return True
    except Exception:  # noqa: BLE001
        return False


def recording_silent_s(session_dir: Path | None, now: float) -> float | None:
    """Seconds since the recording last received market data (raw feed frames), or None if unknown."""
    if session_dir is None:
        return None
    f = Path(session_dir) / "raw_frames.bin"
    try:
        st = f.stat()
    except OSError:
        return None
    if st.st_size == 0:                 # nothing ever arrived: count from when the session started
        try:
            return now - (Path(session_dir) / "universe.json").stat().st_mtime
        except OSError:
            return None
    return now - st.st_mtime


def _default_spawn(app_root: Path, data_dir: Path, log: Path) -> subprocess.Popen:
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "a", encoding="utf-8")
    fh.write(f"\n==== {datetime.now(mh.IST):%Y-%m-%d %H:%M:%S} IST: started by the app (market data only, no orders)\n")
    fh.flush()
    env = {**os.environ, "QE_DATA_DIR": str(data_dir), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    # The token as it is in .env NOW: this process's environment holds the one read when the app started, and
    # the recorder lets an inherited variable win over .env (a token edited into .env by hand was ignored).
    fresh = dc.read_env(Path(app_root) / ".env")
    for k in dc.KEYS:
        if fresh.get(k):
            env[k] = fresh[k]
    flags = 0
    if os.name == "nt":
        flags = 0x08000000 | 0x00000200                # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen([sys.executable, str(Path(app_root) / "tools" / "record.py"), "record"], cwd=str(app_root),
                            env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)


class LiveSupervisor:
    def __init__(self, app_root: Path, data_dir: Path, env_path: Path,
                 run_info: Callable[[], dict[str, Any]], follow: Callable[[], str | None],
                 latest_recording: Callable[[Path], Path | None],
                 spawn: Callable[[Path, Path, Path], Any] = _default_spawn,
                 now: Callable[[], datetime] = lambda: datetime.now(mh.IST), clock: Callable[[], float] = time.time,
                 interval_s: float = 20.0, killer: Callable[[int], bool] = kill_pid) -> None:
        self.app_root, self.data_dir, self.env_path = Path(app_root), Path(data_dir), Path(env_path)
        self.run_info, self.follow, self.latest_recording = run_info, follow, latest_recording
        self.spawn, self.now, self.clock, self.interval_s = spawn, now, clock, interval_s
        self.proc: Any = None
        self.attempts: dict[str, int] = {}
        self.last_attempt = 0.0
        self.last_error: str | None = None
        self.state = "STARTING"
        self.reason = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.born = clock()
        self.restart_pending = False      # stop asked for a recorder with an old token; start a new one once it exits
        self.restart_asked = 0.0
        self.restart_why = ""
        self.silent_restarts: dict[str, int] = {}
        self.killer = killer

    # ------------------------------------------------------------------ helpers
    def enabled(self) -> bool:
        v = os.environ.get("QE_AUTO_LIVE") or dc.read_env(self.env_path).get("QE_AUTO_LIVE") or "1"
        return v.strip() != "0"

    def has_token(self) -> bool:
        v = dc.read_env(self.env_path)
        return bool(v.get("DHAN_CLIENT_ID")) and bool(v.get("DHAN_ACCESS_TOKEN"))

    def recorder_available(self) -> bool:
        return (self.app_root / "tools" / "record.py").exists() and (self.app_root / "recorder" / "src" / "qe_recorder").is_dir()

    def log_path(self) -> Path:
        return self.data_dir / "logs" / f"recorder_{self.now().date().isoformat()}.log"

    def log_tail(self, n: int = 25) -> list[str]:
        try:
            with open(self.log_path(), "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 8000))
                return fh.read().decode("utf-8", "replace").splitlines()[-n:]
        except OSError:
            return []

    def proc_alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ------------------------------------------------------------------ one check
    def tick(self) -> str:
        if self.proc is not None and not self.proc_alive():
            code = self.proc.poll()
            if code not in (0, None):
                tail = [ln for ln in self.log_tail(8) if ln.strip()]
                self.last_error = f"The recorder stopped (exit code {code}). " + (tail[-1] if tail else "")
            self.proc = None
        if not self.enabled():
            return self._set("DISABLED", "Automatic live start is off (QE_AUTO_LIVE=0).")
        running = self.proc_alive() or recorder_pid(self.data_dir) is not None
        if running and self.restart_pending:
            if self.clock() - self.restart_asked > STOP_GRACE_S:  # did not stop when asked: end it
                pid = self.proc.pid if self.proc_alive() and hasattr(self.proc, "pid") else recorder_pid(self.data_dir)
                if pid:
                    self.killer(pid)
                self.restart_asked = self.clock()
            return self._set("RESTARTING", f"{self.restart_why} Stopping the old recorder (it saves its session), "
                                           "then starting a fresh one.")
        if running:
            why = None
            if recorder_token_stale(self.data_dir, self.env_path):
                why = "The DhanHQ token in .env is newer than the one the running recorder uses."
            elif mh.status(self.now()).get("state") == "OPEN" and self.silent_restarts.get(self._day(), 0) < MAX_SILENT_RESTARTS:
                silent = self._silent(self.latest_recording(self.data_dir))
                if silent is not None and silent > NO_DATA_S:
                    why = (f"The running recorder has received no market data for {silent / 60:.0f} min "
                           "(for example an expired token).")
                    self.silent_restarts[self._day()] = self.silent_restarts.get(self._day(), 0) + 1
            if why:
                self.restart_pending, self.restart_why = True, why
                self._ask_stop()
                return self._set("RESTARTING", f"{why} Restarting the recorder.")
        info = self.run_info() or {}
        live_now = info.get("mode") == "live" and info.get("state") in ("RUNNING", "WAITING")
        rec = self.latest_recording(self.data_dir)
        mkt = mh.status(self.now())
        if rec is not None and not running and mkt.get("state") == "OPEN":
            silent = self._silent(rec)
            if silent is not None and silent > NO_DATA_S:
                # The recorder that wrote this folder is gone (closed window, crash, killed) and left it open:
                # without this the app showed LIVE on a dead recording all day. Start a fresh recorder below.
                rec = None
        if rec is not None:
            if live_now and info.get("label") and rec.name not in str(info["label"]):
                err = self.follow()            # a newer recording exists (fresh recorder): follow it
                if err is None:
                    return self._set("LIVE", f"Switched to the new DhanHQ recording {rec.name} (real time).")
                return self._set("WAITING", f"Recorder is starting; {err}")
            if live_now:
                return self._set("LIVE", f"Following the DhanHQ recording {rec.name} in real time.")
            if info.get("auto") or info.get("state") in (None, "IDLE", "FAILED", "STOPPED") or (
                    info.get("state") == "FINISHED" and info.get("mode") != "replay") or self._picked_before_open(info):
                err = self.follow()
                if err is None:
                    return self._set("LIVE", f"Switched to the DhanHQ recording {rec.name} (real time).")
                return self._set("WAITING", f"Recorder is starting; {err}")
            return self._set("RECORDING", "A DhanHQ recording is running, but you picked another session. "
                                          "Choose LIVE in Session to follow it.")
        if not live_window(mkt, self.now()):
            return self._set("MARKET CLOSED", f"{mkt['reason']}. Live data starts automatically at 09:00 IST on trading days.")
        if not self.has_token():
            return self._set("NO TOKEN", "No DhanHQ client ID and access token in .env. Add them in Administration › DhanHQ.")
        if not self.recorder_available():
            return self._set("NO RECORDER", "The recorder folder is missing. Extract the full QuantumEdge AI zip.")
        if self.proc_alive() or recorder_pid(self.data_dir):
            return self._set("WAITING", "The DhanHQ recorder is connecting; the screens switch to LIVE when it writes data.")
        if self.restart_pending:          # the old recorder has exited: start the new one now, whatever today's count
            self.restart_pending = False
            self.attempts[self.now().date().isoformat()] = 0
            self.last_attempt = 0.0
            self.born = self.clock() - OPTION2_GRACE_S
        if (os.environ.get("QE_AUTOSTART", "").strip().lower() == "live"
                and self.clock() - self.born < OPTION2_GRACE_S):
            # 7 Dec 2026: with option 2 the app waited for the recorder window for ever; when that window
            # failed or was closed, no live data came all day. Now it waits a short while, then starts one itself.
            return self._set("WAITING", "run.bat option 2 is starting the recorder in its own window.")
        day = self.now().date().isoformat()
        if self.attempts.get(day, 0) >= MAX_ATTEMPTS:
            return self._set("FAILED", f"The recorder failed to start {MAX_ATTEMPTS} times today. {self.last_error or ''} "
                                       "Check the token in Administration › DhanHQ, then press Start recorder.")
        if self.clock() - self.last_attempt < RETRY_S:
            return self._set("WAITING", f"Retrying the recorder shortly. {self.last_error or ''}")
        return self.start_recorder()

    def start_recorder(self) -> str:
        day = self.now().date().isoformat()
        self.attempts[day] = self.attempts.get(day, 0) + 1
        self.last_attempt = self.clock()
        try:
            (self.data_dir / "recorder.stop").unlink(missing_ok=True)
            self.proc = self.spawn(self.app_root, self.data_dir, self.log_path())
        except Exception as e:  # noqa: BLE001
            self.last_error = f"Could not start the recorder ({type(e).__name__}: {e})"
            return self._set("FAILED", self.last_error)
        self.last_error = None
        return self._set("STARTING", "Started the DhanHQ recorder (market data only); the screens switch to LIVE when it writes data.")

    def _day(self) -> str:
        return self.now().date().isoformat()

    def _silent(self, rec: Path | None) -> float | None:
        """Seconds without market data in the recording, counted from 09:15 at the earliest (no ticks before the open)."""
        silent = recording_silent_s(rec, self.clock())
        if silent is None:
            return None
        n = self.now().astimezone(mh.IST)
        since_open = (n - n.replace(hour=9, minute=15, second=0, microsecond=0)).total_seconds()
        return min(silent, since_open)

    def _ask_stop(self) -> None:
        self.restart_asked = self.clock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "recorder.stop").write_text("token changed: restart with the new token\n", encoding="utf-8")

    def stop_recorder(self) -> None:
        self.restart_pending = False
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "recorder.stop").write_text("stop requested by the app\n", encoding="utf-8")
        day = self.now().date().isoformat()
        self.attempts[day] = MAX_ATTEMPTS                  # don't restart it today by itself

    def manual_start(self) -> str:
        day = self.now().date().isoformat()
        self.attempts[day] = 0
        self.last_attempt = 0.0
        self.born = self.clock() - OPTION2_GRACE_S         # a press of Start recorder does not wait for option 2
        return self.tick()

    def _picked_before_open(self, info: dict[str, Any]) -> bool:
        """A replay or simulation picked before today's 09:00 IST (e.g. left open overnight) is not a choice
        for today's session: on 7 Dec 2026 a replay picked the evening before hid the live market all morning."""
        w = info.get("started_wall")
        if not w:
            return False
        n = self.now().astimezone(mh.IST)
        return datetime.fromtimestamp(w, mh.IST) < n.replace(hour=9, minute=0, second=0, microsecond=0)

    def _set(self, state: str, reason: str) -> str:
        self.state, self.reason = state, reason
        return state

    def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                self._set("ERROR", f"{type(e).__name__}: {e}")
            if self._stop.wait(self.interval_s):
                return

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="live-supervisor", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "reason": self.reason, "enabled": self.enabled(), "token": self.has_token(),
                "recorder_running": self.proc_alive() or recorder_pid(self.data_dir) is not None,
                "recorder_started_by_app": self.proc_alive(), "last_error": self.last_error,
                "attempts_today": self.attempts.get(self.now().date().isoformat(), 0),
                "restart_pending": self.restart_pending,
                "log": str(self.log_path()), "log_tail": self.log_tail(), "market": mh.status(self.now())}
