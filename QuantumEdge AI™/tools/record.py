"""Start the DhanHQ data recorder from the app folder (used by run.bat, options 2 and 3).

The recorder lives in the `recorder` folder next to this app (shipped in the
zip). It reads DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN from the app's .env, writes
sessions to <app>/data/sessions, and never places orders. It also subscribes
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
os.environ.setdefault("QE_DATA_DIR", str(APP / "data"))

from qe_recorder.cli import main  # noqa: E402

sys.path.insert(0, str(APP / "tools"))
import extra_indices  # noqa: E402
import extra_segments  # noqa: E402

if os.environ.get("QE_EXTRA_INDICES", "1") != "0":
    extra_indices.install()   # India VIX, FINNIFTY, MIDCPNIFTY, SENSEX and sector indices (display only)
    if os.environ.get("QE_EXTRA_SEGMENTS", "1") != "0":
        extra_segments.install()  # stocks, ETFs, MCX, monthly index and stock options (display only; needs the indices for spot)

sys.exit(main(sys.argv[1:] or ["record"]))
