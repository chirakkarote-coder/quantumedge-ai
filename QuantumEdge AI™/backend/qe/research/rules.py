"""User alert rules (display only): simple conditions checked against the running session.

A rule never places, changes or blocks an order. It only shows TRIGGERED in the app.
Rules are saved to <data>/user_rules.json.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any

METRICS = {
    "spot": "Index price",
    "vwap_gap": "Index minus VWAP (points)",
    "pcr": "Put-call ratio (OI, nearest expiry)",
    "atm_iv": "ATM IV %",
    "regime_code": "Regime code (1 to 20)",
    "regime_confidence": "Regime confidence (0 to 1)",
    "basis": "Futures basis (points)",
    "rsi": "RSI 14 on 5-minute bars",
}
OPS = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
       "==": lambda a, b: a == b, "!=": lambda a, b: a != b}
MAX_RULES = 50
_NAME = re.compile(r"^[\w .,:/()%+-]{1,60}$")


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "user_rules.json"


def load(data_dir: Path) -> list[dict[str, Any]]:
    try:
        return json.loads(_path(data_dir).read_text(encoding="utf-8")).get("rules", [])
    except (OSError, ValueError, AttributeError):
        return []


def save(data_dir: Path, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    clean = []
    for r in rules[:MAX_RULES + 1]:
        name = str(r.get("name", "")).strip()
        if not _NAME.match(name):
            raise ValueError("Each rule needs a short name (letters, digits and basic punctuation).")
        if r.get("underlying") not in ("NIFTY", "BANKNIFTY"):
            raise ValueError("Underlying must be NIFTY or BANKNIFTY.")
        if r.get("metric") not in METRICS or r.get("op") not in OPS:
            raise ValueError("Unknown metric or comparison.")
        try:
            value = float(r.get("value"))
        except (TypeError, ValueError):
            raise ValueError(f"'{name}': the value must be a number.") from None
        clean.append({"id": str(r.get("id") or uuid.uuid4().hex[:8]), "name": name, "underlying": r["underlying"],
                      "metric": r["metric"], "op": r["op"], "value": value, "enabled": bool(r.get("enabled", True))})
    if len(clean) > MAX_RULES:
        raise ValueError(f"At most {MAX_RULES} rules.")
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"rules": clean}, indent=1), encoding="utf-8")
    return clean


def metric_values(p: Any, u: str) -> dict[str, float | None]:
    ctx = ((p.latest_features.get(u) or {}).get("ctx") or {}) if p else {}
    reg = (p.latest_regime.get(u) or {}) if p else {}
    rsi = None
    if p is not None:
        try:
            from ..p04_features import indicators as ind
            s = p.candles.get(f"NSE_IDX_{u}", 5)
            closes = [b.close for b in (s.closed if s else [])]
            vals = [v for v in ind.rsi(closes) if v is not None] if len(closes) > 15 else []
            rsi = round(vals[-1], 2) if vals else None
        except Exception:  # noqa: BLE001
            rsi = None
    close, vwap = ctx.get("close"), ctx.get("vwap")
    return {"spot": close, "vwap_gap": round(close - vwap, 2) if close is not None and vwap is not None else None,
            "pcr": ctx.get("pcr"), "atm_iv": ctx.get("atm_iv"), "regime_code": reg.get("regime_code"),
            "regime_confidence": reg.get("confidence"), "basis": ctx.get("basis"), "rsi": rsi}


def evaluate(p: Any, rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cache: dict[str, dict] = {}
    out = []
    for r in rules:
        vals = cache.setdefault(r["underlying"], metric_values(p, r["underlying"]))
        v = vals.get(r["metric"])
        if not r.get("enabled", True):
            state = "OFF"
        elif v is None:
            state = "NO DATA"
        else:
            state = "TRIGGERED" if OPS[r["op"]](v, r["value"]) else "NOT MET"
        out.append({**r, "current": v, "state": state})
    return out
