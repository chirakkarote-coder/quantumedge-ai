"""Research governance: a review register for research results, and an audit of settings changes.

A backtest result can be marked REVIEWED, ACCEPTED AS EVIDENCE or REJECTED with a note.
Guards: results that include synthetic days, or whose signal sample is under the minimum,
cannot be accepted as evidence. Accepting a result changes nothing in the engine; it is a
record for the human review gates. Files: <data>/research_reviews.json, <data>/audit.jsonl.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

STATUSES = ("PENDING REVIEW", "REVIEWED", "ACCEPTED AS EVIDENCE", "REJECTED")
MAX_REVIEWS = 500


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "research_reviews.json"


def load(data_dir: Path) -> dict[str, dict[str, Any]]:
    try:
        v = json.loads(_path(data_dir).read_text(encoding="utf-8")).get("reviews", {})
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def snapshot(job: dict[str, Any]) -> dict[str, Any]:
    """The facts a reviewer needs, kept with the review because backtest jobs live in memory only."""
    s = job.get("summary") or {}
    sig = (s.get("signals") or {}).get("overall") or {}
    an = s.get("analytics") or {}
    return {"job": job.get("id"), "runs": [r.get("label") for r in job.get("runs", [])],
            "synthetic_runs": s.get("synthetic_runs", 0), "signals_n": sig.get("n", 0),
            "hit_rate": sig.get("hit_rate"), "sample": sig.get("sample", "INSUFFICIENT_SAMPLE"),
            "closed_trades": ((an.get("portfolio") or {}).get("closed_trades") if isinstance(an, dict) else None),
            "net_pnl": ((an.get("portfolio") or {}).get("net_pnl") if isinstance(an, dict) else None), "state": job.get("state")}


def review(data_dir: Path, job: dict[str, Any], status: str, note: str, reviewer: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(STATUSES)}.")
    if job.get("state") != "FINISHED":
        raise ValueError("Only a finished backtest can be reviewed.")
    snap = snapshot(job)
    if status == "ACCEPTED AS EVIDENCE":
        if snap["synthetic_runs"]:
            raise ValueError("Results that include simulated (SYNTHETIC) days cannot be accepted as evidence.")
        if snap["sample"] != "OK":
            raise ValueError("The signal sample is too small to be accepted as evidence.")
    note = str(note or "").strip()[:1000]
    if status in ("ACCEPTED AS EVIDENCE", "REJECTED") and not note:
        raise ValueError("Add a note that says why.")
    reviews = load(data_dir)
    prev = reviews.get(job["id"], {})
    rec = {**snap, "status": status, "note": note, "reviewer": str(reviewer or "Local user")[:60],
           "ts": int(time.time() * 1000), "history": (prev.get("history") or [])[-20:] + (
               [{"status": prev["status"], "ts": prev["ts"], "note": prev.get("note", "")}] if prev else [])}
    reviews[job["id"]] = rec
    if len(reviews) > MAX_REVIEWS:
        for k in sorted(reviews, key=lambda k: reviews[k]["ts"])[:-MAX_REVIEWS]:
            reviews.pop(k)
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"reviews": reviews}, indent=1), encoding="utf-8")
    return rec


# ---- audit of settings changes made through the app ----

def audit(data_dir: Path, what: str, detail: str = "", who: str = "Local user") -> None:
    try:
        p = Path(data_dir) / "audit.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": int(time.time() * 1000), "who": who[:60], "what": what[:80],
                                 "detail": detail[:300]}) + "\n")
    except OSError:
        pass


def audit_tail(data_dir: Path, limit: int = 200) -> list[dict[str, Any]]:
    p = Path(data_dir) / "audit.jsonl"
    try:
        with open(p, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 300_000))
            lines = fh.read().decode("utf-8", "replace").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


# ---- local user profile (single local user; no login) ----

def profile(data_dir: Path) -> dict[str, Any]:
    try:
        v = json.loads((Path(data_dir) / "user_profile.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        v = {}
    return {"name": str(v.get("name") or "Local user")[:60], "role": "Owner"}


def save_profile(data_dir: Path, name: str) -> dict[str, Any]:
    name = " ".join(str(name or "").split())[:60]
    if not name:
        raise ValueError("Enter a name.")
    p = Path(data_dir) / "user_profile.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"name": name}), encoding="utf-8")
    return profile(data_dir)
