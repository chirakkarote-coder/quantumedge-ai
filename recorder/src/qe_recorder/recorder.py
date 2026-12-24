"""Live session recorder: feed + option chain poller + strike re-centring, all written to a SessionStore."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone

from .config import Settings, token_expiry
from .feed import FeedClient
from .instruments import UNDERLYINGS, Instrument, futures_for, index_instrument, option_window
from .packets import IST, REQ_DEPTH20, REQ_FULL, REQ_QUOTE, decode_depth20_frame, decode_frame, depth20_disconnect_code
from .rest import DhanRest, RateLimited
from .store import SessionStore, normalise

log = logging.getLogger("qe_recorder")

RECENTRE_STRIKES = 2  # spec 3.1: re-centre when spot moves more than two strikes


class Recorder:
    def __init__(self, settings: Settings, master: list[Instrument], store: SessionStore,
                 today: date | None = None, feed: FeedClient | None = None, rest: DhanRest | None = None,
                 record_chain: bool = True, depth_feed: FeedClient | None = None, record_depth: bool = True):
        self.s = settings
        self.master = master
        self.store = store
        self.today = today or datetime.now(IST).date()
        self.record_chain = record_chain
        self.feed = feed or FeedClient(settings.feed_url, settings.client_id, settings.access_token,
                                       on_frame=self._on_frame, on_event=self.store.event)
        self.record_depth = record_depth
        self.depth_feed = depth_feed or FeedClient(
            settings.depth_url, settings.client_id, settings.access_token, on_frame=self._on_depth_frame,
            on_event=self.store.event, name="depth20", url_params="", batch_size=50,
            disconnect_code=depth20_disconnect_code)
        self.depth_set: dict[str, set[str]] = {}            # underlying -> instrument ids on the depth feed
        self.depth_seq = 0
        self.rest = rest or DhanRest(settings.client_id, settings.access_token, settings.api_base,
                                     on_event=self.store.event)
        self.by_sid: dict[tuple[str, str], Instrument] = {}
        self.ever: dict[str, Instrument] = {}
        self.spot: dict[str, float] = {}
        self.centre: dict[str, tuple[float, float]] = {}   # underlying -> (atm, step) of current window
        self.windows: dict[str, set[str]] = {}             # underlying -> option instrument ids subscribed
        self.seq = 0
        self._pending: set[str] = set()

    # ------------------------------------------------------------------ helpers
    def _track(self, insts: list[Instrument]) -> None:
        new = False
        for i in insts:
            self.by_sid[(i.segment, i.security_id)] = i
            new |= i.instrument_id not in self.ever
            self.ever[i.instrument_id] = i
        if new:  # keep universe.json current so an abrupt stop still leaves it behind
            self.store.write_universe(list(self.ever.values()))

    @staticmethod
    def _mode(i: Instrument) -> int:
        return REQ_QUOTE if i.kind == "IDX" else REQ_FULL

    async def _subscribe(self, insts: list[Instrument]) -> None:
        self._track(insts)
        await self.feed.subscribe([(i.segment, i.security_id, self._mode(i)) for i in insts])

    # ------------------------------------------------------------------ feed callback
    def _on_frame(self, frame: bytes, receive_ns: int) -> None:
        self.store.raw(receive_ns, frame)
        try:
            packets = decode_frame(frame)
        except Exception as e:
            self.store.event("decode_error", error=str(e), size=len(frame))
            return
        for pkt in packets:
            if pkt.kind in ("status", "disconnect", "unknown"):
                continue
            self.seq += 1
            rec = normalise(pkt, self.by_sid, self.seq, receive_ns, self.s.ltt_ist_wallclock)
            self.store.observation(rec)
            inst = self.by_sid.get((pkt.segment, pkt.security_id))
            if inst and inst.kind == "IDX" and pkt.ltp:
                self.spot[inst.underlying] = pkt.ltp
                self._maybe_recentre(inst.underlying)

    def _maybe_recentre(self, und: str) -> None:
        spot = self.spot[und]
        cur = self.centre.get(und)
        if cur and abs(spot - cur[0]) <= RECENTRE_STRIKES * cur[1]:
            return
        if und in self._pending:
            return
        self._pending.add(und)
        asyncio.get_running_loop().create_task(self._recentre(und, spot))

    async def _recentre(self, und: str, spot: float) -> None:
        try:
            n_exp = self.s.expiries.get(und, 1)
            opts, atm, step = option_window(self.master, und, spot, self.today, self.s.strikes_each_side, n_exp)
            want = {i.instrument_id for i in opts}
            have = self.windows.get(und, set())
            add = [i for i in opts if i.instrument_id not in have]
            drop = [self.ever[x] for x in have - want]
            if drop:
                await self.feed.unsubscribe([(i.segment, i.security_id) for i in drop])
            if add:
                await self._subscribe(add)
            self.windows[und] = want
            self.centre[und] = (atm, step)
            if self.record_depth:
                await self._recentre_depth(und, opts, atm, step)
            self.store.event("recentred", underlying=und, spot=spot, atm=atm, step=step,
                             added=len(add), removed=len(drop), total=len(want))
        finally:
            self._pending.discard(und)

    async def _recentre_depth(self, und: str, opts: list[Instrument], atm: float, step: float) -> None:
        near = min((i.expiry for i in opts), default=None)
        n = self.s.depth_strikes_each_side
        want_i = [i for i in opts if i.expiry == near and abs(i.strike - atm) <= n * step + 1e-6]
        want_i += futures_for(self.master, und, self.today, 1)
        want = {i.instrument_id for i in want_i}
        have = self.depth_set.get(und, set())
        drop = [self.ever[x] for x in have - want if x in self.ever]
        add = [i for i in want_i if i.instrument_id not in have]
        if drop:
            await self.depth_feed.unsubscribe([(i.segment, i.security_id) for i in drop])
        if add:
            self._track(add)
            await self.depth_feed.subscribe([(i.segment, i.security_id, REQ_DEPTH20) for i in add])
        self.depth_set[und] = want

    def _on_depth_frame(self, frame: bytes, receive_ns: int) -> None:
        self.store.raw_depth(receive_ns, frame)
        try:
            sides = decode_depth20_frame(frame)
        except Exception as e:
            self.store.event("decode_error", feed="depth20", error=str(e), size=len(frame))
            return
        for d in sides:
            if d.side not in ("BID", "ASK"):
                continue
            self.depth_seq += 1
            inst = self.by_sid.get((d.segment, d.security_id))
            self.store.depth({"seq": self.depth_seq, "instrument_id": inst.instrument_id if inst else None,
                              "segment": d.segment, "security_id": d.security_id, "side": d.side,
                              "feed_seq": d.seq, "receive_ms": receive_ns // 1_000_000,
                              "levels": d.levels, "provenance": "REAL"})

    # ------------------------------------------------------------------ option chain
    async def _chain_loop(self, stop: asyncio.Event) -> None:
        pairs: list[tuple[str, str]] = []
        for und, sid in UNDERLYINGS.items():
            for attempt in range(3):
                try:
                    exps = sorted(await self.rest.expiry_list(sid))
                    pairs += [(und, e) for e in exps[: self.s.expiries.get(und, 1)]]
                    self.store.event("expiry_list", underlying=und, expiries=exps[:6])
                    break
                except RateLimited:
                    continue
                except Exception as e:
                    self.store.event("chain_error", stage="expiry_list", underlying=und, error=str(e)[:200])
                    break
        if not pairs:
            return
        k = 0
        while not stop.is_set():
            und, exp = pairs[k % len(pairs)]
            k += 1
            t0 = time.time_ns()
            try:
                resp = await self.rest.option_chain(UNDERLYINGS[und], exp)
                self.store.chain({"snapshot_id": f"{und}_{exp}_{t0 // 1_000_000}", "underlying": und, "expiry": exp,
                                  "request_ms": t0 // 1_000_000, "captured_ms": time.time_ns() // 1_000_000,
                                  "response": resp})
            except RateLimited:
                pass
            except Exception as e:
                self.store.event("chain_error", stage="option_chain", underlying=und, expiry=exp, error=str(e)[:200])
                await asyncio.sleep(self.s.chain_interval_s)

    # ------------------------------------------------------------------ main
    async def _token_watch(self, stop: asyncio.Event) -> None:
        exp = token_expiry(self.s.access_token)
        if not exp:
            self.store.event("token_expiry_unknown")
            return
        self.store.event("token_expiry", expires=exp.astimezone(IST).isoformat())
        while not stop.is_set():
            left = exp - datetime.now(timezone.utc)
            if left < timedelta(minutes=30):
                self.store.event("token_expiring", minutes_left=round(left.total_seconds() / 60, 1), alert="P1")
                log.warning("DhanHQ access token expires in %.0f minutes", left.total_seconds() / 60)
                return
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
            except asyncio.TimeoutError:
                pass

    async def run(self, until: datetime) -> None:
        self.store.meta.update(settings=self.s.redacted(), trading_date=self.today.isoformat(),
                               planned_end=until.isoformat())
        base = []
        for und in UNDERLYINGS:
            base.append(index_instrument(und))
            base += futures_for(self.master, und, self.today)
        await self._subscribe(base)
        self.store.event("recorder_start", base_instruments=len(base), until=until.isoformat())

        stop = asyncio.Event()
        tasks = [asyncio.create_task(self.feed.run(), name="feed"),
                 asyncio.create_task(self._token_watch(stop), name="token")]
        if self.record_depth:
            tasks.append(asyncio.create_task(self.depth_feed.run(), name="depth20"))
        if self.record_chain:
            tasks.append(asyncio.create_task(self._chain_loop(stop), name="chain"))
        try:
            while datetime.now(IST) < until and not tasks[0].done():
                await asyncio.sleep(1)
        finally:
            stop.set()
            self.feed.stop()
            self.depth_feed.stop()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.rest.close()
            self.store.write_universe(list(self.ever.values()))
            self.store.meta["fatal_reason"] = self.feed.fatal_reason
            self.store.meta["connects"] = self.feed.connects
            self.store.meta["depth_connects"] = self.depth_feed.connects
            self.store.meta["depth_fatal_reason"] = self.depth_feed.fatal_reason
            self.store.event("recorder_stop", fatal=self.feed.fatal_reason)
