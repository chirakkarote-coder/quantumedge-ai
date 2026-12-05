"""Regime Detection & Early Transition Intelligence (Regime spec v1.0, Phase 2) — ADVISORY ONLY.

Runs beside the existing 20-regime rule classifier (classifier.py) and never replaces it: the existing
regime gates stay in charge of every strategy decision until this engine is validated out of sample
(decision_use is always False here).

What it computes on every decision bar, per underlying, from data the app already has:

  Layers (spec 4)      price, depth, delta, pcr, oi, volume, volatility, breadth, institutional_flow
  Levels (spec 5)      Micro 40% / Trading 40% / Macro 20%, each a weighted mean of its components with
                       the weights of unavailable components renormalised away (and the coverage reported)
  Normalisation (6)    past-only rolling z-score -> tanh(z/2)*100 (min 20 samples), percentile for the
                       volume ratio, direct/table for depth imbalance and VWAP displacement
  Transition (8)       0.30 depth velocity + 0.25 delta velocity + 0.15 OI accel + 0.15 IV change
                       + 0.15 breadth change (renormalised), with the five stages and a history
  State machine (11)   RANGE/BULL/BEAR hysteresis (enter +-60, exit +-40) with ATR-ratio adaptive
                       persistence (10.3), first-candidate / confirmation timestamps and delay
  Classes (7)          14 primary classes + secondary tags, mapped to the existing REG codes

Honest availability (Phase 1 audit): DhanHQ gives no aggressor-side trades (delta UNAVAILABLE), no
history of depth (depth scores only exist for live/recorded sessions), no intraday FII flow, breadth or
sector feeds (UNAVAILABLE). Depth is futures book quantity imbalance (PROXY for the cash book), the
volatility score uses ATM option IV change as a PROXY for India VIX.
"""
from __future__ import annotations

import math
from collections import deque
from statistics import median
from typing import Any

MODEL_VERSION = "regime-intel-0.1.0"
FEATURE_VERSION = "rf-0.1.0"
NORMALISATION_VERSION = "z120-min20-tanh2"
THRESHOLD_VERSION = "spec-v1.0-initial"

ENTER, EXIT = 60.0, 40.0
MIN_Z = 20
WINDOW = 120
FAIL_AFTER_MS = 15 * 60_000
MIN_COVERAGE = 0.5
INSUFFICIENT = "INSUFFICIENT EVIDENCE — REGIME NOT CONFIRMED"

LEVEL_W = {"micro": 0.40, "trading": 0.40, "macro": 0.20}
COMP_W = {
    "micro": {"depth": 0.35, "delta": 0.35, "spread": 0.15, "vwap": 0.15},
    "trading": {"pcr_velocity": 0.20, "oi_velocity": 0.30, "oi_acceleration": 0.15, "volume": 0.15,
                "premium_flow": 0.20},
    "macro": {"volatility": 0.35, "futures_structure": 0.30, "breadth": 0.20, "sector_breadth": 0.15},
}
TRANS_W = {"depth_velocity": 0.30, "delta_velocity": 0.25, "oi_acceleration": 0.15, "iv_change": 0.15,
           "breadth_change": 0.15}

# Permanently unavailable from DhanHQ (Phase 1 audit). Spread is direction-free (spec 5.1: "spread
# expansion alone is not bearish"), so it feeds the low-liquidity tag, not the score.
UNAVAILABLE = {
    "delta": "UNAVAILABLE: feed has no aggressor side",
    "delta_velocity": "UNAVAILABLE: feed has no aggressor side",
    "breadth": "UNAVAILABLE: no constituent breadth feed",
    "breadth_change": "UNAVAILABLE: no constituent breadth feed",
    "sector_breadth": "UNAVAILABLE: no sector feed",
    "spread": "CONTEXT ONLY: spread has no direction; used for the low-liquidity tag",
    "institutional_flow": "UNAVAILABLE: no intraday FII/DII flow",
}

