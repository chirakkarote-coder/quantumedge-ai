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
# Same data folder as the app: <app>/data when it holds sessions, else for a zip build (QuantumEdge-AI-*
# folder) the shared <parent>/QuantumEdge-data that each new build keeps using (7 Dec 2026).
def _data() -> Path:
    if (APP / "data" / "sessions").is_dir() or not APP.name.startswith("QuantumEdge-AI"):
        return APP / "data"
    shared = APP.parent / "QuantumEdge-data"
    if shared.exists():
        return shared
    olds = sorted((d for d in APP.parent.iterdir() if d != APP and d.name.startswith("QuantumEdge-AI") and (d / "data" / "sessions").is_dir()),
                  key=lambda d: d.stat().st_mtime, reverse=True)
    return olds[0] / "data" if olds else shared


os.environ.setdefault("QE_DATA_DIR", str(_data()))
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
    if _alive(other):
        sys.exit(f"A DhanHQ recorder is already running (process {other}); the app follows that one. Nothing to do.")
    stop_file.unlink(missing_ok=True)
    pid_file.write_text(str(os.getpid()))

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
