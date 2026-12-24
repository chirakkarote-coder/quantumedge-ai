"""0-100 display values for every score (Score Data Dictionary decision 2, 8 Dec 2026).

Engines keep the v1.0 scales internally: -10..+10 for evidence, -100..+100 for D,
0..1 for confidence, sub-scores and the contract score, 0..100 for the strategy
score. This module only adds a 0-100 value beside each one for screens. Display
only: no gate, ranking or sizing rule reads these numbers. A null score stays null.
"""
from __future__ import annotations

from typing import Any

# Scale name -> (low, high) of the native range.
SCALES: dict[str, tuple[float, float]] = {
    "evidence": (-10.0, 10.0),     # indicator and family evidence s_i, F_f
    "composite": (-100.0, 100.0),  # composite directional evidence D
    "unit": (0.0, 1.0),            # confidence, agreement, coverage, sub-scores, contract score
    "percent": (0.0, 100.0),       # strategy score (already 0-100)
}


def to_display(value: float | None, scale: str) -> float | None:
    """Map a native score linearly onto 0-100, clipped. On signed scales 50 = neutral."""
    if value is None:
        return None
    lo, hi = SCALES[scale]
    x = (float(value) - lo) / (hi - lo) * 100.0
    return round(min(100.0, max(0.0, x)), 1)


def regime_display(d: dict[str, Any]) -> dict[str, Any]:
    """Display block for a regime-state dict (RegimeState.to_dict)."""
    return {
        "composite_D": to_display(d.get("composite_D"), "composite"),
        "confidence": to_display(d.get("confidence"), "unit"),
        "agreement": to_display(d.get("agreement"), "unit"),
        "coverage": to_display(d.get("coverage"), "unit"),
        "families": {x["family"]: to_display(x.get("F"), "evidence") for x in d.get("drivers") or []},
    }


def candidate_display(d: dict[str, Any]) -> dict[str, Any]:
    """Display block for a strategy-candidate dict (StrategyCandidate.to_dict)."""
    subs = d.get("sub_scores") or {}
    out: dict[str, Any] = {
        "score": to_display(d.get("score"), "percent"),
        "sub_scores": {k: to_display(v, "unit") for k, v in subs.items()},
    }
    if "option_suitability" in subs:
        out["contract_score"] = out["sub_scores"]["option_suitability"]
    return out
