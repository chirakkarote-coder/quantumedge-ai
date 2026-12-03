"""Start the DhanHQ data recorder from the app folder (used by record.bat).

The recorder lives in the `recorder` folder next to this app (shipped in the
zip). It reads DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN from the app's .env, writes
sessions to <app>/data/sessions, and never places orders.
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

sys.exit(main(sys.argv[1:] or ["record"]))
