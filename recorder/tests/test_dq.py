from datetime import date

import pytest

from qe_recorder.dq import load_rules, run_dq
from qe_recorder.simulate import generate_session

D = date(2026, 12, 2)


def _by_id(rep):
    return {c["id"]: c for c in rep["checks"]}


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    return run_dq(generate_session(tmp_path_factory.mktemp("clean"), D, step_s=20, strikes_each_side=3))


def test_clean_session_passes(clean):
    assert clean["verdict"] == "PASS", [c for c in clean["checks"] if c["status"] != "PASS"]
    assert clean["counts_toward_m1"] is True
    assert clean["market_coverage"] == 1.0


@pytest.mark.parametrize("fault, check, status", [
    ("crossed_quote", "DQ-XQ", "FAIL"),
    ("off_grid", "DQ-ACC", "FAIL"),
    ("feed_gap", "DQ-GAP", "FAIL"),
    ("outlier", "DQ-OUT", "WARN"),
    ("duplicate", "DQ-DUP", "WARN"),
    ("unknown_instrument", "DQ-INS", "FAIL"),
])
def test_injected_fault_is_caught(tmp_path, fault, check, status):
    # Rate thresholds tolerate a few bad ticks in a full live session; a test session is small,
    # so tighten them to zero to prove that a single injected fault is detected.
    rules = load_rules()
    rules["accuracy"]["max_invalid_rate"] = 0.0
    rules["outliers"]["max_quarantine_rate"] = 0.0
    rep = run_dq(generate_session(tmp_path, D, step_s=20, faults=(fault,), strikes_each_side=3), rules)
    assert _by_id(rep)[check]["status"] == status
    assert rep["verdict"] in ("FAIL", "DEGRADED")


def test_clock_offset_alarm(tmp_path):
    import gzip, json
    d = generate_session(tmp_path, D, step_s=60, strikes_each_side=1)
    p = d / "observations.jsonl.gz"
    rows = [json.loads(l) for l in gzip.open(p, "rt")]
    for r in rows:
        if r.get("exchange_ms"):
            r["exchange_ms"] -= 19_800_000   # LTT read with the wrong time zone
    with gzip.open(p, "wt") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    assert _by_id(run_dq(d))["DQ-CLK"]["status"] == "FAIL"
