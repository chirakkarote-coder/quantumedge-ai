import os
import sys
import tempfile
from pathlib import Path

# Tests never read or write the real app settings (e.g. a paper capital changed in the app on this PC).
os.environ["QE_USER_SETTINGS"] = str(Path(tempfile.mkdtemp(prefix="qe-test-settings-")) / "user_settings.json")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from qe.config import Config, load_config  # noqa: E402


@pytest.fixture
def cfg() -> Config:
    c = load_config()
    c["allow_synthetic"] = True
    return c
