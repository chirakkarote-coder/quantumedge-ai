"""Synthetic DhanHQ market for offline testing: byte-exact feed frames, depth frames, option chain
responses, a local WebSocket server that speaks the v2 protocol, and a whole-session generator
with injectable faults. Nothing here is market data.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

import httpx

from .instruments import UNDERLYINGS, Instrument, index_instrument, make_id, select_universe
from .packets import (IST, SEGMENT_CODES, DepthLevel, datetime_to_ltt, decode_depth20_frame, decode_frame,
                      encode_depth20, encode_disconnect, encode_full, encode_quote)
from .store import SessionStore, normalise

STEPS = {"NIFTY": 50.0, "BANKNIFTY": 100.0}
LOTS = {"NIFTY": 75, "BANKNIFTY": 35}


def _next_weekday(d: date, wd: int) -> date:
    return d + timedelta(days=(wd - d.weekday()) % 7)


def _last_weekday_of_month(y: int, m: int, wd: int) -> date:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - wd) % 7)


def synthetic_master(today: date, spot: dict[str, float], width: int = 40) -> list[Instrument]:
    """NIFTY weekly (Tuesday) options plus monthly futures; BANKNIFTY monthly only."""
    out: list[Instrument] = []
    sid = 100000
    monthly = []
    y, m = today.year, today.month
    while len(monthly) < 3:
        e = _last_weekday_of_month(y, m, 1)
        if e >= today:
            monthly.append(e)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for und in UNDERLYINGS:
        for e in monthly[:2]:
            sid += 1
            out.append(Instrument(make_id(und, "FUT", e.isoformat(), None), str(sid), "NSE_FNO", und, "FUT",
                                  e.isoformat(), None, LOTS[und], 0.05, f"{und}-{e:%b%Y}-FUT"))
        if und == "NIFTY":
            w = _next_weekday(today, 1)
            expiries = [w, w + timedelta(days=7), monthly[0]]
        else:
            expiries = monthly[:2]
        step = STEPS[und]
        atm = round(spot[und] / step) * step
        for e in sorted(set(expiries)):
            for k in range(-width, width + 1):
                strike = atm + k * step
                for kind in ("CE", "PE"):
                    sid += 1
                    out.append(Instrument(make_id(und, kind, e.isoformat(), strike), str(sid), "NSE_FNO", und, kind,
                                          e.isoformat(), strike, LOTS[und], 0.05, f"{und}-{e:%b%Y}-{strike:g}-{kind}"))
    return out


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(spot: float, strike: float, t_years: float, vol: float, kind: str) -> float:
    t = max(t_years, 1 / (365 * 24 * 60))
    d1 = (math.log(spot / strike) + 0.5 * vol * vol * t) / (vol * math.sqrt(t))
    d2 = d1 - vol * math.sqrt(t)
    if kind == "CE":
        return spot * _ncdf(d1) - strike * _ncdf(d2)
    return strike * _ncdf(-d2) - spot * _ncdf(-d1)


def _tick(x: float, t: float = 0.05) -> float:
    return round(round(x / t) * t, 2)


@dataclass
class Market:
    spot: dict[str, float] = field(default_factory=lambda: {"NIFTY": 24500.0, "BANKNIFTY": 52500.0})
    vol: float = 0.13
    seed: int = 7
    volume: dict[str, int] = field(default_factory=dict)

    def __post_init__(self):
        self.rng = random.Random(self.seed)

    def step(self, dt_s: float) -> None:
        for k in self.spot:
            sd = self.vol * math.sqrt(dt_s / (252 * 6.25 * 3600))
            self.spot[k] = round(self.spot[k] * math.exp(self.rng.gauss(0, sd)), 2)

    def price(self, inst: Instrument, now: datetime) -> tuple[float, float, float]:
        """(ltp, bid, ask) for an instrument at ``now``."""
        s = self.spot[inst.underlying]
        if inst.kind == "IDX":
            return s, 0.0, 0.0
        exp = datetime.combine(date.fromisoformat(inst.expiry), dtime(15, 30), IST)
        t = max((exp - now).total_seconds(), 60) / (365 * 24 * 3600)
        if inst.kind == "FUT":
            fair = s * (1 + 0.065 * t)
            spread = 0.5
        else:
            fair = max(bs_price(s, inst.strike, t, self.vol, inst.kind), 0.05)
            spread = max(0.05, fair * 0.004)
        bid, ask = _tick(fair - spread / 2), _tick(fair + spread / 2)
        if ask <= bid:
            ask = round(bid + 0.05, 2)
        ltp = bid if self.rng.random() < 0.5 else ask
        return max(ltp, 0.05), max(bid, 0.05), ask

    def feed_frame(self, inst: Instrument, now: datetime, override: dict | None = None) -> bytes:
        ltp, bid, ask = self.price(inst, now)
        o = override or {}
        ltp, bid, ask = o.get("ltp", ltp), o.get("bid", bid), o.get("ask", ask)
        ltt = datetime_to_ltt(now)
        seg = SEGMENT_CODES[inst.segment]
        vol = self.volume[inst.instrument_id] = self.volume.get(inst.instrument_id, 0) + self.rng.randint(1, 20) * (inst.lot_size or 1)
        if inst.kind == "IDX":
            return encode_quote(seg, int(inst.security_id), ltp, 0, ltt, ltp, 0, 0, 0, ltp, ltp, ltp, ltp)
        depth = [DepthLevel(150 * (i + 1), 150 * (i + 1), 3 + i, 3 + i, _tick(bid - 0.05 * i), _tick(ask + 0.05 * i))
                 for i in range(5)]
        return encode_full(seg, int(inst.security_id), ltp, inst.lot_size or 1, ltt, ltp, vol, 10000, 12000,
                           50000, 60000, 40000, ltp, ltp, ltp, ltp, depth)

    def depth_frames(self, inst: Instrument, now: datetime) -> bytes:
        _, bid, ask = self.price(inst, now)
        seg = SEGMENT_CODES[inst.segment]
        bids = [(_tick(bid - 0.05 * i), 75 * (i + 1), 1 + i) for i in range(20)]
        asks = [(_tick(ask + 0.05 * i), 75 * (i + 1), 1 + i) for i in range(20)]
        return encode_depth20("BID", seg, int(inst.security_id), bids) + encode_depth20("ASK", seg, int(inst.security_id), asks)

    def chain(self, master: list[Instrument], und: str, expiry: str, now: datetime) -> dict:
        oc: dict[str, dict] = {}
        for i in master:
            if i.underlying == und and i.expiry == expiry and i.kind in ("CE", "PE"):
                ltp, bid, ask = self.price(i, now)
                oc.setdefault(f"{i.strike:.6f}", {})[i.kind.lower()] = {
                    "last_price": ltp, "top_bid_price": bid, "top_ask_price": ask, "top_bid_quantity": 75,
                    "top_ask_quantity": 75, "oi": 1000, "volume": 500, "implied_volatility": self.vol * 100,
                    "security_id": int(i.security_id),
                    "greeks": {"delta": 0.5, "theta": -5.0, "gamma": 0.001, "vega": 10.0}}
        return {"status": "success", "data": {"last_price": self.spot[und], "oc": oc}}


# ---------------------------------------------------------------- whole-session generator

FAULTS = ("crossed_quote", "feed_gap", "outlier", "duplicate", "off_grid", "unknown_instrument")


def generate_session(root: Path, trading_date: date, step_s: float = 5.0, faults: tuple[str, ...] = (),
                     seed: int = 7, start: dtime = dtime(9, 14), end: dtime = dtime(15, 31),
                     strikes_each_side: int = 5) -> Path:
    """Write a complete synthetic session (compressed time) through the real decode/normalise path."""
    mkt = Market(seed=seed)
    master = synthetic_master(trading_date, mkt.spot)
    universe = select_universe(master, dict(mkt.spot), trading_date, strikes_each_side, 1)
    by_sid = {(i.segment, i.security_id): i for i in universe}
    t = datetime.combine(trading_date, start, IST)
    t_end = datetime.combine(trading_date, end, IST)
    store = SessionStore(root, started=t, label=f"{trading_date.isoformat()}_sim")
    store.write_universe(universe)
    store.meta.update(trading_date=trading_date.isoformat(), simulated=True, faults=list(faults),
                      expected_period_s=step_s)
    store.event("connected", feed="feed", attempt=1)
    gap_at = datetime.combine(trading_date, dtime(11, 0), IST)
    seq = dseq = 0
    k = 0
    depth_insts = [i for i in universe if i.kind == "FUT"][:2]
    chain_pairs = sorted({(i.underlying, i.expiry) for i in universe if i.kind in ("CE", "PE")})
    while t <= t_end:
        k += 1
        mkt.step(step_s)
        if "feed_gap" in faults and gap_at <= t < gap_at + timedelta(seconds=45):
            t += timedelta(seconds=step_s)
            continue
        rx_ns = int(t.timestamp() * 1e9) + 150_000_000
        for inst in universe:
            override = None
            if "crossed_quote" in faults and k == 50 and inst.kind == "FUT":
                override = {"bid": 99999.0, "ask": 10.0}
            if "off_grid" in faults and k == 60 and inst.kind == "CE":
                override = {"ltp": 101.03}
            if "outlier" in faults and k == 300 and inst.kind == "IDX" and inst.underlying == "NIFTY":
                override = {"ltp": mkt.spot["NIFTY"] * 1.05}
            frame = mkt.feed_frame(inst, t, override)
            reps = 2 if ("duplicate" in faults and k % 10 == 0) else 1
            for _ in range(reps):
                store.raw(rx_ns, frame)
                for pkt in decode_frame(frame):
                    seq += 1
                    rec = normalise(pkt, by_sid, seq, rx_ns)
                    rec["process_ms"] = rec["receive_ms"] + 2
                    store.observation(rec)
        if "unknown_instrument" in faults and k == 70:
            stray = Instrument("X", "999999", "NSE_FNO", "NIFTY", "FUT", "2099-01-01", None, 1, 0.05)
            fr = mkt.feed_frame(stray, t)
            seq += 1
            rec = normalise(decode_frame(fr)[0], by_sid, seq, rx_ns)
            rec["process_ms"] = rec["receive_ms"] + 2
            store.observation(rec)
        for inst in depth_insts:
            fr = mkt.depth_frames(inst, t)
            store.raw_depth(rx_ns, fr)
            for d in decode_depth20_frame(fr):
                dseq += 1
                store.depth({"seq": dseq, "instrument_id": inst.instrument_id, "segment": d.segment,
                             "security_id": d.security_id, "side": d.side, "feed_seq": d.seq,
                             "receive_ms": rx_ns // 1_000_000, "levels": d.levels, "provenance": "REAL"})
        ms = int(t.timestamp() * 1000)
        for und, exp in chain_pairs:
            store.chain({"snapshot_id": f"{und}_{exp}_{ms}", "underlying": und, "expiry": exp, "request_ms": ms,
                         "captured_ms": ms + 300, "response": mkt.chain(master, und, exp, t)})
        t += timedelta(seconds=step_s)
    store.event("recorder_stop")
    return store.close()


# ---------------------------------------------------------------- local fake DhanHQ servers

class FakeDhan:
    """Local WebSocket servers for the market feed and the 20-level depth feed, plus a REST transport.

    ``drop_after_s`` closes the feed connection once to exercise reconnect and resubscribe.
    """

    def __init__(self, today: date, tick_s: float = 0.05, drop_after_s: float | None = None,
                 reject_code: int | None = None):
        self.mkt = Market()
        self.today = today
        self.master = synthetic_master(today, self.mkt.spot)
        self.by_sid = {(i.segment, i.security_id): i for i in self.master}
        for u in UNDERLYINGS:
            ix = index_instrument(u)
            self.by_sid[(ix.segment, ix.security_id)] = ix
        self.tick_s = tick_s
        self.drop_after_s = drop_after_s
        self.reject_code = reject_code
        self.connections = 0
        self.depth_connections = 0
        self.sub_messages: list[dict] = []
        self.chain_calls = 0
        self._servers = []

    async def start(self) -> tuple[str, str]:
        import websockets

        feed = await websockets.serve(self._feed_handler, "127.0.0.1", 0)
        depth = await websockets.serve(self._depth_handler, "127.0.0.1", 0)
        self._servers = [feed, depth]
        fp = feed.sockets[0].getsockname()[1]
        dp = depth.sockets[0].getsockname()[1]
        return f"ws://127.0.0.1:{fp}", f"ws://127.0.0.1:{dp}"

    async def stop(self) -> None:
        for s in self._servers:
            s.close()
            await s.wait_closed()

    async def _serve(self, ws, depth: bool) -> None:
        subs: dict[tuple[str, str], int] = {}
        started = time.monotonic()

        async def reader():
            async for msg in ws:
                m = json.loads(msg)
                self.sub_messages.append(m)
                code = m.get("RequestCode")
                for it in m.get("InstrumentList", []):
                    key = (it["ExchangeSegment"], str(it["SecurityId"]))
                    if code in (15, 17, 21, 23):
                        subs[key] = code
                    elif code in (16, 18, 22, 24):
                        subs.pop(key, None)

        rt = asyncio.ensure_future(reader())
        try:
            if self.reject_code and not depth:
                await ws.send(encode_disconnect(self.reject_code))
                await asyncio.sleep(0.2)
                return
            while not rt.done():
                now = datetime.now(IST)
                self.mkt.step(self.tick_s)
                for key in list(subs):
                    inst = self.by_sid.get(key)
                    if inst is None:
                        continue
                    await ws.send(self.mkt.depth_frames(inst, now) if depth else self.mkt.feed_frame(inst, now))
                if not depth and self.drop_after_s and self.connections == 1 and time.monotonic() - started > self.drop_after_s:
                    await ws.close()
                    return
                await asyncio.sleep(self.tick_s)
        finally:
            rt.cancel()

    async def _feed_handler(self, ws, *args) -> None:
        self.connections += 1
        await self._serve(ws, depth=False)

    async def _depth_handler(self, ws, *args) -> None:
        self.depth_connections += 1
        await self._serve(ws, depth=True)

    def rest_transport(self) -> httpx.MockTransport:
        def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content or b"{}")
            und = next(u for u, s in UNDERLYINGS.items() if str(body.get("UnderlyingScrip")) == s)
            if req.url.path.endswith("/optionchain/expirylist"):
                exps = sorted({i.expiry for i in self.master if i.underlying == und and i.kind in ("CE", "PE")})
                return httpx.Response(200, json={"status": "success", "data": exps})
            if req.url.path.endswith("/optionchain"):
                self.chain_calls += 1
                return httpx.Response(200, json=self.mkt.chain(self.master, und, body["Expiry"], datetime.now(IST)))
            return httpx.Response(404, json={})
        return httpx.MockTransport(handler)
