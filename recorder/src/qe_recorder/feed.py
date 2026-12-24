"""Resilient DhanHQ v2 Live Market Feed WebSocket client.

* Connects with the v2 query-string auth, subscribes in batches of 100.
* Heartbeat: WebSocket ping every 5 s; a missed pong drops the connection.
* Reconnect with exponential back-off and jitter, capped at 30 s, then a full resubscribe.
* Every frame is handed over as raw bytes plus a receive timestamp; parsing happens downstream
  so the raw payload can be stored unchanged.
* Connection, subscription and disconnect events are reported as structured data.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Awaitable, Callable

import websockets

from .packets import DISCONNECT_REASONS, REQ_DISCONNECT, feed_disconnect_code

FATAL_DISCONNECTS = {806, 807, 808, 809}  # entitlement or credential problems: retrying will not help

FrameHandler = Callable[[bytes, int], None]          # (frame, receive_ns)
EventHandler = Callable[..., None]                   # (event_type, **fields)


class FeedClient:
    def __init__(self, url: str, client_id: str, access_token: str, on_frame: FrameHandler,
                 on_event: EventHandler, heartbeat_s: float = 5.0, max_backoff_s: float = 30.0,
                 name: str = "feed", url_params: str = "version=2&", batch_size: int = 100,
                 disconnect_code: Callable[[bytes], int | None] = feed_disconnect_code):
        self.name = name
        self.url_params = url_params
        self.batch_size = batch_size
        self.disconnect_code = disconnect_code
        self.url = url
        self.client_id = client_id
        self.access_token = access_token
        self.on_frame = on_frame
        self._emit = on_event
        self.heartbeat_s = heartbeat_s
        self.max_backoff_s = max_backoff_s
        self.subscriptions: dict[tuple[str, str], int] = {}  # (segment, security_id) -> request code
        self._ws = None
        self._stop = asyncio.Event()
        self.connects = 0
        self.fatal_reason: str | None = None

    def on_event(self, etype: str, **fields) -> None:
        self._emit(etype, feed=self.name, **fields)

    # ---------------------------------------------------------------- subscriptions
    async def subscribe(self, items: list[tuple[str, str, int]]) -> None:
        new = [(s, i, m) for s, i, m in items if self.subscriptions.get((s, i)) != m]
        for s, i, m in new:
            self.subscriptions[(s, i)] = m
        if self._ws is not None and new:
            await self._send_sub(new, unsubscribe=False)

    async def unsubscribe(self, keys: list[tuple[str, str]]) -> None:
        gone = [(s, i, self.subscriptions.pop((s, i))) for s, i in keys if (s, i) in self.subscriptions]
        if self._ws is not None and gone:
            await self._send_sub(gone, unsubscribe=True)

    async def _send_sub(self, items: list[tuple[str, str, int]], unsubscribe: bool) -> None:
        by_mode: dict[int, list[tuple[str, str]]] = {}
        for s, i, m in items:
            by_mode.setdefault(m, []).append((s, i))
        for mode, lst in by_mode.items():
            code = mode + 1 if unsubscribe else mode
            for k in range(0, len(lst), self.batch_size):
                batch = lst[k:k + self.batch_size]
                await self._ws.send(json.dumps({
                    "RequestCode": code, "InstrumentCount": len(batch),
                    "InstrumentList": [{"ExchangeSegment": s, "SecurityId": i} for s, i in batch],
                }))
            self.on_event("unsubscribed" if unsubscribe else "subscribed", mode=mode, count=len(lst))

    # ---------------------------------------------------------------- lifecycle
    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        backoff = 1.0
        last_down: float | None = None
        while not self._stop.is_set():
            url = f"{self.url}?{self.url_params}token={self.access_token}&clientId={self.client_id}&authType=2"
            try:
                async with websockets.connect(url, ping_interval=self.heartbeat_s, ping_timeout=self.heartbeat_s * 2,
                                              max_size=None, open_timeout=15) as ws:
                    self._ws = ws
                    self.connects += 1
                    gap = round(time.time() - last_down, 3) if last_down else None
                    self.on_event("connected", attempt=self.connects, gap_s=gap)
                    if gap is not None:
                        # Spec 3.1: gap detection + REST backfill. Backfill itself is not built yet;
                        # the request is recorded so the DQ report shows the uncovered window.
                        self.on_event("backfill_requested", from_ts=last_down, to_ts=time.time())
                    if self.subscriptions:
                        await self._send_sub([(s, i, m) for (s, i), m in self.subscriptions.items()], False)
                    backoff = 1.0
                    await self._pump(ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # network errors, handshake failures, ping timeouts
                self.on_event("connection_error", error=type(e).__name__, detail=str(e)[:200])
            finally:
                if self._ws is not None:
                    last_down = time.time()
                    self.on_event("disconnected")
                self._ws = None
            if self.fatal_reason or self._stop.is_set():
                break
            delay = min(backoff, self.max_backoff_s) * random.uniform(0.8, 1.2)
            self.on_event("reconnect_scheduled", delay_s=round(delay, 2))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, self.max_backoff_s)

    async def _pump(self, ws) -> None:
        stop_task = asyncio.ensure_future(self._stop.wait())
        try:
            while True:
                recv = asyncio.ensure_future(ws.recv())
                done, _ = await asyncio.wait({recv, stop_task}, return_when=asyncio.FIRST_COMPLETED)
                if stop_task in done:
                    recv.cancel()
                    try:
                        await ws.send(json.dumps({"RequestCode": REQ_DISCONNECT}))
                    except Exception:
                        pass
                    return
                msg = recv.result()
                rx = time.time_ns()
                if isinstance(msg, str):
                    self.on_event("text_message", text=msg[:500])
                    continue
                code = self.disconnect_code(msg)
                if code is not None:
                    reason = DISCONNECT_REASONS.get(code, "unknown")
                    self.on_event("server_disconnect", code=code, reason=reason, alert="P1")
                    self.on_frame(msg, rx)
                    if code in FATAL_DISCONNECTS:
                        self.fatal_reason = f"{code} {reason}"
                    return
                self.on_frame(msg, rx)
        finally:
            stop_task.cancel()
