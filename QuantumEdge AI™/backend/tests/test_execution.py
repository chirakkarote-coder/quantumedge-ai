"""Fill model, ratchet, data-outage policy and reconciliation (spec 6.4, 6.5, 7.1).
Covers acceptance scenarios E (stale data), G (execution failure) and H (partial exit)."""
from qe.common.enums import Provenance
from qe.p09_execution.paper import ExitManager, FillLedger, FillModel, OrderLeg, PaperOrder, Position
from qe.p10_reconciliation.reconcile import reconcile
from tests.helpers import ms, obs

CE = "NSE_OPT_NIFTY_2026-12-09_24500_CE"
CE2 = "NSE_OPT_NIFTY_2026-12-09_24600_CE"


def _order(legs, purpose="ENTRY", t=None):
    t = t or ms(10, 0)
    return PaperOrder("o1", "t1", purpose, legs, t, t + 250)


def test_buy_fills_at_ask_never_ltp(cfg):
    led = FillLedger()
    fm = FillModel(cfg, lambda *_: "id", led)
    t = ms(10, 0)
    q = {CE: obs(CE, t + 300, ltp=99.0, bid=100.0, ask=100.5, aq=1500)}
    o = _order([OrderLeg(CE, "BUY", 150, 101.0, lot_size=75)])
    fills = fm.try_fill(o, q, t + 300, fast_market=False)
    assert fills[0]["price"] == 100.5 and fills[0]["label"] == "PAPER_FILL"
    assert o.status == "FILLED"


def test_no_fill_before_latency_or_above_limit(cfg):
    fm = FillModel(cfg, lambda *_: "id", FillLedger())
    t = ms(10, 0)
    q = {CE: obs(CE, t + 100, bid=100.0, ask=100.5)}
    o = _order([OrderLeg(CE, "BUY", 75, 101.0, lot_size=75)])
    assert fm.try_fill(o, q, t + 100, False) == []          # inside simulated latency
    q = {CE: obs(CE, t + 400, bid=101.5, ask=102.0)}
    assert fm.try_fill(o, q, t + 400, False) == []          # ask above limit (anti-chase)


def test_partial_fill_then_timeout_scenario_g(cfg):
    led = FillLedger()
    fm = FillModel(cfg, lambda *_: "id", led)
    t = ms(10, 0)
    o = _order([OrderLeg(CE, "BUY", 300, 101.0, lot_size=75)])
    fm.try_fill(o, {CE: obs(CE, t + 300, bid=100.0, ask=100.5, aq=150)}, t + 300, False)
    assert o.status == "PARTIAL" and o.legs[0].filled == 150
    fm.try_fill(o, {CE: obs(CE, t + 11000, bid=100.0, ask=105.0, aq=1500)}, t + 11000, False)
    assert o.closed and o.status == "PARTIAL" and o.reason == "EXE_REST_TIMEOUT"
    assert led.open_qty("t1") == {CE: 150}                  # no fictitious quantity


def test_stale_quote_does_not_fill(cfg):
    fm = FillModel(cfg, lambda *_: "id", FillLedger())
    t = ms(10, 0)
    o = _order([OrderLeg(CE, "BUY", 75, 101.0, lot_size=75)])
    assert fm.try_fill(o, {CE: obs(CE, t - 5000, bid=100.0, ask=100.5)}, t + 300, False) == []


def test_multi_leg_all_or_nothing(cfg):
    fm = FillModel(cfg, lambda *_: "id", FillLedger())
    t = ms(10, 0)
    o = _order([OrderLeg(CE, "BUY", 150, None, lot_size=75), OrderLeg(CE2, "SELL", 150, None, lot_size=75)])
    q = {CE: obs(CE, t + 300, bid=100, ask=100.5, aq=1500), CE2: obs(CE2, t + 300, bid=60, ask=60.5, bq=75)}
    assert fm.try_fill(o, q, t + 300, False) == []           # short leg depth too small
    q[CE2] = obs(CE2, t + 400, bid=60, ask=60.5, bq=1500)
    assert len(fm.try_fill(o, q, t + 400, False)) == 2 and o.status == "FILLED"


