"""Event bus: Redis Streams in v1 (spec 2.3), with an in-memory fallback so
the platform, tests and replays run without Redis.

Delivery is at least once; consumers must be idempotent on event_id.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any, Callable

from ..common.events import Envelope

log = logging.getLogger(__name__)


class EventBus:
    def __init__(self, redis_url: str | None = None, maxlen: int = 100_000) -> None:
        self.memory: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.subscribers: list[Callable[[str, dict[str, Any]], None]] = []
        self.maxlen = maxlen
        self.redis = None
        if redis_url:
            try:
                import redis  # type: ignore

                self.redis = redis.Redis.from_url(redis_url, decode_responses=True)
                self.redis.ping()
                log.info("event bus: Redis Streams")
            except Exception as exc:  # noqa: BLE001
                log.warning("event bus: Redis unavailable (%s); using memory", exc)
                self.redis = None

    def publish(self, topic: str, env: Envelope) -> dict[str, Any]:
        doc = env.to_dict()
        self.memory[topic].append(doc)
        if len(self.memory[topic]) > self.maxlen:
            del self.memory[topic][: len(self.memory[topic]) - self.maxlen]
        if self.redis is not None:
            try:
                self.redis.xadd(topic, {"event": json.dumps(doc, default=str)},
                                maxlen=self.maxlen, approximate=True)
                # Hot cache: latest value per topic and instrument (spec 10.4).
                key = f"qe:latest:{topic}:{env.instrument_id or 'all'}"
                self.redis.set(key, json.dumps(doc, default=str))
            except Exception as exc:  # noqa: BLE001
                log.warning("redis publish failed: %s", exc)
        for fn in self.subscribers:
            try:
                fn(topic, doc)
            except Exception:  # noqa: BLE001
                log.exception("subscriber failed")
        return doc

    def subscribe(self, fn: Callable[[str, dict[str, Any]], None]) -> None:
        self.subscribers.append(fn)

    def latest(self, topic: str, n: int = 50) -> list[dict[str, Any]]:
        return self.memory[topic][-n:]

    def clear(self) -> None:
        self.memory.clear()
