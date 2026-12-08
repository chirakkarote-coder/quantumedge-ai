"""Entry snapshot for the trade journal (Manoj, 8 Dec 2026).

When the engine places a paper entry, this records what the app itself knew at that moment, so the journal can
later rank which signals went with profitable trades (signal attribution). Every value comes from the running
engine: features, regime, ORACLE validation forecasts, the strategy's sub-scores and the option quote. Nothing is
invented: a field the app has no source for is stored as None with a status, never filled in.

Display / research only (decision_use = False). It never changes a decision.
"""
from __future__ import annotations

from typing import Any, Callable

from ..common.enums import Regime

SNAPSHOT_VERSION = "journal-snapshot-1.0"

# Regime families used by the journal matrix (the 20-regime taxonomy grouped; see formulas.py).
REGIME_FAMILY: dict[int, str] = {
    1: "Trend", 2: "Trend", 3: "Trend", 7: "Trend", 8: "Trend", 9: "Trend",
    4: "Reversal", 10: "Reversal", 6: "Reversal", 12: "Reversal",
    5: "Breakout", 11: "Breakout",
    13: "Range", 14: "Range", 15: "Range", 17: "Range",
    16: "Volatile", 18: "Volatile", 19: "Volatile",
    20: "Choppy",
}
NO_SOURCE = {
    "vix": "India VIX is not in the DhanHQ data plan used by the app",
    "fii_activity": "No intraday FII feed; NSE publishes FII/DII cash figures only after the close",
    "dii_activity": "No intraday DII feed; NSE publishes FII/DII cash figures only after the close",
    "sector_leader": "No sector index feed in the data plan",
}


def regime_family(code: int | None) -> str:
    return REGIME_FAMILY.get(int(code), "Unclassified") if code else "Unclassified"


def _num(v: Any) -> float | None:
    try:
        return None if v is None else round(float(v), 4)
    except (TypeError, ValueError):
        return None


def _oracle_at(p: Any, u: str, now: int) -> dict[str, Any]:
    """Newest ORACLE validation forecast per horizon issued at or before now (1M, 5M, 15M)."""
    out: dict[str, Any] = {}
    try:
        st = p.ofv.u.get(u)
    except Exception:  # noqa: BLE001
        st = None
    if st is None:
        return out
    for fid in reversed(st.order):
        r = st.recs.get(fid) or {}
        eng = r.get("engine")
        if not eng or eng in out or (r.get("created_ms") or 0) > now:
            continue
        pmap = r.get("p") or {}
        out[eng] = {"direction": r.get("predicted_direction"), "p_max": _num(max(pmap.values()) if pmap else None),
                    "confidence": r.get("confidence"), "forecast_id": fid, "created_ms": r.get("created_ms")}
        if len(out) >= 3:
            break
    return out


def checklist(direction: int, regime: dict, ctx: dict, feats: dict, sub: dict) -> list[dict[str, Any]]:
    """Entry checklist evaluated from the engine's own numbers (rules listed in formulas.py)."""
    d = 1 if (direction or 0) > 0 else -1
    close, vwap = ctx.get("close"), ctx.get("vwap")
    st = ctx.get("structure") or {}
    trend = st.get("trend") if isinstance(st, dict) else None
    pcr, rvol, bu = ctx.get("pcr"), ctx.get("rvol"), ctx.get("buildup")
    rc = regime.get("regime_code")
    rdir = regime.get("direction")

    def item(key: str, label: str, ok: bool | None, value: Any, rule: str, status: str = "OK") -> dict[str, Any]:
        return {"key": key, "label": label, "pass": ok, "value": value, "rule": rule, "status": status}

    out = [
        item("regime", "Market regime confirmed", None if rc is None else (str(regime.get("status") or "").startswith("CLASSIFIED") and
             ((sub.get("regime_suitability") or 0) >= 1 if "regime_suitability" in sub else True)),
             f"{regime.get('regime_name')} · {regime.get('status')}",
             "regime CLASSIFIED (label held for 2 evaluations, with or without data limitations) and (when the strategy scores it) the strategy is eligible in it",
             "OK" if rc is not None else "NO DATA"),
        item("trend", "Trend alignment", None if not (rdir or trend) else ((rdir == d) if rdir else
             (str(trend).lower() == ("up" if d > 0 else "down"))),
             trend or rdir, "regime direction (else 5-min structure trend) points the same way as the trade"),
        item("volume", "Volume above average", None if rvol is None else rvol > 1.0, _num(rvol), "relative volume (futures) > 1.0"),
        item("vwap", "VWAP support", None if close is None or vwap is None else ((close - vwap) * d > 0),
             None if close is None or vwap is None else round(close - vwap, 2), "index above VWAP for a long call, below for a long put"),
        item("pcr", "PCR confirmation", None if pcr is None else ((pcr >= 1.0) if d > 0 else (pcr < 1.0)), _num(pcr),
             "PCR (OI) ≥ 1.0 for a bullish trade, < 1.0 for a bearish one (draft rule)"),
        item("oi", "OI confirmation", None if not bu else (bu in (("LONG_BUILDUP", "SHORT_COVERING") if d > 0 else ("SHORT_BUILDUP", "LONG_UNWINDING"))),
             bu, "futures price/OI build-up agrees with the trade direction"),
        item("forecast", "ORACLE forecast alignment", None if sub.get("forecast_alignment") is None else sub["forecast_alignment"] >= 0.6,
             sub.get("forecast_alignment"), "strategy sub-score forecast_alignment ≥ 0.60"),
        item("fii", "FII confirmation", None, None, "needs an intraday FII flow feed", "NO SOURCE"),
    ]
    return out


