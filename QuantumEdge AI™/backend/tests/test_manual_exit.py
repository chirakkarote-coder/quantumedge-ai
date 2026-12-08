"""Manual exit of an open paper position (Manoj, 8 Dec 2026)."""
from datetime import date

from qe.config import get_config
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession


def test_manual_exit_closes_an_open_paper_trade():
    d = date(2026, 12, 3)
    sim = SimSession(d, seed=7, script="staircase", minutes=375)
    p = Platform(get_config(), sim.universe, d, deterministic_seed="t/manual", allow_synthetic=True)
    tid = None
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
        if tid is None:
            tid = next((t.trade_id for t in p.trades.values() if t.status == "OPEN"), None)
            if tid:
                assert p.manual_exit(tid) is None
                assert p.manual_exit(tid) is not None          # already exiting: refused
        elif p.trades[tid].status == "CLOSED":
            break
    assert tid, "the staircase day opens a trade"
    t = p.trades[tid]
    assert t.status == "CLOSED" and t.record["exit_reason"] == "EXIT_MANUAL"
    assert p.manual_exit("nope") == "no such trade"
    assert p.lock.engaged                                       # live execution stays locked
