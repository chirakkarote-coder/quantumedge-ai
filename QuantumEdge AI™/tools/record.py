"""Start the DhanHQ data recorder from the app folder (used by run.bat, options 2 and 3).

The recorder lives in the `recorder` folder next to this app (shipped in the
zip). It reads DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN from the app's .env, writes
sessions to the app's data folder (<app>/data, or ../QuantumEdge-data for a zip build), and never places orders. It also subscribes
the extra display-only indices in extra_indices.py (set QE_EXTRA_INDICES=0 to skip)
and the display-only segments in extra_segments.py: NIFTY 50 stocks, ETFs, MCX
futures, monthly index options and stock options (set QE_EXTRA_SEGMENTS=0 to skip).
"""
import os
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SRC = APP / "recorder" / "src"
if not (SRC / "qe_recorder").is_dir():
    sys.exit(f"Recorder not found at {SRC}. Extract the full QuantumEdge AI zip (it contains the recorder folder).")
sys.path.insert(0, str(SRC))
os.chdir(APP)                                   # the recorder reads .env from the current folder
# Same data folder as the app (backend/qe/api/main.py _data_dir): QE_DATA_DIR (environment or .env), else the
# first of <app>/data, <app>/../QuantumEdge-data, <app>/../data, <app>/../recorder/data that holds sessions.
# 11 Dec 2026: this used to look for ../QuantumEdge-data only when the folder name began with "QuantumEdge-AI",
# so from Manoj's "QuantumEdge AI™" folder run.bat's recorder wrote to <app>/data, which the app never reads.
def _env_value(key: str) -> str:
    try:
        for line in (APP / ".env").read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _data() -> Path:
    v = os.environ.get("QE_DATA_DIR") or _env_value("QE_DATA_DIR")
    if v:
        return Path(v)
    shared = APP.parent / "QuantumEdge-data"
    build = APP.name.startswith("QuantumEdge-AI")
    olds = []
    if build:
        olds = sorted((d / "data" for d in APP.parent.iterdir() if d != APP and d.name.startswith("QuantumEdge-AI")
                       and (d / "data" / "sessions").is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)[:1]
    for c in (APP / "data", shared, *olds, APP.parent / "data", APP.parent / "recorder" / "data"):
        if (c / "sessions").is_dir():
            return c
    return shared if build else APP / "data"


os.environ["QE_DATA_DIR"] = str(_data())
# DhanHQ sends last-trade time as a real UTC epoch on this account: with the recorder's IST
# wall-clock reading every trade time came out 5 h 30 m early (measured 4 Dec 2026).
os.environ.setdefault("QE_LTT_IST_WALLCLOCK", "false")

from qe_recorder.cli import main  # noqa: E402

sys.path.insert(0, str(APP / "tools"))
import extra_indices  # noqa: E402
import extra_segments  # noqa: E402

if os.environ.get("QE_EXTRA_INDICES", "1") != "0":
    extra_indices.install()   # India VIX, FINNIFTY, MIDCPNIFTY, SENSEX and sector indices (display only)
    if os.environ.get("QE_EXTRA_SEGMENTS", "1") != "0":
        extra_segments.install()  # stocks, ETFs, MCX, monthly index and stock options (display only; needs the indices for spot)

ARGV = sys.argv[1:] or ["record"]
# QEA-MSH-001: from 7 Dec 2026 NSE equity derivatives trade until 15:45 (press report; circular pending
# verification). Recording market data past the close is harmless, so record until 15:50 unless told otherwise.
if ARGV and ARGV[0] == "record" and not any(a.startswith("--until") for a in ARGV):
    ARGV = ARGV + ["--until", os.environ.get("QE_RECORD_UNTIL", "15:50")]
DATA = Path(os.environ["QE_DATA_DIR"])


def _alive(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


if ARGV[0] == "record":
    # One recorder at a time: the app may start one by itself during market hours (and run.bat option 2 another).
    DATA.mkdir(parents=True, exist_ok=True)
    pid_file, stop_file = DATA / "recorder.pid", DATA / "recorder.stop"
    try:
        other = int(pid_file.read_text().strip())
    except (OSError, ValueError):
        other = 0
    def _fp() -> str:
        import hashlib
        tok = ""
        try:
            for line in (APP / ".env").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.strip().startswith("DHAN_ACCESS_TOKEN="):
                    tok = line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
        return hashlib.sha256(tok.encode("utf-8")).hexdigest()[:16] if tok else ""

    def _stale(pid_f: Path) -> str | None:
        """Why the running recorder should be replaced (11 Dec 2026, Manoj: a restart must use the latest token/data)."""
        try:
            return None if (DATA / "recorder.token").read_text(encoding="utf-8").strip() == _fp() else \
                "it uses an older DhanHQ token than the one in .env"
        except OSError:
            pass
        try:
            if (APP / ".env").stat().st_mtime > pid_f.stat().st_mtime + 5:
                return "it started before the DhanHQ token in .env was saved"
        except OSError:
            pass
        return None

    if _alive(other):
        why = _stale(pid_file)
        if not why:
            sys.exit(f"A DhanHQ recorder is already running (process {other}); the app follows that one. Nothing to do.")
        import subprocess
        import time as _t
        print(f"A DhanHQ recorder is already running (process {other}), but {why}. Stopping it (it saves its session) ...", flush=True)
        stop_file.write_text("replaced by a new recorder with the latest token\n", encoding="utf-8")
        for _ in range(45):
            if not _alive(other):
                break
            _t.sleep(1)
        if _alive(other):
            print(f"Process {other} did not stop; ending it (taskkill /PID {other} /F).", flush=True)
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(other), "/F"], capture_output=True)
            else:
                import signal
                os.kill(other, signal.SIGTERM)
            _t.sleep(2)
    stop_file.unlink(missing_ok=True)
    pid_file.write_text(str(os.getpid()))
    # Fingerprint (never the token) of the token this recorder uses, so the app can see when .env holds a newer
    # one and restart the recorder with it (11 Dec 2026: a refreshed token never reached the running recorder).
    try:
        import hashlib
        from qe_recorder.config import load_dotenv as _ld
        _ld(APP / ".env")
        _tok = os.environ.get("DHAN_ACCESS_TOKEN", "")
        (DATA / "recorder.token").write_text(hashlib.sha256(_tok.encode("utf-8")).hexdigest()[:16] if _tok else "",
                                             encoding="utf-8")
    except OSError:
        pass

    import _thread
    import threading
    import time

    def _watch_stop() -> None:
        # The app's "Stop recorder" button writes data/recorder.stop: stop as if Ctrl+C was pressed (the session is saved).
        while True:
            time.sleep(2)
            if stop_file.exists():
                stop_file.unlink(missing_ok=True)
                print("Stop requested from the app; saving the session ...", flush=True)
                _thread.interrupt_main()
                return

    threading.Thread(target=_watch_stop, daemon=True).start()
    try:
        code = main(ARGV)
    finally:
        try:
            if pid_file.read_text().strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass
    sys.exit(code)

sys.exit(main(ARGV))
