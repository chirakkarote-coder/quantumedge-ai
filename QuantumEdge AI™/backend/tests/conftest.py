import os
import sys
import tempfile
from pathlib import Path

# Tests never read or write the real app settings (e.g. a paper capital changed in the app on this PC).
os.environ["QE_USER_SETTINGS"] = str(Path(tempfile.mkdtemp(prefix="qe-test-settings-")) / "user_settings.json")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The tests were written against the original risk limits (capital 10,00,000: 0.5% per trade, 1.5% a day,
# 4% a week, 2% premium at risk). The app's own config holds the user's chosen limits (10 Dec 2026: 1.5 / 4.5 /
# 12 / 15 % for a 1,00,000 account), so the tests read a copy of it with the original risk limits pinned.
import os  # noqa: E402
import tempfile  # noqa: E402

import yaml  # noqa: E402

_TEST_RISK = {"paper_capital": 1000000, "max_loss_per_trade_pct": 0.5, "daily_loss_limit_pct": 1.5,
              "weekly_loss_limit_pct": 4.0, "aggregate_premium_at_risk_pct": 2.0}
if "QE_CONFIG" not in os.environ:
    _src = Path(__file__).resolve().parent.parent / "config" / "qe_config.yaml"
    _doc = yaml.safe_load(_src.read_text(encoding="utf-8"))
    _doc["risk"].update(_TEST_RISK)
    _tmp = Path(tempfile.mkdtemp(prefix="qe_test_cfg_")) / "qe_config.yaml"
    _tmp.write_text(yaml.safe_dump(_doc, sort_keys=False), encoding="utf-8")
    os.environ["QE_CONFIG"] = str(_tmp)

import pytest  # noqa: E402

from qe.config import Config, load_config  # noqa: E402


@pytest.fixture
def cfg() -> Config:
    c = load_config()
    c["allow_synthetic"] = True
    return c
