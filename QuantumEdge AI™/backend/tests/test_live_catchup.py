"""Mid-session start: the follower reads the morning in chunks, keeps every index and futures
tick, skips old option ticks and thins old chain snapshots, then reports it is live."""
import json

from qe.p01_acquisition import live_source
from qe.p01_acquisition.live_source import follow_session


def _obs(i, iid, ms):
    return {"seq": i, "instrument_id": iid, "exchange_ms": ms, "receive_ms": ms, "process_ms": ms,
            "ltp": 100 + i, "provenance": "REAL"}


def _chain(ms):
    return {"snapshot_id": f"NIFTY_2026-12-08_{ms}", "underlying": "NIFTY", "expiry": "2026-12-08",
            "request_ms": ms, "captured_ms": ms, "response": {"data": {"last_price": 25000, "oc": {}}}}


def test_catchup_reads_in_chunks_and_skips_old_option_ticks(tmp_path, monkeypatch):
    monkeypatch.setattr(live_source, "CHUNK", 2048)
    d = tmp_path / "s"
    d.mkdir()
    (d / "universe.json").write_text(json.dumps([]))
    now = 10_000_000
    old0 = now - 3_600_000                                   # an hour ago
    lines, seq = [], 0
    for k in range(600):                                     # one tick every 6 s for an hour
        t = old0 + k * 6000
        lines.append(_obs(seq, "NSE_IDX_NIFTY", t)); seq += 1
        lines.append(_obs(seq, "NSE_OPT_NIFTY_2026-12-08_25000_CE", t)); seq += 1
    (d / "observations.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (d / "chain_snapshots.jsonl").write_text("".join(json.dumps(_chain(old0 + k * 3000)) + "\n" for k in range(1200)))
    stats = {}
    out = []
    flag = {"stop": False}
    gen = follow_session(d, stop=lambda: flag["stop"], poll_s=0.001, hold_ms=0, now_ms=lambda: now, stats=stats)
    for ev in gen:
        out.append(ev)
        if ev[1] == "catchup" and ev[2] is False:
            flag["stop"] = True                              # release what is left, then end
    kinds = [k for _, k, _ in out]
    assert kinds[0] == "universe" and kinds[1] == "catchup" and out[1][2] is True
    assert [x for _, k, x in out if k == "catchup"] == [True, False]
    obs = [x for _, k, x in out if k == "obs"]
    idx = [o for o in obs if o.instrument_id == "NSE_IDX_NIFTY"]
    opt = [o for o in obs if "_OPT_" in o.instrument_id]
    assert len(idx) == 600                                   # every index tick kept
    assert all(o.receive_ms >= now - live_source.CATCHUP_MS for o in opt)   # only the last 2 minutes of options
    assert 0 < len(opt) <= 21
    ts = [t for t, k, _ in out if k in ("obs", "chain")]
    assert ts == sorted(ts)                                  # files interleave in time order
    chains = [c for _, k, c in out if k == "chain"]
    assert len(chains) < 200                                 # one a minute before the last 2 minutes
    assert stats["skipped"] > 0 and stats["records"] == len(obs) + len(chains)
    assert stats["bytes_read"] == stats["bytes_total"]


def test_no_strategy_while_catching_up():
    from datetime import date

    from qe.config import get_config
    from qe.pipeline import Platform
    from qe.sim.synthetic import SimSession

    sim = SimSession(date(2026, 12, 3), seed=1, script="trend_up")
    p = Platform(get_config(), sim.universe, date(2026, 12, 3), deterministic_seed="t", allow_synthetic=True)
    p.catching_up = True
    for ts, kind, item in sim.events():
        p.step(ts, kind, item)
    assert p.latest_regime                                   # regime still rebuilt
    assert not p.selections and not p.trades                 # but no strategy or trades on old bars
