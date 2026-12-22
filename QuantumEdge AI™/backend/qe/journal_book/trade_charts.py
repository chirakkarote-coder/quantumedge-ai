"""Payoff of one saved paper trade (Manoj, 22 Dec 2026), rebuilt from what the trade itself saved.

The payoff uses the legs in the entry snapshot (strike, kind, expiry, IV, quote), the price actually paid and the
trade's own costs. If any of those is missing the payoff is withheld with the reason; nothing is filled in.
Display only: it never changes a decision or a saved record."""
from __future__ import annotations

from typing import Any

from ..common.clock import ms_to_ist
from ..p04_features import black76
from ..p07_strategy.payoff import payoff_profile, years_to_expiry

MAX_BASIS_PCT = 1.5        # an implied futures basis beyond this is not believable, so it is not used
EXIT_SPOT_MAX_AGE_MS = 15_000


def _missing(why: str) -> dict[str, Any]:
    return {"status": "NOT AVAILABLE", "why": why}


def _implied_basis(spot: float, leg: dict[str, Any], mid: float, now_ms: int) -> float:
    """The forward at which the saved IV reproduces the saved mid quote, minus the index (options price off futures)."""
    T, sig = years_to_expiry(leg["expiry"], now_ms), leg["iv"] / 100
    lo, hi = spot * (1 - MAX_BASIS_PCT / 100), spot * (1 + MAX_BASIS_PCT / 100)
    up = 1 if leg["kind"] == "CE" else -1

    def diff(F: float) -> float:
        return up * (black76.price(F, leg["strike"], T, sig, leg["kind"]) - mid)
    if diff(lo) > 0 or diff(hi) < 0:
        return 0.0
    for _ in range(60):
        m = (lo + hi) / 2
        lo, hi = (lo, m) if diff(m) > 0 else (m, hi)
    return (lo + hi) / 2 - spot


def trade_payoff(t: dict[str, Any]) -> dict[str, Any]:
    s = t.get("entry_snapshot") or {}
    legs, spot, qty = s.get("legs") or [], (s.get("market") or {}).get("spot"), t.get("qty")
    if not legs:
        return _missing("this trade has no saved entry snapshot (taken before the 8 Dec build)")
    if not spot or not qty or t.get("entry_value") is None:
        return _missing("the index level, quantity or entry price was not saved with this trade")
    if any(l.get("strike") is None or l.get("kind") not in ("CE", "PE") or not l.get("expiry") for l in legs):
        return _missing("a leg was saved without its strike, type or expiry")
    now = s.get("ts_ms") or t.get("entry_ms")
    out = []
    for l in legs:
        bid, ask = l.get("ref_bid"), l.get("ref_ask")
        out.append({"side": l["side"], "kind": l["kind"], "strike": float(l["strike"]), "expiry": l["expiry"],
                    "iv": l.get("iv"), "mid": (bid + ask) / 2 if bid and ask else None,
                    "entry": (ask if l["side"] == "BUY" else bid) or 0.0})
    # Only the net price matters to the payoff, so make the legs add up to the price actually filled.
    net = sum((1 if l["side"] == "BUY" else -1) * l["entry"] for l in out)
    out[0]["entry"] += (t["entry_value"] - net) * (1 if out[0]["side"] == "BUY" else -1)
    basis = 0.0
    if out[0]["expiry"] == ms_to_ist(now).date().isoformat():
        # Expiry day: the feed's IV does not count the hours left to 15:30 the way this model does, so the curve
        # would be too steep. Solve the IV from the saved quote instead (index = forward on the last day).
        for l in out:
            if l["mid"]:
                l["iv"] = (100 * iv) if (iv := black76.implied_vol(l["mid"], spot, l["strike"], years_to_expiry(l["expiry"], now), l["kind"])) else None
        label = "MODEL: Black-76, volatility solved from the entry quote (expiry day)"
    else:
        if out[0]["iv"] and out[0]["mid"]:
            basis = _implied_basis(spot, out[0], out[0]["mid"], now)
        label = "MODEL: Black-76 at the IV saved at entry, matched to the entry quote"
    costs = t.get("costs")
    width = min(3.0, max(0.8, 300 * abs(t["entry_value"]) / spot))
    pf = payoff_profile(out, qty, spot, now, costs=costs or 0.0, width_pct=width, basis=basis)
    if not pf:
        return _missing("the saved legs could not be priced")
    pf["now_curve_label"] = label
    pf.update(status="OK", as_of_ms=now, costs_known=costs is not None, actual=None)
    last = next((m for m in reversed(t.get("marks") or []) if m.get("spot")), None)
    if t.get("net_pnl") is not None:
        fresh = last and t.get("exit_ms") and abs(t["exit_ms"] - last["t"]) <= EXIT_SPOT_MAX_AGE_MS
        pf["actual"] = {"net_pnl": t["net_pnl"], "spot": last["spot"] if fresh else None}
    return pf
