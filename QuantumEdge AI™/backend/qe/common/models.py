"""Canonical in-process records (spec Section 10.2)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .enums import Provenance, Quality


@dataclass(frozen=True)
class Instrument:
    """Mirror of the recorder's universe.json Instrument (qe_recorder.instruments)."""
    instrument_id: str
    security_id: str
    segment: str
    underlying: str
    kind: str                  # IDX, FUT, CE, PE
    expiry: str | None = None  # YYYY-MM-DD
    strike: float | None = None
    lot_size: int = 1
    tick_size: float = 0.05
    symbol: str | None = None
    freeze_qty: int | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Instrument":
        keys = cls.__dataclass_fields__.keys()
        clean = {k: d.get(k) for k in keys if k in d}
        if clean.get("strike") is not None:
            clean["strike"] = float(clean["strike"])
        clean["security_id"] = str(clean.get("security_id", ""))
        return cls(**clean)


@dataclass
class Observation:
    instrument_id: str
    exchange_ms: int
    receive_ms: int
    process_ms: int
    ltp: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_qty: int | None = None
    ask_qty: int | None = None
    volume: int | None = None
    oi: int | None = None
    iv: float | None = None
    greeks: dict[str, float] | None = None
    depth: dict[str, list] | None = None     # {"BID": [[p,q,n],...], "ASK": [...]}
    provenance: Provenance = Provenance.REAL
    quality: Quality = Quality.VALID
    quality_reasons: list[str] = field(default_factory=list)
    seq: int | None = None
    source: str | None = None                # "DHAN_1MIN_CANDLE": rebuilt from a minute candle (not a tick)

    @property
    def mid(self) -> float | None:
        if self.bid and self.ask:
            return (self.bid + self.ask) / 2
        return None

    @property
    def quote_ms(self) -> int:
        """When this state was last known: the time the packet arrived. DhanHQ's LTT is the time of
        the last *trade*, which for an index or a quiet option can be many seconds old while the
        quote itself is current, so freshness gates use arrival time (clock lag is tracked apart)."""
        return self.receive_ms or self.exchange_ms

    @property
    def age_ms(self) -> int:
        return self.process_ms - self.exchange_ms

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["provenance"] = self.provenance.value
        d["quality"] = self.quality.value
        return d


@dataclass
class ChainRow:
    strike: float
    kind: str                  # CE / PE
    ltp: float | None
    bid: float | None
    ask: float | None
    bid_qty: int | None
    ask_qty: int | None
    oi: int | None
    volume: int | None
    iv: float | None
    delta: float | None = None
    gamma: float | None = None
    theta: float | None = None
    vega: float | None = None
    security_id: str | None = None


@dataclass
class ChainSnapshot:
    snapshot_id: str
    underlying: str
    expiry: str
    captured_ms: int
    spot: float | None
    rows: list[ChainRow]
    provenance: Provenance = Provenance.REAL
    greeks_source: str = "DHANHQ"        # MODELLED on history days (Black-76 from IV; DhanHQ history has no Greeks)

    def row(self, strike: float, kind: str) -> ChainRow | None:
        for r in self.rows:
            if r.kind == kind and abs(r.strike - strike) < 1e-6:
                return r
        return None

    def strikes(self) -> list[float]:
        return sorted({r.strike for r in self.rows})