PRIMARY_TO_REG = {
    "Strong Bull Trend": [1], "Bull Trend": [2], "Bull Bias": [3], "Range": [13, 14, 15, 20],
    "Bear Bias": [9], "Bear Trend": [8], "Strong Bear Trend": [7], "Volatility Expansion": [16, 18, 19],
    "Volatility Compression": [17, 14], "Breakout": [5], "Breakdown": [11], "Reversal": [4, 10],
    "Short Covering Rally": [2, 4, 18], "Long Unwinding Selloff": [8, 10, 19],
}


def _clip(x: float, lo: float = -100.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def zscore(hist: deque, x: float | None) -> float | None:
    """Score of x against PAST values only (hist must not yet contain x)."""
    if x is None or len(hist) < MIN_Z:
        return None
    m = sum(hist) / len(hist)
    sd = math.sqrt(sum((v - m) ** 2 for v in hist) / (len(hist) - 1))
    if sd <= 1e-12:
        return 0.0
    return math.tanh(((x - m) / sd) / 2) * 100


def pct_score(hist: deque, x: float | None) -> float | None:
    if x is None or len(hist) < MIN_Z:
        return None
    pct = 100.0 * sum(1 for v in hist if v < x) / len(hist)
    return (pct - 50) * 2


def depth_table(imb: float) -> float:
    a = abs(imb)
    s = 100 if a > 0.30 else 70 if a >= 0.15 else 0
    return math.copysign(s, imb) if s else 0.0


def vwap_table(x: float) -> float:
    """Neutral zone |x| < 0.5 ATR scores 0; [0.5, 1] ATR scores 50; beyond 1 ATR scores 100 (boundaries inclusive upward)."""
    a = abs(x)
    s = 100 if a > 1.0 else 50 if a >= 0.5 else 0
    return math.copysign(s, x) if s else 0.0


def persistence(atr_ratio: float | None) -> int:
    if atr_ratio is None:
        return 5
    if atr_ratio > 1.80:
        return 2
    for lim, n in ((1.50, 3), (1.20, 4), (0.80, 5), (0.60, 7)):
        if atr_ratio >= lim:
            return n
    return 10


def hysteresis(state: str, final: float) -> str:
    """Spec 11: RANGE enters BULL/BEAR at +-60; BULL holds until < +40 (BEAR until > -40); a direct flip needs +-60."""
    if state == "RANGE":
        return "BULL" if final >= ENTER else "BEAR" if final <= -ENTER else "RANGE"
    if state == "BULL":
        return "BEAR" if final <= -ENTER else "RANGE" if final < EXIT else "BULL"
    return "BULL" if final >= ENTER else "RANGE" if final > -EXIT else "BEAR"


def level(name: str, comps: dict[str, float | None]) -> tuple[float | None, float]:
    """Weighted mean over available components, weights renormalised; returns (score, coverage of weight)."""
    w = COMP_W[name]
    have = {k: v for k, v in comps.items() if v is not None and k in w}
    cov = sum(w[k] for k in have)
    if cov <= 0:
        return None, 0.0
    return sum(w[k] * v for k, v in have.items()) / cov, cov


def _sgn(x: float | None) -> int:
    return 0 if not x else (1 if x > 0 else -1)


class _U:
    def __init__(self) -> None:
        self.h: dict[str, deque] = {}
        self.prev: dict[str, Any] = {}
        self.state = "RANGE"
        self.state_since: int | None = None
        self.cand: dict[str, Any] | None = None
        self.tr: dict[str, Any] | None = None
        self.events: list[dict[str, Any]] = []
        self.last: dict[str, Any] | None = None
        self.day: str | None = None

    def hist(self, k: str) -> deque:
        return self.h.setdefault(k, deque(maxlen=WINDOW))


# Which past-only history each scored component needs (z-score/percentile inputs), and its raw input name.
COMP_HIST = {"pcr_velocity": ("pcr_vel", "option chain PCR"), "oi_velocity": ("oi_vel", "futures OI"),
             "oi_acceleration": ("oi_acc", "futures OI"), "volume": ("vol_ratio", "futures volume (21 bars)"),
             "premium_flow": ("prem_flow", "option chain with deltas"), "volatility": ("iv_chg", "option chain ATM IV"),
             "futures_structure": ("basis_chg", "futures price (basis)")}
STATE_FILE = "regime_intel_state.json"


class RegimeIntelligence:
    """state_dir: when set, the past-only histories of REAL sessions are saved there and loaded at start,
    so a new session does not wait 20 readings per input (warm start; z-scores of changes, not levels)."""

    def __init__(self, state_dir: Any = None) -> None:
        self.u: dict[str, _U] = {}
        self.state_dir = state_dir
        self.seeded: dict[str, dict[str, Any]] = {}
        self._saved_ms: dict[str, int] = {}
        if state_dir is not None:
            self._load()

    def _path(self) -> Any:
        from pathlib import Path
        return Path(self.state_dir) / STATE_FILE

    def _load(self) -> None:
        import json
        try:
            d = json.loads(self._path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for und, rec in (d.get("underlyings") or {}).items():
            S = self.u.setdefault(und, _U())
            for k, vals in (rec.get("h") or {}).items():
                S.hist(k).extend(float(v) for v in vals[-WINDOW:] if v is not None)
            self.seeded[und] = {"from_session": rec.get("session"), "saved_ms": rec.get("saved_ms"),
                                "readings": {k: len(v) for k, v in S.h.items()}}

    def _save(self, und: str, ts_ms: int, session: str | None) -> None:
        import json
        p = self._path()
        try:
            d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except (OSError, ValueError):
            d = {}
        S = self.u[und]
        d.setdefault("underlyings", {})[und] = {"session": session, "saved_ms": ts_ms,
                                                 "h": {k: [round(x, 6) for x in v] for k, v in S.h.items()}}
        d["note"] = "Past-only histories from REAL sessions for the advisory regime engine's warm start."
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(d), encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass

    # ------------------------------------------------------------------ inputs
    @staticmethod
    def _depth_imbalance(fut_obs: Any) -> tuple[float | None, float | None]:
        """(imbalance, spread %) from the futures book: summed 5-level depth when present, else top of book."""
        if fut_obs is None:
            return None, None
        bq = aq = None
        dp = getattr(fut_obs, "depth", None) or {}
        if dp.get("BID") and dp.get("ASK"):
            bq = sum(float(r[1] or 0) for r in dp["BID"])
            aq = sum(float(r[1] or 0) for r in dp["ASK"])
        elif fut_obs.bid_qty is not None and fut_obs.ask_qty is not None:
            bq, aq = float(fut_obs.bid_qty), float(fut_obs.ask_qty)
        imb = (bq - aq) / (bq + aq) if bq is not None and aq is not None and bq + aq > 0 else None
        sp = None
        if fut_obs.bid and fut_obs.ask and fut_obs.ask >= fut_obs.bid:
            sp = (fut_obs.ask - fut_obs.bid) / ((fut_obs.ask + fut_obs.bid) / 2) * 100
        return imb, sp

    @staticmethod
    def _atm_pair(chain: Any, spot: float | None) -> dict[str, Any] | None:
        if chain is None or spot is None:
            return None
        try:
            strikes = chain.strikes()
            atm = min(strikes, key=lambda k: abs(k - spot))
            ce, pe = chain.row(atm, "CE"), chain.row(atm, "PE")
        except Exception:  # noqa: BLE001
            return None
        if not ce or not pe:
            return None

        def mid(r: Any) -> float | None:
            return (r.bid + r.ask) / 2 if r.bid and r.ask else r.ltp
        return {"strike": atm, "ce": mid(ce), "pe": mid(pe), "dce": ce.delta, "dpe": pe.delta}

    # ------------------------------------------------------------------ update
    def update(self, und: str, ts_ms: int, ctx: dict[str, Any], fut_obs: Any = None, chain: Any = None,
               days_to_expiry: float | None = None, existing_code: int | None = None,
               session: str | None = None, real: bool = False) -> dict[str, Any]:
        S = self.u.setdefault(und, _U())
        if session and session != S.day:                       # intraday deltas never cross a session
            S.day, S.prev = session, {}
        p = S.prev
        close, atr, vwap = ctx.get("close"), ctx.get("atr"), ctx.get("vwap")
        d_price = close - p["close"] if close is not None and p.get("close") is not None else None
        comp: dict[str, float | None] = {}
        raw: dict[str, Any] = {}
        prov: dict[str, str] = dict(UNAVAILABLE)

        def zs(key: str, x: float | None, percentile: bool = False) -> float | None:
            h = S.hist(key)
            s = (pct_score if percentile else zscore)(h, x)
            if x is not None:
                h.append(x)
            return s

        # Micro ---------------------------------------------------------------------------
        imb, spread = self._depth_imbalance(fut_obs)
        raw.update(depth_imbalance=imb, spread_pct=spread)
        comp["depth"] = depth_table(imb) if imb is not None else None
        prov["depth"] = "PROXY: futures book quantity imbalance" if imb is not None else "UNAVAILABLE: no futures book"
        dvel = imb - p["imb"] if imb is not None and p.get("imb") is not None else None
        depth_vel = zs("depth_vel", dvel)
        spread_pct_rank = zs("spread", spread, percentile=True)
        if vwap is not None and atr:
            x = (close - vwap) / atr
            raw["vwap_displacement_atr"] = x
            comp["vwap"] = vwap_table(x)
            prov["vwap"] = "PROXY: futures-volume VWAP (index has no volume)"
        else:
            comp["vwap"] = None
            prov["vwap"] = "WARMING UP"
        comp["delta"] = comp["spread"] = None

        # Trading -------------------------------------------------------------------------
        pcr = ctx.get("pcr")
        comp["pcr_velocity"] = zs("pcr_vel", pcr - p["pcr"] if pcr is not None and p.get("pcr") is not None else None)
        prov["pcr_velocity"] = "REAL: chain OI PCR, rising PCR read as put writing (bullish)"
        oi = ctx.get("fut_oi")
        oi_vel = oi - p["oi"] if oi is not None and p.get("oi") is not None else None
        oi_acc = oi_vel - p["oi_vel"] if oi_vel is not None and p.get("oi_vel") is not None else None
        z_ov, z_oa = zs("oi_vel", oi_vel), zs("oi_acc", oi_acc)
        # OI rising with price = fresh longs (bullish); OI rising against price = fresh shorts (bearish).
        # Falling OI (covering/unwinding) is read by the tags, so velocity only scores when OI builds.
        sp = _sgn(d_price)
        comp["oi_velocity"] = sp * max(z_ov, 0.0) if z_ov is not None and sp else (0.0 if z_ov is not None else None)
        comp["oi_acceleration"] = sp * max(z_oa, 0.0) if z_oa is not None and sp else (0.0 if z_oa is not None else None)
        prov["oi_velocity"] = prov["oi_acceleration"] = "REAL: near-month futures OI, signed by price change"
        fv = ctx.get("fut_volumes") or []
        vr = None
        if len(fv) >= 21 and sum(fv[-21:-1]) > 0:
            vr = fv[-1] / (sum(fv[-21:-1]) / 20)
        vp = zs("vol_ratio", vr, percentile=True)
        comp["volume"] = (sp * max(vp, 0.0) if sp else 0.0) if vp is not None else None
        prov["volume"] = "PROXY: futures volume ratio (percentile), signed by price change"
        atm = self._atm_pair(chain, close)
        flow = None
        q = p.get("atm")
        if atm and q and atm["strike"] == q["strike"] and d_price is not None and None not in (
                atm["ce"], atm["pe"], q["ce"], q["pe"], q["dce"], q["dpe"]):
            r_ce = (atm["ce"] - q["ce"]) - q["dce"] * d_price
            r_pe = (atm["pe"] - q["pe"]) - q["dpe"] * d_price
            flow = r_ce - r_pe
        raw["premium_flow_residual"] = flow
        comp["premium_flow"] = zs("prem_flow", flow)
        prov["premium_flow"] = ("ESTIMATED: ATM CE minus PE premium change after removing delta x spot move"
                                if atm and atm.get("dce") is not None else "UNAVAILABLE: no chain deltas")

        # Macro ---------------------------------------------------------------------------
        iv = ctx.get("atm_iv")
        d_iv = iv - p["iv"] if iv is not None and p.get("iv") is not None else None
        z_iv = zs("iv_chg", d_iv)
        comp["volatility"] = -z_iv if z_iv is not None else None
        prov["volatility"] = "PROXY: ATM option IV change stands in for India VIX change (rising IV bearish)"
        basis = ctx.get("basis")
        if basis is None and ctx.get("fut_close") is not None and close is not None:
            basis = ctx["fut_close"] - close
        comp["futures_structure"] = zs("basis_chg", basis - p["basis"] if basis is not None and p.get("basis") is not None else None)
        prov["futures_structure"] = "REAL: futures basis change (premium widening read as bullish)"
        comp["breadth"] = comp["sector_breadth"] = None

        # ATR ratio (past-only baseline) -------------------------------------------------
        ha = S.hist("atr")
        atr_ratio = atr / median(ha) if atr and len(ha) >= MIN_Z and median(ha) > 0 else None
        if atr:
            ha.append(atr)

        # Levels and final -----------------------------------------------------------------
        lv: dict[str, dict[str, Any]] = {}
        for name in ("micro", "trading", "macro"):
            s, cov = level(name, {k: comp.get(k) for k in COMP_W[name]})
            lv[name] = {"score": s, "coverage": round(cov, 3)}
        have = {k: v for k, v in lv.items() if v["score"] is not None}
        wsum = sum(LEVEL_W[k] for k in have)
        final = sum(LEVEL_W[k] * v["score"] for k, v in have.items()) / wsum if wsum else None
        coverage = sum(LEVEL_W[k] * v["coverage"] for k, v in lv.items())
        sufficient = final is not None and coverage >= MIN_COVERAGE and len(have) >= 2

        # Transition ----------------------------------------------------------------------
        tcomp = {"depth_velocity": depth_vel, "delta_velocity": None, "oi_acceleration": comp["oi_acceleration"],
                 "iv_change": comp["volatility"], "breadth_change": None}
        th = {k: v for k, v in tcomp.items() if v is not None}
        tw = sum(TRANS_W[k] for k in th)
        trans = sum(TRANS_W[k] * v for k, v in th.items()) / tw if tw else None

        # State machine with adaptive persistence -------------------------------------------
        need = persistence(atr_ratio)
        if atr_ratio is not None and atr_ratio > 1.5 and (final is None or abs(final) < 80):
            need = max(need, 4)       # 10.4: high volatility shortens confirmation only with strong evidence
        prev_state = S.state
        target = hysteresis(S.state, final) if sufficient else S.state
        confirmed_now = None
        if target != S.state:
            if S.cand and S.cand["state"] == target:
                S.cand["n"] += 1
            else:
                S.cand = {"state": target, "n": 1, "first_ms": ts_ms}
            if S.cand["n"] >= need:
                confirmed_now = {"from": S.state, "to": target, "first_candidate_ms": S.cand["first_ms"],
                                 "confirmed_ms": ts_ms, "delay_min": round((ts_ms - S.cand["first_ms"]) / 60000, 1),
                                 "direct_flip": {S.state, target} == {"BULL", "BEAR"}}
                S.state, S.state_since, S.cand = target, ts_ms, None
        else:
            S.cand = None             # evidence reverted: candidate cancelled

        # Transition stages ---------------------------------------------------------------
        stage = "NONE"
        cur_dir = {"BULL": 1, "BEAR": -1}.get(prev_state, 0)
        tdir = _sgn(trans) if trans is not None and abs(trans) >= 40 else 0
        agree = [k for k, v in th.items() if tdir and _sgn(v) == tdir and abs(v) >= 30]
        conflict = [k for k, v in th.items() if tdir and _sgn(v) == -tdir and abs(v) >= 30]
        tr = S.tr
        if confirmed_now and tr and {"BULL": 1, "BEAR": -1, "RANGE": 0}[confirmed_now["to"]] in (tr["dir"], 0):
            tr.update(status="REGIME TRANSITION CONFIRMED", confirmed_ms=ts_ms)
            S.events.append(dict(tr)); S.tr = tr = None
            stage = "REGIME TRANSITION CONFIRMED"
        elif confirmed_now:
            stage = "REGIME TRANSITION CONFIRMED"
            S.events.append({"dir": {"BULL": 1, "BEAR": -1}.get(confirmed_now["to"], 0), "first_warning_ms": None,
                             "status": "REGIME TRANSITION CONFIRMED", "confirmed_ms": ts_ms, **confirmed_now})
        if tr:
            if trans is not None and _sgn(trans) == -tr["dir"] and abs(trans) >= 40:
                tr.update(status="TRANSITION INVALIDATED", ended_ms=ts_ms)
                S.events.append(dict(tr)); S.tr = tr = None
                stage = "TRANSITION INVALIDATED"
            elif ts_ms - tr["first_warning_ms"] >= FAIL_AFTER_MS and (trans is None or abs(trans) < 40):
                tr.update(status="FAILED TRANSITION", ended_ms=ts_ms)
                S.events.append(dict(tr)); S.tr = tr = None
                stage = "FAILED TRANSITION"
            else:
                if tr["status"] == "POTENTIAL TRANSITION" and len(agree) >= 2:
                    tr.update(status="TRANSITION DEVELOPING", developing_ms=ts_ms)
                tr.update(supporting=agree or tr.get("supporting", []), conflicting=conflict)
                stage = tr["status"]
        elif stage == "NONE" and tdir and tdir != cur_dir:
            S.tr = {"dir": tdir, "from": prev_state, "first_warning_ms": ts_ms, "status": "POTENTIAL TRANSITION",
                    "supporting": agree, "conflicting": conflict, "developing_ms": None}
            if len(agree) >= 2:
                S.tr.update(status="TRANSITION DEVELOPING", developing_ms=ts_ms)
            stage = S.tr["status"]
        S.events = S.events[-50:]

        # Tags and primary class -----------------------------------------------------------
        tags: list[str] = []
        oi_d = _sgn(oi_vel)
        if sp and oi_d:
            tags.append({(1, 1): "Long Build-up", (-1, 1): "Short Build-up", (1, -1): "Short Covering",
                         (-1, -1): "Long Unwinding"}[(sp, oi_d)])
        if days_to_expiry is not None and days_to_expiry < 1:
            tags.append("Expiry-Driven")
        if atr_ratio is not None and atr_ratio > 1.5:
            tags.append("High Volatility")
        if z_iv is not None and z_iv > 90:
            tags.append("Volatility Shock")
        if (spread_pct_rank is not None and spread_pct_rank >= 80) or ctx.get("liquidity_state") in ("THIN", "POOR", "LOW"):
            tags.append("Low Liquidity")

        primary = self._primary(S.state, S.cand, final, lv, atr_ratio, z_iv, close, ctx, tags, confirmed_now, sufficient)
        regs = PRIMARY_TO_REG.get(primary, [])
        conf = round(min(abs(final or 0) / 100, 1) * coverage, 3) if sufficient else 0.0
        out = {
            "underlying": und, "ts_ms": ts_ms, "model_version": MODEL_VERSION, "feature_version": FEATURE_VERSION,
            "normalisation_version": NORMALISATION_VERSION, "threshold_version": THRESHOLD_VERSION,
            "status": "ADVISORY — existing regime gates remain in control", "decision_use": False,
            "price_score": comp["vwap"], "depth_score": comp["depth"], "delta_score": None,
            "pcr_score": comp["pcr_velocity"], "oi_score": comp["oi_velocity"], "volume_score": comp["volume"],
            "volatility_score": comp["volatility"], "breadth_score": None, "institutional_flow_score": None,
            "components": {k: (round(v, 1) if v is not None else None) for k, v in comp.items()},
            "provenance": prov, "raw": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in raw.items()},
            "micro_score": _r(lv["micro"]["score"]), "trading_score": _r(lv["trading"]["score"]),
            "macro_score": _r(lv["macro"]["score"]), "levels": lv,
            "final_regime_score": _r(final), "transition_score": _r(trans),
            "transition_components": {k: _r(v) for k, v in tcomp.items()},
            "transition_stage": stage, "transition": dict(S.tr) if S.tr else None,
            "primary_regime": primary if sufficient else INSUFFICIENT, "secondary_regime_tags": tags,
            "candidate_regime": S.cand["state"] if S.cand else None,
            "candidate_bars": f"{S.cand['n']}/{need}" if S.cand else None,
            "confirmed_regime": S.state, "confirmed_since_ms": S.state_since,
            "persistence_required": need, "atr_ratio": _r(atr_ratio, 2),
            "confidence": conf, "confidence_note": "score strength x evidence coverage; NOT a calibrated probability",
            "probability": None, "evidence_coverage": round(coverage, 3),
            "data_quality": "SUFFICIENT" if sufficient else "INSUFFICIENT",
            "existing_regime_code": existing_code, "maps_to_existing": [f"REG{c:02d}" for c in regs],
            "agrees_with_existing": (existing_code in regs) if existing_code and sufficient else None,
            "events": S.events[-10:],
        }
        # Per-component status, so a blank bar says why ------------------------------------
        inputs = {"pcr_velocity": pcr, "oi_velocity": oi, "oi_acceleration": oi, "volume": vr,
                  "premium_flow": flow if atm else None, "volatility": iv, "futures_structure": basis}
        cst: dict[str, str] = {}
        for k, v in comp.items():
            if k in UNAVAILABLE:
                continue
            if v is not None:
                cst[k] = "OK"
            elif k == "depth":
                cst[k] = "NO INPUT: no futures order book in this session"
            elif k == "vwap":
                cst[k] = "NO INPUT: VWAP needs futures volume" if vwap is None else "WARMING UP: ATR not ready"
            elif k in COMP_HIST:
                hk, what = COMP_HIST[k]
                n = len(S.h.get(hk, ()))
                cst[k] = (f"NO INPUT: no {what} in this session" if inputs.get(k) is None and n == 0
                          else f"WARMING UP: {n} of {MIN_Z} past readings")
        out["component_status"] = cst
        missing = sorted({v.split(": ", 1)[1] for v in cst.values() if v.startswith("NO INPUT")})
        out["missing_inputs"] = missing
        out["warm_start"] = self.seeded.get(und)
        out["commentary"] = self._comment(out)
        if real and self.state_dir is not None and ts_ms - self._saved_ms.get(und, 0) >= 300_000:
            self._saved_ms[und] = ts_ms
            self._save(und, ts_ms, session)
        S.prev = {"close": close, "imb": imb, "pcr": pcr, "oi": oi, "oi_vel": oi_vel, "iv": iv, "basis": basis,
                  "atm": atm}
        S.last = out
        return out

    @staticmethod
    def _primary(state: str, cand: dict | None, final: float | None, lv: dict, atr_ratio: float | None,
                 z_iv: float | None, close: float | None, ctx: dict, tags: list[str], confirmed_now: dict | None,
                 sufficient: bool) -> str:
        if not sufficient:
            return INSUFFICIENT
        if confirmed_now and confirmed_now["direct_flip"]:
            return "Reversal"
        orh, orl = ctx.get("orh"), ctx.get("orl")
        if state == "BULL":
            if "Short Covering" in tags:
                return "Short Covering Rally"
            if orh and close and close > orh and (lv["trading"]["score"] or 0) > 0:
                return "Breakout"
            return "Strong Bull Trend" if final >= 80 and (lv["trading"]["score"] or 0) >= 60 else "Bull Trend"
        if state == "BEAR":
            if "Long Unwinding" in tags:
                return "Long Unwinding Selloff"
            if orl and close and close < orl and (lv["trading"]["score"] or 0) < 0:
                return "Breakdown"
            return "Strong Bear Trend" if final <= -80 and (lv["trading"]["score"] or 0) <= -60 else "Bear Trend"
        if (atr_ratio is not None and atr_ratio > 1.5) or (z_iv is not None and z_iv > 90):
            return "Volatility Expansion"
        if atr_ratio is not None and atr_ratio < 0.6:
            return "Volatility Compression"
        if final >= EXIT or (cand and cand["state"] == "BULL"):
            return "Bull Bias"
        if final <= -EXIT or (cand and cand["state"] == "BEAR"):
            return "Bear Bias"
        return "Range"

    @staticmethod
    def _comment(o: dict[str, Any]) -> str:
        if o["data_quality"] != "SUFFICIENT":
            miss = o.get("missing_inputs") or []
            if miss and len(miss) >= 3:
                return (f"Not enough evidence (coverage {o['evidence_coverage']:.0%}): this session has "
                        + "; ".join(m.replace("no ", "", 1) if i else m for i, m in enumerate(miss))
                        + ". A day replayed from DhanHQ index candles has no futures or option chain, so these "
                        "inputs cannot be scored. Recorded DhanHQ sessions or the live feed fill them. "
                        "The existing regime engine stays in charge.")
            return (f"Not enough evidence yet (coverage {o['evidence_coverage']:.0%}). The engine needs at least 20 "
                    "past readings per input before it scores; the existing regime engine stays in charge.")
        s = (f"Advisory read: {o['primary_regime']} (state {o['confirmed_regime']}, score {o['final_regime_score']:+.0f}; "
             f"micro {o['micro_score'] if o['micro_score'] is not None else 'n/a'}, trading "
             f"{o['trading_score'] if o['trading_score'] is not None else 'n/a'}, macro "
             f"{o['macro_score'] if o['macro_score'] is not None else 'n/a'}).")
        if o["candidate_regime"]:
            s += f" A move to {o['candidate_regime']} is building ({o['candidate_bars']} bars needed)."
        if o["transition_stage"] not in ("NONE",):
            s += f" Transition: {o['transition_stage'].lower()}."
        if o["secondary_regime_tags"]:
            s += " Tags: " + ", ".join(o["secondary_regime_tags"]) + "."
        if o["agrees_with_existing"] is False:
            s += " This disagrees with the existing regime engine, which still decides trades."
        return s

    def view(self) -> dict[str, Any]:
        return {"model_version": MODEL_VERSION, "decision_use": False,
                "status": "ADVISORY — not validated; existing regime gates remain in control",
                "unavailable": UNAVAILABLE, "underlyings": {u: s.last for u, s in self.u.items() if s.last}}


def _r(x: float | None, nd: int = 1) -> float | None:
    return round(x, nd) if x is not None else None
