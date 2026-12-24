"""End-to-end: the real Recorder against local fake DhanHQ WebSocket and REST servers."""

import asyncio
import base64
import json
from datetime import datetime, timedelta

from qe_recorder.config import Settings
from qe_recorder.dq import run_dq
from qe_recorder.feed import FeedClient
from qe_recorder.packets import IST
from qe_recorder.recorder import Recorder
from qe_recorder.rest import DhanRest, RateGovernor
from qe_recorder.simulate import FakeDhan
from qe_recorder.store import iter_jsonl, iter_raw


async def _record(tmp_path, seconds=4.0, **fake_kw):
    today = datetime.now(IST).date()
    fake = FakeDhan(today, **fake_kw)
    feed_url, depth_url = await fake.start()
    # Dummy JWT-shaped token (expiry far in the future) so the token watcher has something to read.
    claims = base64.urlsafe_b64encode(json.dumps({"exp": 4102444800}).encode()).decode().rstrip("=")
    s = Settings("TESTCLIENT", f"x.{claims}.y", tmp_path, feed_url=feed_url, depth_url=depth_url,
                 strikes_each_side=3, chain_interval_s=0.2)
    from qe_recorder.store import SessionStore
    store = SessionStore(tmp_path)
    rest = DhanRest(s.client_id, s.access_token, "http://fake/v2", governor=RateGovernor({"option_chain": 0.2}),
                    on_event=store.event, transport=fake.rest_transport())
    rec = Recorder(s, fake.master, store, today=today, rest=rest)
    rec.feed.max_backoff_s = 0.5
    await rec.run(datetime.now(IST) + timedelta(seconds=seconds))
    await fake.stop()
    return fake, rec, store.close()


def test_records_feed_depth_and_chain(tmp_path):
    fake, rec, d = asyncio.run(_record(tmp_path))
    obs = list(iter_jsonl(d / "observations.jsonl"))
    ids = {o["instrument_id"] for o in obs}
    assert "NSE_IDX_NIFTY" in ids and "NSE_IDX_BANKNIFTY" in ids
    assert any(i and "_OPT_BANKNIFTY_" in i for i in ids) and any(i and "_FUT_NIFTY_" in i for i in ids)
    # NIFTY two expiries, BANKNIFTY one (Appendix E scope).
    nifty_exp = {i.split("_")[3] for i in ids if i and i.startswith("NSE_OPT_NIFTY")}
    bank_exp = {i.split("_")[3] for i in ids if i and i.startswith("NSE_OPT_BANKNIFTY")}
    assert len(nifty_exp) == 2 and len(bank_exp) == 1
    assert all(o["instrument_id"] for o in obs)
    assert sum(1 for _ in iter_raw(d / "raw_frames.bin")) > 0
    depth = list(iter_jsonl(d / "depth20.jsonl"))
    assert depth and {x["side"] for x in depth} == {"BID", "ASK"} and len(depth[0]["levels"]) == 20
    assert fake.chain_calls >= 3 and list(iter_jsonl(d / "chain_snapshots.jsonl"))
    assert run_dq(d)["checks"]


def test_reconnects_and_resubscribes(tmp_path):
    fake, rec, d = asyncio.run(_record(tmp_path, seconds=5.0, drop_after_s=1.0))
    assert fake.connections >= 2
    events = [e["event"] for e in iter_jsonl(d / "events.jsonl") if e.get("feed") == "feed"]
    assert "backfill_requested" in events and events.count("connected") >= 2
    late = [o for o in iter_jsonl(d / "observations.jsonl")][-50:]
    assert any(o["instrument_id"] == "NSE_IDX_NIFTY" for o in late)


def test_fatal_disconnect_stops(tmp_path):
    fake, rec, d = asyncio.run(_record(tmp_path, seconds=5.0, reject_code=807))
    assert rec.feed.fatal_reason.startswith("807")
    assert fake.connections == 1