def _half(cfg):
    """The 8/9 Dec mechanics tests use a 50% keep share; the default became 65% on 9 Dec 2026 (Manoj)."""
    import copy
    c = copy.deepcopy(cfg)
    c["ratchet"]["step_keep_share"] = 0.5
    return c


def _pos(t):
    return Position("p1", "t1", "c1", "S01", "REGIME_COMMANDER", "NIFTY", 1,
                    [{"instrument_id": CE, "side": "BUY", "qty": 75, "lot_size": 75}], t,
                    entry_value=100.0, initial_stop=90.0, target=150.0, R=10.0, stop=90.0,
                    peak_value=100.0, max_hold_min=300, round_trip_cost_per_unit=0.5)


def test_ratchet_is_monotonic_and_follows_r_levels(cfg):
    em = ExitManager(_half(cfg), lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    stops = []
    for i, bid in enumerate([104, 108, 116, 131, 125, 122]):
        reason, _ = em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000,
                                "NORMAL", None, None, False)
        stops.append(pos.stop)
        if reason:
            break
    assert stops == sorted(stops)                            # never lowered
    assert stops[0] == 90.0                                  # +0.4R: not active yet
    assert stops[1] == 103.75                                # +0.8R: active; keeps half of the 0.75R step
    assert stops[2] >= 107.5                                 # +1.6R: half of the 1.5R step (R3 floor 105)
    assert stops[3] >= 100 + 0.6 * 31                        # R5: 60% of peak open profit at +3R


def test_ratchet_steps_up_with_the_position_value(cfg):
    """8 Dec 2026: the stop moved once (at +0.84R) and then stayed while the position ran to +1.3R.
    The stepping is tested with the 8 Dec activation (+0.5R); the default moved to +0.75R on 9 Dec."""
    import copy
    c05 = _half(cfg)
    c05["ratchet"]["activate_r"] = 0.5
    em = ExitManager(c05, lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    stops = []
    for i, bid in enumerate([103, 105, 106, 107.5, 110, 112.5, 113, 111]):
        em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000, "NORMAL", None, None, False)
        stops.append(pos.stop)
    assert stops[:2] == [90.0, 102.5]                        # +0.5R: active, keeps half of 0.5R (above costs)
    assert stops[2] == 102.5                                 # +0.6R: below the next 0.25R step
    assert stops[3] == 103.75                                # +0.75R
    assert stops[4] == 105.0                                 # +1.0R
    assert stops[5] == 106.25                                # +1.25R
    assert stops[6] == stops[7] == 106.25                    # no new step; a pullback never lowers it


def test_default_ratchet_starts_at_075r(cfg):
    """9 Dec 2026: the default activation is +0.75R; at +0.5R the stop has not moved, from +0.75R it steps."""
    assert cfg["ratchet"]["activate_r"] == 0.75
    em = ExitManager(_half(cfg), lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    stops = []
    for i, bid in enumerate([105, 106, 107.5, 110]):
        em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000, "NORMAL", None, None, False)
        stops.append(pos.stop)
    assert stops[:2] == [90.0, 90.0]                         # +0.5R, +0.6R: not active yet
    assert stops[2] == 103.75                                # +0.75R: keeps half of the 0.75R step
    assert stops[3] == 105.0                                 # +1.0R


def test_hard_stop_exit(cfg):
    em = ExitManager(cfg, lambda *_: "id")
    t = ms(10, 0)
    reason, _ = em.evaluate(_pos(t), {CE: obs(CE, t, bid=89.5, ask=90)}, t, "NORMAL", None, None, False)
    assert reason == "EXIT_HARD_STOP"


def test_data_outage_never_widens_stop_scenario_e(cfg):
    em = ExitManager(cfg, lambda *_: "id")
    t = ms(11, 0)
    pos = _pos(t)
    pos.stop = 95.0
    reason, events = em.evaluate(pos, {CE: obs(CE, t - 15000, bid=80, ask=81)}, t, "NORMAL", None, None, False)
    assert reason is None and pos.stop == 95.0 and pos.valuation_state == "UNKNOWN"
    assert events and events[0]["alert"] == "P1"
    t2 = ms(15, 20, 1)
    reason, _ = em.evaluate(pos, {CE: obs(CE, t - 15000, bid=80, ask=81)}, t2, "NORMAL", None, None, False)
    assert reason == "EXIT_OUTAGE_SQUARE_OFF" and pos.exit_label == "ESTIMATED_EXIT"


