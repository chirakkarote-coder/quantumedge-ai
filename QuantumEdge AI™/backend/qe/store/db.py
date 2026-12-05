"""PostgreSQL / TimescaleDB writer.

v1 skeleton: every event is appended to the `event_log` hypertable (see
db/schema.sql). The typed entity tables in schema.sql exist but are not yet
populated directly; they are filled from event_log by later milestones.
STUB: no read path from Postgres yet; the API serves from memory.
"""
from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)


class EventStore:
    def __init__(self, dsn: str | None) -> None:
        self.conn = None
        if not dsn:
            return
        try:
            import psycopg  # type: ignore

            self.conn = psycopg.connect(dsn, autocommit=True)
            log.info("event store: PostgreSQL")
        except Exception as exc:  # noqa: BLE001
            log.warning("event store: Postgres unavailable (%s); not persisting", exc)

    def __call__(self, topic: str, doc: dict[str, Any]) -> None:
        if self.conn is None:
            return
        try:
            self.conn.execute(
                "INSERT INTO event_log (event_id, topic, event_ts, instrument_id, "
                "correlation_id, doc) VALUES (%s, %s, %s, %s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (doc["event_id"], topic, doc["event_ts"], doc.get("instrument_id"),
                 doc.get("correlation_id"), json.dumps(doc, default=str)),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("event store write failed: %s", exc)
