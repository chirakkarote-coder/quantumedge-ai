"""DhanHQ REST calls used by the recorder, behind a per-limit-class rate governor."""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Callable

import httpx

# Published limits (spec 3.1; re-verify in Appendix E). Seconds between calls per class.
LIMITS = {"option_chain": 3.0, "quote": 1.0, "data": 0.2}


class RateGovernor:
    """One minimum-interval gate per limit class, shared by every caller in the process."""

    def __init__(self, limits: dict[str, float] | None = None, clock: Callable[[], float] = time.monotonic):
        self.limits = dict(limits or LIMITS)
        self._next: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._clock = clock

    async def acquire(self, cls: str) -> None:
        lock = self._locks.setdefault(cls, asyncio.Lock())
        async with lock:
            now = self._clock()
            wait = self._next.get(cls, 0.0) - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._next[cls] = max(now, self._next.get(cls, 0.0)) + self.limits.get(cls, 1.0)

    def penalise(self, cls: str, seconds: float) -> None:
        self._next[cls] = max(self._next.get(cls, 0.0), self._clock() + seconds)


class DhanRest:
    def __init__(self, client_id: str, access_token: str, base: str = "https://api.dhan.co/v2",
                 governor: RateGovernor | None = None, on_event: Callable[..., None] | None = None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.gov = governor or RateGovernor()
        self.on_event = on_event or (lambda *a, **k: None)
        self._http = httpx.AsyncClient(base_url=base, timeout=10, transport=transport, headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "client-id": client_id, "access-token": access_token,
        })
        self._backoff: dict[str, float] = {}

    async def close(self) -> None:
        await self._http.aclose()

    async def _post(self, cls: str, path: str, body: dict) -> dict[str, Any]:
        await self.gov.acquire(cls)
        r = await self._http.post(path, json=body)
        if r.status_code == 429:
            b = min(self._backoff.get(cls, 1.0) * 2, 60.0)
            self._backoff[cls] = b
            delay = b + random.uniform(0, b / 2)
            self.gov.penalise(cls, delay)
            self.on_event("rate_limited", limit_class=cls, path=path, backoff_s=round(delay, 2), alert="P2")
            raise RateLimited(path)
        self._backoff.pop(cls, None)
        r.raise_for_status()
        return r.json()

    async def expiry_list(self, underlying_id: str, seg: str = "IDX_I") -> list[str]:
        j = await self._post("option_chain", "/optionchain/expirylist",
                             {"UnderlyingScrip": int(underlying_id), "UnderlyingSeg": seg})
        return list(j.get("data", []))

    async def option_chain(self, underlying_id: str, expiry: str, seg: str = "IDX_I") -> dict[str, Any]:
        return await self._post("option_chain", "/optionchain",
                                {"UnderlyingScrip": int(underlying_id), "UnderlyingSeg": seg, "Expiry": expiry})

    async def ltp(self, securities: dict[str, list[int]]) -> dict[str, Any]:
        return await self._post("quote", "/marketfeed/ltp", securities)


class RateLimited(Exception):
    pass
