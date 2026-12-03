import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from qe.config import Config, load_config  # noqa: E402


@pytest.fixture
def cfg() -> Config:
    c = load_config()
    c["allow_synthetic"] = True
    return c
