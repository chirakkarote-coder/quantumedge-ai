"""ORACLE independent models, calibration, ensemble and Meta-ORACLE research (ORACLE-TECH-001 v2.0 Parts XVI-XIX).

Every model here forecasts the direction class (UP / SIDEWAYS / DOWN) of the index over the next 1, 5 or 15
minutes, from index 1-minute bars only, at the same forecast times as the live engines. Features at minute m
use only bars that have closed by m (point in time). The class threshold comes from the training days.

Models (independent information where the index alone allows it):
  CLIM   base rate per horizon (the baseline every model must beat)
  EMP    last-H move x above/below the open (same buckets as the live emp-cond-1.0 engine)
  VOL    volatility oracle: P(|move| > threshold) from the session's realised volatility so far (no direction)
  TREND  market-structure oracle: distance from the open in units of realised volatility x time of day
Options, order-flow, sentiment and breadth oracles need data this replay does not have (see the gap report).

Ensemble (Super Oracle): log-linear pool with weights chosen on validation days (grid over the simplex).
Calibration: one temperature per horizon, fitted on validation days.
Meta-ORACLE: separate pool weights per volatility state (low / normal / high realised volatility, cut points
from training days), with fallback to the global pool when a state has too few validation rows.

All choices are made on validation days and scored once on later test days. Research only: nothing here
changes the live ORACLE, and no model is promoted without approval.
"""
from __future__ import annotations

import itertools
import math
from typing import Any

from .validation import CLASSES, ENGINES, SESSION_MIN, Day, _median

MODELS = ("CLIM", "EMP", "VOL", "TREND")
ALPHA = 20.0
TEMPS = (0.6, 0.7, 0.8, 0.9, 1.0, 1.15, 1.3, 1.5, 1.8)
MIN_STATE_ROWS = 300


def _cls(r: float, th: float) -> str:
    return "UP" if r > th else "DOWN" if r < -th else "SIDEWAYS"


def _ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


# ---------------------------------------------------------------- point-in-time rows
def day_rows(d: Day) -> list[dict[str, Any]]:
    """One row per forecast time per horizon: features from closed bars only, plus the realised H-minute return."""
    rows = []
    p0 = d.price(0)
    rets = [math.log(d.price(i) / d.price(i - 1)) for i in range(1, SESSION_MIN + 1)]
    for H in ENGINES:
        for m in range(0, SESSION_MIN - H + 1, H):
            p, pt, pp = d.price(m), d.price(m + H), d.price(max(0, m - H))
            if not (p and pt and pp):
                continue
            past = rets[max(0, m - 30):m]
            rv = math.sqrt(sum(x * x for x in past) / len(past)) if len(past) >= 5 else None
            rows.append({"day": d.day, "H": H, "m": m, "prev": math.log(p / pp), "above": p >= p0,
                         "ropen": math.log(p / p0), "rv": rv, "r": math.log(pt / p), "spot": p, "target": pt})
    return rows


# ---------------------------------------------------------------- fitting
def _smooth(counts: dict[str, int], base: dict[str, float], alpha: float = ALPHA) -> dict[str, float]:
    n = sum(counts.values())
    return {c: (counts.get(c, 0) + alpha * base[c]) / (n + alpha) for c in CLASSES}


def _tod(m: int) -> int:
    return 0 if m < 60 else 1 if m < 300 else 2          # first hour / middle / last 75 minutes


def _trend_bin(z: float) -> int:
    return -2 if z < -1.5 else -1 if z < -0.5 else 0 if z <= 0.5 else 1 if z <= 1.5 else 2


