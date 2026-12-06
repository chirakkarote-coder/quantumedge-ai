"""P11 — decision journal, learning eligibility and the promotion pipeline
(spec Sections 7.2, 8 and 12).

The Common AI Learning Framework can only PROPOSE changes. Nothing here
changes a model, weight, limit or threshold; promotion needs the 14-step
pipeline and human approval. The pipeline below is a STUB that records the
steps and refuses to promote.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any

PROMOTION_STEPS = [
    "research_hypothesis", "dataset_validation", "time_split", "out_of_sample_3m",
    "walk_forward_6_folds", "cost_stress_1_5x_2x", "execution_sensitivity", "regime_robustness",
    "drawdown_review", "champion_challenger_ci", "shadow_10_sessions", "paper_forward_20_sessions_50_trades",
    "independent_approval", "versioned_release",
]
NEVER_SELF_CHANGED = ["risk_limits", "sizing_rules", "supervisory_rules", "gate_definitions",
                      "data_quality_thresholds", "fill_model", "operating_mode", "live_execution_lock"]


class Journal:
    """Every stage record, keyed by the lifecycle correlation id."""

    def __init__(self) -> None:
        self.by_corr: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._n = 0                                   # records so far (the journal is append-only)
        self._fp: tuple[int, str] | None = None       # fingerprint cached for that count

    def record(self, corr: str, stage: str, doc: dict[str, Any]) -> None:
        self.by_corr[corr].append({"stage": stage, **doc})
        self._n += 1

    def lifecycle(self, corr: str) -> list[dict[str, Any]]:
        return self.by_corr.get(corr, [])

    def fingerprint(self) -> str:
        """Hash of every decision, for replay determinism checks (spec 14.1). Polled every few seconds by the
        Learning panel, so the hash is recomputed only after a new record arrives."""
        if self._fp is not None and self._fp[0] == self._n:
            return self._fp[1]
        h = hashlib.sha256()
        for corr in sorted(self.by_corr):
            for rec in self.by_corr[corr]:
                h.update(json.dumps(_strip(rec), sort_keys=True, default=str).encode())
        self._fp = (self._n, h.hexdigest())
        return self._fp[1]


def _strip(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k not in ("process_ms", "wall_ms")}


def learning_eligibility(trade: dict[str, Any]) -> dict[str, Any]:
    """Spec 8.1: only RECONCILED/CLOSED real paper fills, linked to snapshots,
    with no look-ahead or estimated exits, feed verified realised-outcome learning."""
    reasons = []
    if trade.get("status") not in ("CLOSED", "RECONCILED"):
        reasons.append("LRN_NOT_RECONCILED")
    if trade.get("exit_label") == "ESTIMATED_EXIT":
        reasons.append("LRN_ESTIMATED_EXIT")
    if trade.get("provenance") not in ("REAL",):
        reasons.append(f"LRN_PROVENANCE_{trade.get('provenance')}")
    if not trade.get("snapshot_refs"):
        reasons.append("LRN_NO_SNAPSHOT_LINK")
    return {"eligible": not reasons, "reasons": reasons,
            "class": "VERIFIED" if not reasons else "DIAGNOSTIC"}


class PromotionPipeline:  # STUB
    def __init__(self) -> None:
        self.proposals: list[dict[str, Any]] = []

    def propose(self, hypothesis: str, dataset_version: str, expected_effect: str, risk: str) -> dict[str, Any]:
        p = {"hypothesis": hypothesis, "dataset_version": dataset_version, "expected_effect": expected_effect,
             "risk": risk, "steps": {s: "PENDING" for s in PROMOTION_STEPS}, "stage": "RESEARCH"}
        self.proposals.append(p)
        return p

    def promote(self, *_a, **_k) -> None:
        raise PermissionError("Promotion requires all 14 steps and independent human approval (spec 8.4).")