def entry_snapshot(p: Any, c: Any, iv_rank: Callable[[str, float | None], dict] | None = None) -> dict[str, Any]:
    u, now = c.underlying, p.now_ms
    feat = p.latest_features.get(u) or {}
    ctx = dict(feat.get("ctx") or {})
    regime = dict(p.latest_regime.get(u) or {})
    if regime.get("regime_code") and not regime.get("direction"):
        code = regime["regime_code"]
        regime["direction"] = 1 if code in (1, 2, 3, 4, 5, 18) else -1 if code in (7, 8, 9, 10, 11, 19) else 0
    feats = {k: _num((v or {}).get("evidence")) for k, v in (feat.get("values") or {}).items()}
    fams = {k: _num((v or {}).get("F")) for k, v in (feat.get("families") or {}).items()}
    sub = dict(getattr(c, "sub_scores", {}) or {})

    legs = []
    for l in c.legs:
        g: dict[str, Any] = {"instrument_id": l.instrument_id, "side": l.side, "kind": l.kind, "strike": l.strike,
                             "expiry": l.expiry, "lot_size": l.lot_size, "ref_bid": l.ref_bid, "ref_ask": l.ref_ask,
                             "delta": _num(l.delta), "iv": _num(l.iv), "gamma": None, "theta": None, "vega": None,
                             "oi": None, "volume": None, "greeks_source": None}
        try:
            from ..p07_strategy.engine import MarketContext
            chains = {e: ch for (uu, e), ch in p.cvmd.chains.items() if uu == u}
            mctx = MarketContext(u, now, None, None, [], chains, p.cvmd.latest, p.universe, p.session_date)  # type: ignore[arg-type]
            q = p.strategy.quote(mctx, l.expiry, l.strike, l.kind)
            if q is not None:
                p.strategy._fill_greeks(q, mctx)
                g.update(delta=_num(q.delta), gamma=_num(q.gamma), theta=_num(q.theta), vega=_num(q.vega), iv=_num(q.iv),
                         oi=q.oi, volume=q.volume, greeks_source=q.source)
        except Exception:  # noqa: BLE001  snapshot must never stop an entry
            pass
        legs.append(g)

    ivr: dict[str, Any] = {"status": "NOT COMPUTED", "why": "IV history not connected to this run"}
    if iv_rank is not None:
        try:
            ivr = iv_rank(u, ctx.get("atm_iv"))
        except Exception as e:  # noqa: BLE001
            ivr = {"status": "NOT COMPUTED", "why": f"IV history unreadable: {type(e).__name__}"}

    spread = None
    if legs and legs[0]["ref_bid"] and legs[0]["ref_ask"]:
        mid = (legs[0]["ref_bid"] + legs[0]["ref_ask"]) / 2
        spread = {"abs": round(legs[0]["ref_ask"] - legs[0]["ref_bid"], 2),
                  "pct": round(100 * (legs[0]["ref_ask"] - legs[0]["ref_bid"]) / mid, 3) if mid else None}

    st = ctx.get("structure")
    return {
        "version": SNAPSHOT_VERSION, "ts_ms": now, "underlying": u, "direction": c.direction,
        "regime": {"code": regime.get("regime_code"), "name": regime.get("regime_name") or "Unclassified",
                   "family": regime_family(regime.get("regime_code")), "status": regime.get("status"),
                   "confidence": _num(regime.get("confidence")), "band": regime.get("confidence_band"),
                   "agreement": _num(regime.get("agreement")), "direction": regime.get("direction"),
                   "dimensions": regime.get("dimensions") or {}, "composite_D": _num(regime.get("composite_D"))},
        "market": {"spot": _num(ctx.get("close")), "vwap": _num(ctx.get("vwap")), "pcr": _num(ctx.get("pcr")),
                   "max_pain": _num(ctx.get("max_pain")), "atm_iv": _num(ctx.get("atm_iv")), "atm_strike": ctx.get("atm_strike"),
                   "adx": _num(ctx.get("adx")), "rvol": _num(ctx.get("rvol")), "buildup": ctx.get("buildup"),
                   "liquidity": ctx.get("liquidity_state"), "structure_trend": st.get("trend") if isinstance(st, dict) else None,
                   "atr_pct_percentile": _num(ctx.get("atr_pct_percentile")), "chop": _num(ctx.get("chop"))},
        "no_source": NO_SOURCE,
        "iv_rank": ivr,
        "features": feats, "families": fams,
        "strategy": {"score": _num(getattr(c, "score", None)), "sub_scores": sub, "structure": c.structure,
                     "strategy_name": getattr(c, "strategy_name", c.strategy_id)},
        "oracle": _oracle_at(p, u, now),
        "legs": legs, "spread_at_decision": spread,
        "checklist": checklist(c.direction, regime, ctx, feats, sub),
        "decision_use": False,
    }
