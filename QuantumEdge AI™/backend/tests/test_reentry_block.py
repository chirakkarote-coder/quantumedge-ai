"""Same-direction re-entry block (8 Dec 2026; on since 9 Dec): when on, no new entry in the same
direction on the same underlying within reentry_block_min minutes, on every entry path."""
import copy
from datetime import date

from qe.config import get_config, load_config
from qe.p08_authorisation.authorise import Supervisor
from qe.pipeline import Platform
from qe.sim.synthetic import SimSession
from tests.helpers import ms
from tests.test_authorisation import cand


def _on(cfg, minutes=10):
    c = copy.deepcopy(cfg)
    c["supervisor"]["reentry_block_enabled"] = True
    c["supervisor"]["reentry_block_min"] = minutes
    return c


def _authorised(sup, c, t):
    recs, keep = sup.coordinate([c], t, True, {}, {})
    assert keep is not None, recs
    sup.authorise(keep, {"decision_id": "r"}, t)


def test_on_by_default_and_off_switch_restores_old_behaviour():
    cfg = load_config()
    assert cfg["supervisor"]["reentry_block_enabled"] is True        # Manoj switched it on, 9 Dec 2026
    assert cfg["supervisor"]["reentry_block_min"] == 10
    off = copy.deepcopy(cfg)
    off["supervisor"]["reentry_block_enabled"] = False
    sup = Supervisor(off, lambda *_: "id")
    _authorised(sup, cand("a", "REGIME_COMMANDER", -1, 80), ms(12, 20))
    # 5 min 10 s later: outside the 300 s duplicate window, and the block is off -> allowed (8 Dec 12:25 case)
    recs, keep = sup.coordinate([cand("b", "REGIME_COMMANDER", -1, 80)], ms(12, 25) + 10_000, True, {}, {})
    assert keep is not None


def test_blocks_same_direction_within_window(cfg):
    sup = Supervisor(_on(cfg), lambda *_: "id")
    _authorised(sup, cand("a", "REGIME_COMMANDER", -1, 80), ms(12, 20))
    recs, keep = sup.coordinate([cand("b", "REGIME_COMMANDER", -1, 80)], ms(12, 25) + 10_000, True, {}, {})
    assert keep is None and recs[-1]["reason_codes"] == ["SUP_REENTRY_BLOCK"]
    # a different expiry does not escape the block
    c = cand("c", "ADAPTIVE_EDGE", -1, 80)
    c.legs[0].expiry = "2026-12-16"
    recs, keep = sup.coordinate([c], ms(12, 29), True, {}, {})
    assert keep is None and recs[-1]["reason_codes"] == ["SUP_REENTRY_BLOCK"]


def test_opposite_direction_other_underlying_and_after_window_allowed(cfg):
    sup = Supervisor(_on(cfg), lambda *_: "id")
    _authorised(sup, cand("a", "REGIME_COMMANDER", -1, 80), ms(12, 20))
    assert sup.coordinate([cand("b", "REGIME_COMMANDER", 1, 80)], ms(12, 22), True, {}, {})[1] is not None
    assert not sup.reentry_blocked("BANKNIFTY", -1, ms(12, 22))
    assert sup.reentry_blocked("NIFTY", -1, ms(12, 29) + 59_000)
    assert not sup.reentry_blocked("NIFTY", -1, ms(12, 30))


def test_every_entry_path_respects_the_block(monkeypatch):
    """Scalps included: with the block on, no two entries on one underlying in one direction are
    authorised closer than the window, whichever path (5-minute signal, 10-second re-check, scalp)
    asked. Every path authorises through Supervisor.authorise, so that is where entries are counted."""
    monkeypatch.setenv("QE_SCALP_PAPER", "1")
    d = date(2026, 12, 4)
    total = 0
    for script in ("sideways", "trend_up", "choppy", "mixed"):
        sim = SimSession(d, seed=4, script=script)
        p = Platform(_on(get_config()), sim.universe, d, deterministic_seed="t", allow_synthetic=True)
        seen = []
        orig = p.supervisor.authorise

        def spy(keep, rsk, now, _o=orig, _s=seen):
            _s.append((keep.underlying, keep.direction, now, keep.engine_id))
            return _o(keep, rsk, now)
        p.supervisor.authorise = spy
        for ts, k, it in sim.events():
            p.step(ts, k, it)
        last = {}
        for u, dr, t, eng in sorted(seen, key=lambda x: x[2]):
            if (u, dr) in last:
                assert t - last[(u, dr)] >= 10 * 60_000, (script, u, dr, eng)
            last[(u, dr)] = t
        total += len(seen)
    assert total > 0, "the simulated days produced entries to check"
