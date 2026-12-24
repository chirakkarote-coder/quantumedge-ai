"""22 Dec 2026 logic review: loss limits survive a restart; two optional entry paths (both off by default)."""
import copy
from types import SimpleNamespace as NS

from qe.config import load_config
from qe.p07_strategy.engine import StrategyService
from qe.p08_authorisation.authorise import RiskService
from tests.test_scalping import C, ScalpingEngine, _day


def _t(day, net, exit_ms, source="LIVE_PAPER", status="CLOSED"):
    return {"day": day, "net_pnl": net, "exit_ms": exit_ms, "source": source, "status": status}


def test_loss_limits_count_saved_live_trades_of_today_and_this_week():
    cfg = load_config()                                    # test limits: daily 15,000, weekly 40,000
    rs = RiskService(cfg, lambda *_: "id")
    rs.carry_over([_t("2026-12-18", -90000, 1), _t("2026-12-21", -26000, 2), _t("2026-12-22", -14000, 3),
                   _t("2026-12-22", -90000, 4, source="REPLAY_RECORDED"), _t("2026-12-22", -90000, 5, status="INTERRUPTED")],
                  "2026-12-22")
    assert rs.book.carried_today == -14000 and rs.book.carried_week == -40000
    assert rs.book.realised_today == 0                     # this run's own total is untouched (reconciliation)
    assert rs.precheck("NIFTY") == (False, "RSK_WEEKLY_LIMIT")
    rs.on_close("x", -1000, 10)
    assert rs.daily_halted()


def test_losing_streak_and_cooldown_continue_after_a_restart():
    rs = RiskService(load_config(), lambda *_: "id")
    rs.carry_over([_t("2026-12-22", -10, 60_000 * i) for i in (1, 2, 3)], "2026-12-22")
    assert rs.precheck("NIFTY", 60_000 * 20) == (False, "RSK_COOLDOWN")
    assert rs.precheck("NIFTY", 60_000 * 34)[0]


def test_new_entry_paths_are_off_by_default():
    cfg = load_config()
    assert cfg["strategy"]["confirm_waits"] is False and cfg["entry_filters"]["scalp_retry_on_upgrade"] is False


def _confirm(svc, now, spot, as_of=None):
    ctx = NS(regime=NS(as_of_ms=as_of or now), now_ms=now, underlying="NIFTY", features=NS(ctx={"close": spot}))
    return svc._confirmed(NS(strategy_id="S06", direction=-1), ctx)


def test_waiting_signal_confirms_only_on_a_later_close_beyond_its_level():
    cfg = copy.deepcopy(load_config())
    m = 60_000
    svc = StrategyService(cfg, lambda *_: "id")
    assert not _confirm(svc, 5 * m, 100) and not _confirm(svc, 10 * m, 90)      # off: never
    cfg["strategy"]["confirm_waits"] = True
    svc = StrategyService(cfg, lambda *_: "id")
    assert not _confirm(svc, 5 * m, 100)
    assert not _confirm(svc, 6 * m, 90, as_of=5 * m)                            # 10-second re-check cannot confirm
    assert not _confirm(svc, 10 * m, 101)                                       # moved against the trade
    assert _confirm(svc, 15 * m, 99) and _confirm(svc, 15 * m, 99)
    assert not _confirm(svc, 20 * m, 98)                                        # used once; a new wait starts
    assert not _confirm(svc, 40 * m, 90)                                        # expired


def test_upgraded_lists_a_trigger_that_becomes_eligible_once(monkeypatch):
    idx, fut = _day(40)
    eng = ScalpingEngine()
    seq = iter(["OBSERVE", "OBSERVE", "ELIGIBLE FOR VALIDATION", "ELIGIBLE FOR VALIDATION"])
    real_compose = eng._compose

    def detect(sid, name, cat, pri, comps, u, b, m):
        on = sid == "SC03"
        return {"sid": sid, "name": name, "state": "TRIGGERED" if on else "NOT PRESENT", "direction": -1 if on else 0,
                "evidence": [], "contra": [], "entry": 100.0 if on else None, "stop": 110.0 if on else None,
                "targets": [75.0], "score": 80.0, "strategy_score": 85.0, "strategy_coverage": 100, "rr": 2.5}

    def compose(u, b, m, setups, *a):
        out = real_compose(u, b, m, setups, *a)
        p = next(seq)
        for s in setups:
            s["permission"] = p if s["sid"] == "SC03" else "NO TRADE"
        return out
    monkeypatch.setattr(eng, "_detect", detect)
    monkeypatch.setattr(eng, "_compose", compose)
    got = []
    for i in range(4):
        t = idx[-1].start_ms + 60_000
        idx.append(C(t, 100, 101, 99, 100)); fut.append(C(t, 100, 101, 99, 100, 1000, 100000))
        got.append(eng.on_bar("NIFTY", idx, fut, None, None)["upgraded"])
    assert got == [[], [], ["SC03"], []]