def fit(train: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for H in ENGINES:
        rs = [r for r in train if r["H"] == H]
        if len(rs) < 50:
            continue
        th = 0.5 * _median([abs(r["r"]) for r in rs])
        base_c = {c: 0 for c in CLASSES}
        emp: dict[tuple, dict[str, int]] = {}
        trend: dict[tuple, dict[str, int]] = {}
        rvs = sorted(r["rv"] for r in rs if r["rv"])
        rv_lo = rvs[len(rvs) // 3] if rvs else None
        rv_hi = rvs[2 * len(rvs) // 3] if rvs else None
        k_num = k_den = 0.0
        for r in rs:
            c = _cls(r["r"], th)
            base_c[c] += 1
            ke = (_cls(r["prev"], th) if r["prev"] else "SIDEWAYS", r["above"])
            emp.setdefault(ke, {x: 0 for x in CLASSES})[c] += 1
            if r["rv"]:
                kt = (_trend_bin(r["ropen"] / (r["rv"] * math.sqrt(max(r["m"], 1)))), _tod(r["m"]))
                trend.setdefault(kt, {x: 0 for x in CLASSES})[c] += 1
                k_num += r["r"] ** 2
                k_den += r["rv"] ** 2 * H
        n = sum(base_c.values())
        base = {c: base_c[c] / n for c in CLASSES}
        out[H] = {"th": th, "base": base, "emp": emp, "trend": trend, "rv_cut": (rv_lo, rv_hi),
                  "vol_k": math.sqrt(k_num / k_den) if k_den else 1.0, "n": n}
    return out


def predict(F: dict[int, dict[str, Any]], r: dict[str, Any]) -> dict[str, dict[str, float]] | None:
    f = F.get(r["H"])
    if f is None:
        return None
    th, base = f["th"], f["base"]
    out = {"CLIM": dict(base)}
    ke = (_cls(r["prev"], th) if r["prev"] else "SIDEWAYS", r["above"])
    out["EMP"] = _smooth(f["emp"].get(ke, {}), base)
    if r["rv"]:
        s = max(r["rv"] * math.sqrt(r["H"]) * f["vol_k"], 1e-9)
        p_move = 2 * (1 - _ncdf(th / s))
        up_share = base["UP"] / max(base["UP"] + base["DOWN"], 1e-9)
        out["VOL"] = {"UP": p_move * up_share, "DOWN": p_move * (1 - up_share), "SIDEWAYS": 1 - p_move}
        kt = (_trend_bin(r["ropen"] / (r["rv"] * math.sqrt(max(r["m"], 1)))), _tod(r["m"]))
        out["TREND"] = _smooth(f["trend"].get(kt, {}), base)
    else:
        out["VOL"] = dict(base)
        out["TREND"] = dict(base)
    for k, p in out.items():                                    # keep every probability away from 0
        z = sum(max(v, 1e-4) for v in p.values())
        out[k] = {c: max(p[c], 1e-4) / z for c in CLASSES}
    return out


def vol_state(F: dict[int, dict[str, Any]], r: dict[str, Any]) -> str:
    lo, hi = F[r["H"]]["rv_cut"]
    if not r["rv"] or lo is None:
        return "UNKNOWN"
    return "LOW" if r["rv"] < lo else "HIGH" if r["rv"] > hi else "NORMAL"


# ---------------------------------------------------------------- pooling and calibration
def pool(ps: dict[str, dict[str, float]], w: dict[str, float], T: float = 1.0) -> dict[str, float]:
    lg = {c: sum(w[k] * math.log(ps[k][c]) for k in w if w[k]) / T for c in CLASSES}
    mx = max(lg.values())
    e = {c: math.exp(v - mx) for c, v in lg.items()}
    z = sum(e.values())
    return {c: e[c] / z for c in CLASSES}


def _ll(p: dict[str, float], c: str) -> float:
    return -math.log(max(p[c], 1e-9))


WEIGHT_GRID = [dict(zip(MODELS, w)) for w in itertools.product((0, 0.25, 0.5, 0.75, 1.0), repeat=len(MODELS))
               if abs(sum(w) - 1.0) < 1e-9]


def choose_weights(items: list[tuple[dict[str, dict[str, float]], str]]) -> tuple[dict[str, float], float]:
    best, best_ll = {"CLIM": 1.0, "EMP": 0, "VOL": 0, "TREND": 0}, math.inf
    for w in WEIGHT_GRID:
        ll = sum(_ll(pool(ps, w), c) for ps, c in items) / max(len(items), 1)
        if ll < best_ll:
            best, best_ll = w, ll
    return best, best_ll


def choose_temp(items: list[tuple[dict[str, dict[str, float]], str]], w: dict[str, float]) -> float:
    return min(TEMPS, key=lambda T: sum(_ll(pool(ps, w, T), c) for ps, c in items))


# ---------------------------------------------------------------- scoring
def score(items: list[tuple[dict[str, float], str]]) -> dict[str, Any]:
    n = len(items)
    if not n:
        return {"n": 0}
    ll = sum(_ll(p, c) for p, c in items) / n
    br = sum(sum((p[k] - (1.0 if k == c else 0.0)) ** 2 for k in CLASSES) for p, c in items) / n
    acc = sum(max(p, key=p.get) == c for p, c in items) / n
    bins: dict[int, list[tuple[float, bool]]] = {}
    for p, c in items:
        mp = max(p.values())
        bins.setdefault(min(9, int(mp * 10)), []).append((mp, max(p, key=p.get) == c))
    ece = sum(len(b) / n * abs(sum(x for x, _ in b) / len(b) - sum(h for _, h in b) / len(b)) for b in bins.values())
    return {"n": n, "log_loss": round(ll, 4), "brier": round(br, 4), "accuracy": round(acc, 4),
            "calibration_error": round(ece, 4)}


# ---------------------------------------------------------------- walk-forward over the models
def research(days: list[Day], folds: list[dict[str, tuple[int, int]]], train_days: int = 120,
             embargo: int = 0) -> dict[str, Any]:
    """folds: index ranges into the sorted days, as built by replay.walk_forward ({"val": (a, b), "test": (c, d)})."""
    days = sorted(days, key=lambda d: d.day)
    rows = [day_rows(d) for d in days]

    def train_rows(end: int) -> list[dict[str, Any]]:
        a = max(0, end - embargo - train_days)
        return [r for i in range(a, max(a, end - embargo)) for r in rows[i]]

    def preds(F, idx: range) -> list[tuple[dict[str, Any], dict[str, dict[str, float]], str]]:
        out = []
        for i in idx:
            for r in rows[i]:
                ps = predict(F, r)
                if ps:
                    out.append((r, ps, _cls(r["r"], F[r["H"]]["th"])))
        return out

    names = list(MODELS) + ["ENSEMBLE", "ENSEMBLE_CAL", "META"]
    agg: dict[int, dict[str, list]] = {H: {k: [] for k in names} for H in ENGINES}
    daily: dict[int, dict[str, dict[Any, list[float]]]] = {H: {k: {} for k in names} for H in ENGINES}
    fold_out = []
    for k, f in enumerate(folds):
        Fv = fit(train_rows(f["val"][0]))
        val = preds(Fv, range(*f["val"]))
        Ft = fit(train_rows(f["test"][0]))
        test = preds(Ft, range(*f["test"]))
        chosen = {}
        for H in ENGINES:
            vh = [(ps, c) for r, ps, c in val if r["H"] == H]
            if not vh:
                continue
            w, _ = choose_weights(vh)
            T = choose_temp(vh, w)
            per_state = {}
            for stt in ("LOW", "NORMAL", "HIGH"):
                vs = [(ps, c) for r, ps, c in val if r["H"] == H and vol_state(Fv, r) == stt]
                per_state[stt] = choose_weights(vs)[0] if len(vs) >= MIN_STATE_ROWS else None
            chosen[H] = {"weights": w, "temperature": T, "meta_weights": per_state}
            for r, ps, c in test:
                if r["H"] != H:
                    continue
                stt = vol_state(Ft, r)
                wm = per_state.get(stt) or w
                out = {**{m: ps[m] for m in MODELS}, "ENSEMBLE": pool(ps, w), "ENSEMBLE_CAL": pool(ps, w, T),
                       "META": pool(ps, wm, T)}
                for name, p in out.items():
                    agg[H][name].append((p, c))
                    daily[H][name].setdefault(r["day"], []).append(_ll(p, c))
        fold_out.append({"fold": k + 1, "chosen": {f"{H}M": v for H, v in chosen.items()}})
    result: dict[str, Any] = {"folds": fold_out, "by_horizon": {}}
    for H in ENGINES:
        rowsH = {}
        for name in names:
            sc = score(agg[H][name])
            dd = [(sum(v) / len(v)) - (sum(daily[H]["CLIM"][dk]) / len(daily[H]["CLIM"][dk]))
                  for dk, v in daily[H][name].items() if dk in daily[H]["CLIM"]]
            if name != "CLIM" and len(dd) >= 5:
                from .replay import _block_bootstrap
                ci = _block_bootstrap(dd)
                sc["ll_minus_clim_ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
                sc["beats_baseline"] = bool(ci and ci[1] < 0)
            rowsH[name] = sc
        result["by_horizon"][f"{H}M"] = rowsH
    return result
