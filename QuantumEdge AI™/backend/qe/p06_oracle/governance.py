"""ORACLE model registry, champion/challenger and promotion gate (ORACLE-TECH-001 v2.0 Parts XX and XXVI).

The champion is the model the live ORACLE runs (emp-cond-1.0). Every finished walk-forward adds its
challengers (the independent models, the ensemble, calibrated ensemble and Meta-ORACLE) with their
out-of-sample evidence. A promotion can only be REQUESTED, and only when the evidence gate passes; a person
then approves it for paper forward validation (57.4). Nothing here switches the live model: there is no
automatic promotion (57.3), and rollback is recorded the same way.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .validation import MODEL_VERSION

CHAMPION = {"model": MODEL_VERSION, "role": "CHAMPION", "status": "LIVE (paper, display only)",
            "since": "2026-12-04", "note": "Empirical conditional baseline used by the live ORACLE validation engines."}
GATE = {"min_test_windows": 12, "needs": "95% interval of (challenger - base rate) log loss entirely below zero on the "
                                         "horizon, across at least 12 out-of-sample windows"}


class Registry:
    def __init__(self, root: Path) -> None:
        self.path = Path(root) / "model_registry.json"

    def load(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"champion": CHAMPION, "challengers": [], "requests": [], "events": []}

    def save(self, reg: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add_run(self, run_id: str, res: dict[str, Any]) -> None:
        """Record the challengers of one finished walk-forward run (idempotent per run)."""
        reg = self.load()
        if any(c["run_id"] == run_id for c in reg["challengers"]):
            return
        m = res.get("models") or {}
        folds = len(res.get("folds") or [])
        for name in ("VOL", "TREND", "ENSEMBLE", "ENSEMBLE_CAL", "META"):
            ev = {h: {k: v.get(k) for k in ("n", "log_loss", "ll_minus_clim_ci95", "beats_baseline", "accuracy",
                                             "calibration_error")}
                  for h, rows in (m.get("by_horizon") or {}).items() for k2, v in rows.items() if k2 == name}
            if not ev:
                continue
            passes = folds >= GATE["min_test_windows"] and any(v.get("beats_baseline") for v in ev.values())
            reg["challengers"].append({"run_id": run_id, "underlying": res.get("underlying"), "model": f"{name.lower()}-1.0",
                                       "role": "CHALLENGER", "test_windows": folds, "evidence": ev,
                                       "gate": "PASSED" if passes else "NOT PASSED", "recorded": time.strftime("%Y-%m-%dT%H:%M:%S")})
        reg["challengers"] = reg["challengers"][-200:]
        self.save(reg)

    def request(self, run_id: str, model: str, who: str, note: str = "") -> dict[str, Any]:
        reg = self.load()
        c = next((c for c in reg["challengers"] if c["run_id"] == run_id and c["model"] == model), None)
        if c is None:
            raise ValueError("no such challenger")
        if c["gate"] != "PASSED":
            raise ValueError(f"evidence gate not passed: {GATE['needs']}")
        req = {"run_id": run_id, "model": model, "underlying": c["underlying"], "requested_by": who, "note": note,
               "status": "PENDING APPROVAL", "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "next": "On approval: paper forward validation (spec 57.4). The live champion is not changed here."}
        reg["requests"].append(req)
        self.save(reg)
        return req

    def view(self) -> dict[str, Any]:
        reg = self.load()
        return {**reg, "gate": GATE, "automatic_promotion": False, "decision_use": False}
