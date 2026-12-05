"""Common event envelope (spec Section 10.1) and topic names (Section 2.4)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .. import __version__
from .clock import ist_iso

TOPICS = {
    "raw": "qe.raw.observation.v1",
    "cvmd": "qe.cvmd.observation.v1",
    "candle": "qe.candle.v1",
    "feature": "qe.feature.v1",
    "regime": "qe.regime.state.v1",
    "forecast": "qe.forecast.vintage.v1",
    "candidate": "qe.strategy.candidate.v1",
    "selection": "qe.strategy.selection.v1",
    "authorisation": "qe.decision.authorisation.v1",
    "order": "qe.paper.order.v1",
    "fill": "qe.paper.fill.v1",
    "position": "qe.position.v1",
    "exit": "qe.exit.event.v1",
    "ratchet": "qe.ratchet.event.v1",
    "reconciled": "qe.trade.reconciled.v1",
    "learning": "qe.learning.proposal.v1",
    "alert": "qe.ops.alert.v1",
}


@dataclass
class Envelope:
    event_id: str
    event_type: str
    process: str
    config_version: str
    instrument_id: str | None
    exchange_ms: int
    event_ms: int
    payload: dict[str, Any]
    correlation_id: str | None = None
    causation_id: str | None = None
    schema_version: str = "1.0"
    operating_mode: str = "PAPER"
    service_version: str = field(default=__version__)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["producer"] = {
            "process": d.pop("process"),
            "service_version": d.pop("service_version"),
            "config_version": d.pop("config_version"),
        }
        d["exchange_ts"] = ist_iso(d.pop("exchange_ms"))
        d["event_ts"] = ist_iso(d.pop("event_ms"))
        return d
