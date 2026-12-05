"""Canonical labels used across services (spec Sections 3.2, 4.1, 9)."""
from enum import Enum, IntEnum


class Provenance(str, Enum):
    REAL = "REAL"
    DERIVED = "DERIVED"
    ESTIMATED = "ESTIMATED"
    PROXY = "PROXY"
    STATIC = "STATIC"
    UNAVAILABLE = "UNAVAILABLE"
    # Not in the spec: marks data produced by the built-in simulator so it can
    # never be confused with exchange data. Treated like ESTIMATED by gates.
    SYNTHETIC = "SYNTHETIC"


PROVENANCE_RANK = {  # weakest wins when deriving
    Provenance.REAL: 5, Provenance.DERIVED: 4, Provenance.STATIC: 3,
    Provenance.PROXY: 2, Provenance.ESTIMATED: 1, Provenance.SYNTHETIC: 0,
    Provenance.UNAVAILABLE: -1,
}


def weakest(*items: "Provenance") -> "Provenance":
    """A derived value inherits the weakest provenance of its inputs (spec 3.2)."""
    out = min(items, key=lambda p: PROVENANCE_RANK[p])
    return Provenance.DERIVED if out == Provenance.REAL else out


class Quality(str, Enum):
    VALID = "VALID"
    DEGRADED = "DEGRADED"
    STALE = "STALE"
    INCOMPLETE = "INCOMPLETE"
    INVALID = "INVALID"
    RECOVERING = "RECOVERING"


class GateResult(str, Enum):
    PASS = "PASS"
    PASS_WITH_RESTRICTIONS = "PASS_WITH_RESTRICTIONS"
    DEGRADED = "DEGRADED"
    BLOCKED = "BLOCKED"
    UNKNOWN = "UNKNOWN"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class CandleState(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    PARTIAL = "PARTIAL"
    CORRECTED = "CORRECTED"


class Regime(IntEnum):
    """The canonical 20-regime taxonomy (conflict C01). Stored with prefix REG."""
    STRONG_BULLISH = 1
    BULLISH = 2
    WEAK_BULLISH = 3
    BULLISH_REVERSAL = 4
    BULLISH_BREAKOUT = 5
    BULLISH_EXHAUSTION = 6
    STRONG_BEARISH = 7
    BEARISH = 8
    WEAK_BEARISH = 9
    BEARISH_REVERSAL = 10
    BEARISH_BREAKDOWN = 11
    BEARISH_EXHAUSTION = 12
    SIDEWAYS = 13
    NARROW_SIDEWAYS = 14
    WIDE_SIDEWAYS = 15
    HIGH_VOLATILITY = 16
    LOW_VOLATILITY = 17
    VOLATILE_BULLISH = 18
    VOLATILE_BEARISH = 19
    CHOPPY_WHIPSAW = 20

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title().replace("Whipsaw", "/ Whipsaw")


class OperatingState(str, Enum):
    NORMAL = "NORMAL"
    DEGRADED = "DEGRADED"
    ENTRY_HALTED = "ENTRY_HALTED"
    PROTECT_ONLY = "PROTECT_ONLY"
    HALTED = "HALTED"


class Direction(str, Enum):
    BULL = "BULL"
    BEAR = "BEAR"
    NEUTRAL = "NEUTRAL"