def test_partial_exit_keeps_trade_open_scenario_h(cfg):
    led = FillLedger()
    base = {"trade_id": "t1", "instrument_id": CE, "label": "PAPER_FILL"}
    led.add({**base, "purpose": "ENTRY", "side": "BUY", "qty": 150, "price": 100.0})
    led.add({**base, "purpose": "EXIT", "side": "SELL", "qty": 75, "price": 110.0})
    legs = [{"instrument_id": CE, "side": "BUY"}]
    r = reconcile(cfg, "t1", led, legs)
    assert r["status"] == "PARTIALLY_RECONCILED" and r["net_pnl"] is None and r["invariant_ok"]
    led.add({**base, "purpose": "EXIT", "side": "SELL", "qty": 75, "price": 112.0})
    r = reconcile(cfg, "t1", led, legs)
    assert r["status"] == "CLOSED" and r["gross_pnl"] == (110 - 100) * 75 + (112 - 100) * 75
    assert r["net_pnl"] < r["gross_pnl"]


def test_keep_share_tiers_and_hold_extension_off_by_default(cfg):
    """9 Dec 2026 ratchet options: off by default (no tiers, max hold still closes)."""
    assert cfg["ratchet"]["keep_share_tiers"] == [] and cfg["ratchet"]["extend_hold_when_protected"] is False
    em = ExitManager(_half(cfg), lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    for i, bid in enumerate([110, 120]):                    # +1R, +2R
        em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000, "NORMAL", None, None, False)
    assert pos.stop == 110.0                                 # half of +2R (lock at 1.5R keeps 0.5R, step keeps 1R)


def test_keep_share_tiers_keep_more_of_a_bigger_peak(cfg):
    import copy
    c = _half(cfg)
    c["ratchet"]["keep_share_tiers"] = [[1.0, 0.65], [2.0, 0.75]]
    em = ExitManager(c, lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    stops = []
    for i, bid in enumerate([108, 110, 120]):                # +0.8R, +1R, +2R
        em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000, "NORMAL", None, None, False)
        stops.append(pos.stop)
    assert stops == [103.75, 106.5, 115.0]                   # 0.5 x 0.75R, 0.65 x 1R, 0.75 x 2R


def test_hold_extension_lets_the_ratchet_manage_a_protected_trade(cfg):
    import copy
    c = copy.deepcopy(cfg)
    c["ratchet"]["extend_hold_when_protected"] = True
    em = ExitManager(c, lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    pos.max_hold_min = 1
    em.evaluate(pos, {CE: obs(CE, t, bid=110, ask=110.5)}, t, "NORMAL", None, None, False)   # ratchet active
    reason, _ = em.evaluate(pos, {CE: obs(CE, t + 120_000, bid=111, ask=111.5)}, t + 120_000, "NORMAL", None, None, False)
    assert reason is None                                    # past max hold, still open
    p2 = _pos(t)
    p2.max_hold_min = 1
    reason, _ = em.evaluate(p2, {CE: obs(CE, t + 120_000, bid=101, ask=101.5)}, t + 120_000, "NORMAL", None, None, False)
    assert reason == "EXIT_TIME_MAX_HOLD"                    # unprotected trade still closes on time


def test_default_keeps_65_percent_of_each_step(cfg):
    """9 Dec 2026, Manoj chose 65%: at +1.0R the stop keeps 0.65R, at +2.0R it keeps 1.3R."""
    assert cfg["ratchet"]["step_keep_share"] == 0.65
    em = ExitManager(cfg, lambda *_: "id")
    t = ms(10, 0)
    pos = _pos(t)
    stops = []
    for i, bid in enumerate([110, 120]):
        em.evaluate(pos, {CE: obs(CE, t + i * 1000, bid=bid, ask=bid + 0.5)}, t + i * 1000, "NORMAL", None, None, False)
        stops.append(pos.stop)
    assert stops == [106.5, 113.0]
