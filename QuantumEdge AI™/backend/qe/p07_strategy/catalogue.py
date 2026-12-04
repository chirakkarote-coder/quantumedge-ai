"""Strategy catalogue (spec 5.1). v1 paper universe: long CE, long PE, bull
call spread, bear put spread. Undefined-risk structures are prohibited."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StrategyDef:
    sid: str
    name: str
    structure: str          # LONG_CE, LONG_PE, BULL_CALL_SPREAD, BEAR_PUT_SPREAD, ...
    direction: int          # +1 bull, -1 bear, 0 neutral
    eligible_regimes: tuple[int, ...]
    status: str             # ENABLED, CONFIRMATION, PHASE2, PROHIBITED, ALWAYS
    hold_min: int = 15      # expected hold in minutes (starting value)
    needs_pullback: bool = False
    underlyings: tuple[str, ...] | None = None   # None = every underlying

    @property
    def enabled(self) -> bool:
        return self.status in ("ENABLED", "CONFIRMATION")


CATALOGUE: dict[str, StrategyDef] = {s.sid: s for s in [
    StrategyDef("S00", "NO TRADE", "NONE", 0, tuple(range(1, 21)), "ALWAYS", 0),
    StrategyDef("S01", "CE momentum continuation", "LONG_CE", 1, (1, 2, 18), "ENABLED", 15),
    StrategyDef("S02", "CE breakout", "LONG_CE", 1, (5,), "ENABLED", 15),
    StrategyDef("S03", "CE pullback", "LONG_CE", 1, (1, 2, 3), "ENABLED", 20, needs_pullback=True),
    StrategyDef("S04", "CE reversal", "LONG_CE", 1, (4,), "CONFIRMATION", 20),
    StrategyDef("S05", "Bull call spread", "BULL_CALL_SPREAD", 1, (2, 3, 5, 6, 18), "ENABLED", 30),
    StrategyDef("S06", "PE momentum continuation", "LONG_PE", -1, (7, 8, 19), "ENABLED", 15),
    StrategyDef("S07", "PE breakdown", "LONG_PE", -1, (11,), "ENABLED", 15),
    StrategyDef("S08", "PE pullback", "LONG_PE", -1, (7, 8, 9), "ENABLED", 20, needs_pullback=True),
    StrategyDef("S09", "PE reversal", "LONG_PE", -1, (10,), "CONFIRMATION", 20),
    StrategyDef("S10", "Bear put spread", "BEAR_PUT_SPREAD", -1, (8, 9, 11, 12, 19), "ENABLED", 30),
    StrategyDef("S11", "Iron condor / iron fly", "IRON_CONDOR", 0, (13, 14, 17), "PHASE2", 60),
    StrategyDef("S12", "Long straddle / strangle", "LONG_STRADDLE", 0, (16, 17), "PHASE2", 30),
    StrategyDef("S13", "Credit spread", "CREDIT_SPREAD", 0, (3, 9, 15), "PHASE2", 60),
    # BANK NIFTY trades its monthly expiry (Manoj, 3 Dec 2026). One lot of a monthly ATM option costs more than
    # the 2% premium-at-risk cap, so single options are always cut by risk; these defined-risk debit spreads fit it.
    # Added 4 Dec 2026 at Manoj's request; unvalidated until back-tested on recorded BANK NIFTY days.
    StrategyDef("S14", "BANK NIFTY bull call spread (monthly)", "BULL_CALL_SPREAD", 1, (1, 2, 3, 5, 6, 18), "ENABLED", 30,
                underlyings=("BANKNIFTY",)),
    StrategyDef("S15", "BANK NIFTY bear put spread (monthly)", "BEAR_PUT_SPREAD", -1, (7, 8, 9, 11, 12, 19), "ENABLED", 30,
                underlyings=("BANKNIFTY",)),
]}

PROHIBITED = ("NAKED_SHORT", "RATIO_SPREAD", "SYNTHETIC_FUTURE", "OPTION_PLUS_FUTURE")
