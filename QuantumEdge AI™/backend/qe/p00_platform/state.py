"""P00 — platform operating states (spec Section 9.2)."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..common.enums import OperatingState


@dataclass
class PlatformState:
    state: OperatingState = OperatingState.NORMAL
    halted_underlyings: dict[str, str] = field(default_factory=dict)  # underlying -> reason
    reasons: list[str] = field(default_factory=list)

    def new_entries_allowed(self, underlying: str) -> tuple[bool, str | None]:
        if self.state in (OperatingState.PROTECT_ONLY, OperatingState.HALTED):
            return False, f"SUP_PLATFORM_{self.state.value}"
        if self.state == OperatingState.ENTRY_HALTED:
            return False, "SUP_ENTRY_HALTED"
        if underlying in self.halted_underlyings:
            return False, self.halted_underlyings[underlying]
        return True, None

    def set(self, state: OperatingState, reason: str) -> None:
        # HALTED is sticky until a human clears it.
        if self.state == OperatingState.HALTED and state != OperatingState.HALTED:
            return
        self.state = state
        self.reasons.append(reason)

    def to_dict(self) -> dict:
        return {"state": self.state.value, "halted_underlyings": self.halted_underlyings,
                "reasons": self.reasons[-10:]}
