"""ORACLE multi-horizon heads 1M-60M (Manoj's ORACLE architecture, 5 Dec 2026, corrected second half).

Seven independent forecast heads (1, 3, 5, 10, 15, 30, 60 minutes) share ONE point-in-time feature builder;
each head has its own target threshold, models, calibration and scorecard. Heads never feed each other here,
so one head's error cannot cascade into the next (architecture section 4).

Target (section 5): r = ln(P[t+h] / P[t]). The class threshold is k_h x sigma[t,h], where sigma[t,h] is the
trailing realised volatility of the session so far (at least 5 closed 1-minute bars, else the same minute's
median from the training days) scaled by sqrt(h). k_h is fitted on training days only, per index and horizon,
so that about 40% of training targets are RANGE. A forecast is INSUFFICIENT EVIDENCE (not a direction) when
inputs are missing, the head has too few training rows, or the target would fall after 15:30.

Point in time: a forecast at boundary m (minutes after 09:15) uses only bars that closed by m. Forecast times
are spaced h minutes apart, so a head's labels never overlap within a day (no purge needed inside a day);
days are embargoed between training and test, and a final block of days is held out untouched.

Models: CLIM (base rate, the benchmark everything must beat), LOGIT (multinomial logistic regression on
standardised features, the architecture's benchmark model), and LGBM (LightGBM) only when that library is
installed; without it LGBM reports NOT IMPLEMENTED. HMM regime probabilities are not built yet.

Inputs are index 1-minute bars only. The index has no volume, so "session mean" stands in where a VWAP would
be used, and is labelled that way. Option flow, breadth and futures depth need recorded days first.

Outputs per forecast (section 6): P(UP), P(DOWN), P(RANGE), expected return and points, expected high and low
(P10/P90), expected volatility, confidence (NOT a probability), data coverage, quality grade and an immutable
invalidation level. Research and display only: decision_use False; nothing here feeds strategies or risk.
"""
from __future__ import annotations

import math
import time
from typing import Any, Callable

from .validation import SESSION_MIN, Day

HORIZONS = (1, 3, 5, 10, 15, 30, 60)
BUILD_ORDER = (5, 15, 1, 3, 10, 30, 60)
CLASSES = ("UP", "RANGE", "DOWN")
RANGE_SHARE = 0.40                 # k_h is chosen so about this share of training targets is RANGE
MIN_TRAIN_ROWS = 300
MIN_BARS_SIGMA = 5
VERSION = "oracle-horizons-0.1"
# Research ranges from the architecture (section 15); aspirations, never acceptance criteria.
RESEARCH_RANGE = {1: (52, 55, 58), 3: (53, 56, 60), 5: (54, 57, 62), 10: (54, 58, 63), 15: (55, 59, 64),
                  30: (54, 59, 64), 60: (53, 58, 63)}
FEATURES = ("r1", "r3", "r5", "r15", "r30", "ropen", "dev_mean", "range_pos", "rv_ratio", "tod", "tod2", "gap")
INPUTS_REQUIRED = ("index 1-minute bars", "previous close")


def _preload_openmp() -> None:
    """On Windows, LightGBM and XGBoost need vcomp140.dll (OpenMP). scikit-learn ships and loads it, so import it
    first; then a PC without the Visual C++ runtime still finds the DLL."""
    try:
        import sklearn  # type: ignore  # noqa: F401
    except Exception:  # noqa: BLE001
        pass


def _lgbm():
    try:
        _preload_openmp()
        import lightgbm  # type: ignore
        return lightgbm
    except Exception:  # noqa: BLE001 - not installed
        return None


def _xgb():
    try:
        _preload_openmp()
        import xgboost  # type: ignore
        return xgboost
    except Exception:  # noqa: BLE001
        return None


def _hmm():
    try:
        import numpy as np  # type: ignore
        from hmmlearn.hmm import GaussianHMM  # type: ignore
        return np, GaussianHMM
    except Exception:  # noqa: BLE001
        return None


HMM_STATES = ("TREND UP", "RANGE", "TREND DOWN")
HMM_FEATURES = ("hmm_up", "hmm_range", "hmm_down")


class RegimeHMM:
    """3-state Gaussian HMM on 5-minute index returns (standardised) and their size, fitted on training days only.
    States are named by their mean return. At minute m the probabilities are FILTERED (forward pass over the
    5-minute blocks closed by m), so nothing after m is used."""

    def __init__(self) -> None:
        self.model = None
        self.order: list[int] = []
        self.status = "NOT FITTED"

    @staticmethod
    def obs(d: Day, ref: dict[int, float] | None) -> list[list[float]]:
        out = []
        prev = d.o[0]
        for k in range(SESSION_MIN // 5):
            c = d.c[5 * k + 4]
            s1 = (ref or {}).get((5 * k) // 15) or 0.0005
            z = math.log(c / prev) / (s1 * math.sqrt(5)) if (c and prev) else 0.0
            out.append([z, abs(z)])
            prev = c
        return out

    @staticmethod
    def obs_partial(d: Day, ref: dict[int, float] | None, m: int) -> list[list[float]]:
        """Observations for the 5-minute blocks closed by minute m only."""
        return RegimeHMM.obs(d, ref)[:m // 5] if m >= 5 else []

    def fit(self, seqs: list[list[list[float]]]) -> "RegimeHMM":
        lib = _hmm()
        if lib is None:
            self.status = "NOT IMPLEMENTED (hmmlearn not installed)"
            return self
        np, G = lib
        seqs = [q for q in seqs if q]
        if len(seqs) < 10:
            self.status = "INSUFFICIENT EVIDENCE"
            return self
        import warnings
        X = np.array([o for q in seqs for o in q])
        m = G(n_components=3, covariance_type="diag", n_iter=50, random_state=7)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")          # hmmlearn 0.3.3 uses an array-shape setter NumPy 2.5 deprecates
            m.fit(X, [len(q) for q in seqs])
        self.model = m
        self.order = [int(i) for i in np.argsort(-m.means_[:, 0])]   # highest mean return first = TREND UP
        self.status = "OK"
        return self

    def filtered(self, seq: list[list[float]]) -> list[dict[str, float]]:
        """Filtered state probabilities after each 5-minute block (index k = after block k closed)."""
        if self.model is None or not seq:
            return []
        np, _ = _hmm()
        m = self.model
        ll = m._compute_log_likelihood(np.array(seq))
        out, alpha = [], None
        logA = np.log(m.transmat_ + 1e-300)
        for t in range(len(seq)):
            if alpha is None:
                a = np.log(m.startprob_ + 1e-300) + ll[t]
            else:
                a = np.logaddexp.reduce(alpha[:, None] + logA, axis=0) + ll[t]
            a = a - np.logaddexp.reduce(a)
            alpha = a
            p = np.exp(a)
            out.append({HMM_FEATURES[j]: float(p[i]) for j, i in enumerate(self.order)})
        return out


def add_hmm(rows: list[dict[str, Any]], probs: list[dict[str, float]]) -> None:
    """Attach the filtered HMM probabilities known at each row's minute (blocks closed by m)."""
    for r in rows:
        k = r["m"] // 5 - 1
        r["hmm"] = probs[k] if 0 <= k < len(probs) else None


def _q(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    i = (len(xs) - 1) * q
    lo = int(i)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (i - lo)


# ---------------------------------------------------------------- point-in-time features (shared by every head)
def session_rows(d: Day, H: int, prev_close: float | None = None, sigma_ref: dict[int, float] | None = None) -> list[dict[str, Any]]:
    """One row per forecast time for head H. Features use bars closed by m only; 'r' is the realised target."""
    rows = []
    p0 = d.price(0)
    if not p0:
        return rows
    rets = [0.0] + [math.log(d.c[i] / (d.c[i - 1] if i else d.o[0])) for i in range(SESSION_MIN)]  # rets[k] = bar k-1
    cum_tp, hi, lo = 0.0, -math.inf, math.inf
    tps: list[float] = []
    for m in range(0, SESSION_MIN - H + 1):
        if m:
            k = m - 1
            tp = (d.h[k] + d.lo[k] + d.c[k]) / 3
            cum_tp += tp
            tps.append(tp)
            hi, lo = max(hi, d.h[k]), min(lo, d.lo[k])
        if m % H:
            continue
        p, pt = d.price(m), d.price(m + H)
        if not p or not pt:
            continue
        past = rets[max(1, m - 29):m + 1] if m else []
        rv = math.sqrt(sum(x * x for x in past) / len(past)) if len(past) >= MIN_BARS_SIGMA else None
        ref = (sigma_ref or {}).get(m // 15)
        sig1 = rv if rv else ref                       # per-minute volatility, point in time
        missing = []
        if sig1 is None:
            missing.append("volatility (fewer than 5 bars and no history reference)")
        if prev_close is None:
            missing.append("previous close")

        def back(n: int) -> float | None:
            pb = d.price(m - n) if m - n >= 0 else None
            return math.log(p / pb) / (sig1 * math.sqrt(n)) if (pb and sig1) else None

        mean = cum_tp / len(tps) if tps else p
        f = {"r1": back(1), "r3": back(3), "r5": back(5), "r15": back(15), "r30": back(30),
             "ropen": (math.log(p / p0) / (sig1 * math.sqrt(max(m, 1)))) if sig1 else None,
             "dev_mean": (math.log(p / mean) / (sig1 * math.sqrt(max(m, 1)))) if sig1 else None,
             "range_pos": ((p - lo) / (hi - lo)) if m and hi > lo else 0.5,
             "rv_ratio": (rv / ref) if (rv and ref) else None,
             "tod": m / SESSION_MIN, "tod2": (m / SESSION_MIN) ** 2,
             "gap": (math.log(p0 / prev_close) / (sig1 * math.sqrt(15))) if (prev_close and sig1) else None}
        swing = max(H, 5)
        w_lo = min(d.lo[max(0, m - swing):m] or [p])
        w_hi = max(d.h[max(0, m - swing):m] or [p])
        rows.append({"day": d.day, "H": H, "m": m, "spot": p, "target_px": pt, "r": math.log(pt / p),
                     "sigma_h": (sig1 * math.sqrt(H)) if sig1 else None, "f": f, "missing": missing,
                     "swing_lo": w_lo, "swing_hi": w_hi,
                     "coverage": sum(v is not None for v in f.values()) / len(f)})
    return rows


def sigma_reference(days: list[Day]) -> dict[int, float]:
    """Median per-minute volatility per 15-minute slot from earlier days (used before 5 bars exist)."""
    by: dict[int, list[float]] = {}
    for d in days:
        prev = d.o[0]
        for k in range(SESSION_MIN):
            if d.c[k] and prev:
                by.setdefault(k // 15, []).append(abs(math.log(d.c[k] / prev)))
            prev = d.c[k]
    return {s: _q(v, 0.5) * 1.2533 for s, v in by.items() if v}       # median |r| x sqrt(pi/2) ~ sigma


def label(r: float, sigma_h: float, k: float) -> str:
    th = k * sigma_h
    return "UP" if r > th else "DOWN" if r < -th else "RANGE"


# ---------------------------------------------------------------- models
class Logit:
    """Multinomial logistic regression, L2, full-batch gradient descent on standardised features (pure Python)."""

    def __init__(self, l2: float = 1e-3, iters: int = 80, lr: float = 0.5, max_rows: int = 8000) -> None:
        self.l2, self.iters, self.lr, self.max_rows = l2, iters, lr, max_rows
        self.mu: list[float] = []
        self.sd: list[float] = []
        self.W: list[list[float]] = []

    def _x(self, f: dict[str, Any]) -> list[float]:
        return [((f[k] if f[k] is not None else self.mu[i]) - self.mu[i]) / self.sd[i] for i, k in enumerate(FEATURES)] + [1.0]

    def fit(self, X: list[dict[str, Any]], y: list[str]) -> "Logit":
        if len(X) > self.max_rows:                         # even stride keeps the time spread
            step = len(X) / self.max_rows
            idx = [int(i * step) for i in range(self.max_rows)]
            X, y = [X[i] for i in idx], [y[i] for i in idx]
        nf = len(FEATURES)
        self.mu, self.sd = [], []
        for k in FEATURES:                                  # standardisation from training rows only
            vs = [f[k] for f in X if f[k] is not None]
            m = sum(vs) / len(vs) if vs else 0.0
            s = math.sqrt(sum((v - m) ** 2 for v in vs) / len(vs)) if vs else 1.0
            self.mu.append(m)
            self.sd.append(s if s > 1e-9 else 1.0)
        xs = [self._x(f) for f in X]
        ys = [CLASSES.index(c) for c in y]
        n = len(xs)
        W = [[0.0] * (nf + 1) for _ in CLASSES]
        for _ in range(self.iters):
            G = [[0.0] * (nf + 1) for _ in CLASSES]
            for x, t in zip(xs, ys):
                z = [sum(w * v for w, v in zip(Wc, x)) for Wc in W]
                mx = max(z)
                e = [math.exp(v - mx) for v in z]
                s = sum(e)
                for c in range(3):
                    g = e[c] / s - (1.0 if c == t else 0.0)
                    Gc = G[c]
                    for j, v in enumerate(x):
                        Gc[j] += g * v
            for c in range(3):
                for j in range(nf + 1):
                    W[c][j] -= self.lr * (G[c][j] / n + (self.l2 * W[c][j] if j < nf else 0.0))
        self.W = W
        return self

    def proba(self, f: dict[str, Any]) -> dict[str, float]:
        x = self._x(f)
        z = [sum(w * v for w, v in zip(Wc, x)) for Wc in self.W]
        mx = max(z)
        e = [math.exp(v - mx) for v in z]
        s = sum(e)
        return {c: e[i] / s for i, c in enumerate(CLASSES)}


def _tree_x(r: dict[str, Any]) -> list[float]:
    h = r.get("hmm") or {}
    return [r["f"][k] if r["f"][k] is not None else float("nan") for k in FEATURES] + [h.get(k, float("nan")) for k in HMM_FEATURES]


class Head:
    """One horizon: threshold, base rate, models and standardised move quantiles, all from training rows."""

    def __init__(self, H: int) -> None:
        self.H = H
        self.k: float | None = None
        self.base: dict[str, float] = {}
        self.models: dict[str, Any] = {}
        self.zq: dict[str, float] = {}
        self.n = 0
        self.status: dict[str, str] = {}

    def fit(self, rows: list[dict[str, Any]], use_lgbm: bool = True) -> "Head":
        rs = [r for r in rows if r["sigma_h"] and not r["missing"]]
        self.n = len(rs)
        if self.n < MIN_TRAIN_ROWS:
            self.status = {"CLIM": "INSUFFICIENT EVIDENCE", "LOGIT": "INSUFFICIENT EVIDENCE"}
            return self
        z = [r["r"] / r["sigma_h"] for r in rs]
        self.k = _q([abs(v) for v in z], RANGE_SHARE)
        self.zq = {"p10": _q(z, 0.10), "p25": _q(z, 0.25), "p50": _q(z, 0.50), "p75": _q(z, 0.75), "p90": _q(z, 0.90),
                   "mean": sum(z) / len(z)}
        y = [label(r["r"], r["sigma_h"], self.k) for r in rs]
        self.base = {c: (y.count(c) + 1) / (len(y) + 3) for c in CLASSES}
        self.models["LOGIT"] = Logit().fit([r["f"] for r in rs], y)
        self.status = {"CLIM": "OK", "LOGIT": "OK"}
        yi = [CLASSES.index(c) for c in y]
        X = [_tree_x(r) for r in rs]
        lgb = _lgbm() if use_lgbm else None
        if not use_lgbm:
            self.status["LGBM"] = "NOT RUN (tree models switched off for this run)"
        elif lgb is None:
            self.status["LGBM"] = "NOT IMPLEMENTED (LightGBM not installed)"
        elif len(set(yi)) < 3:
            self.status["LGBM"] = "INSUFFICIENT EVIDENCE (a class is missing in training)"
        else:
            m = lgb.LGBMClassifier(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=50,
                                   subsample=0.8, subsample_freq=1, colsample_bytree=0.8, reg_lambda=1.0,
                                   random_state=7, n_jobs=1, verbose=-1)
            m.fit(X, yi)
            self.models["LGBM"] = m
            self.status["LGBM"] = "OK"
        xgb = _xgb() if use_lgbm else None
        if not use_lgbm:
            self.status["XGB"] = "NOT RUN (tree models switched off for this run)"
        elif xgb is None:
            self.status["XGB"] = "NOT IMPLEMENTED (XGBoost not installed)"
        elif len(set(yi)) < 3:
            self.status["XGB"] = "INSUFFICIENT EVIDENCE (a class is missing in training)"
        else:
            m = xgb.XGBClassifier(n_estimators=200, learning_rate=0.03, max_depth=4, min_child_weight=20,
                                  subsample=0.8, colsample_bytree=0.8, reg_lambda=1.0, objective="multi:softprob",
                                  eval_metric="mlogloss", random_state=7, n_jobs=1, tree_method="hist")
            m.fit(X, yi)
            self.models["XGB"] = m
            self.status["XGB"] = "OK"
        return self

    def predict(self, r: dict[str, Any]) -> dict[str, dict[str, float]] | None:
        if self.k is None or not r["sigma_h"] or r["missing"]:
            return None
        out = {"CLIM": dict(self.base), "LOGIT": self.models["LOGIT"].proba(r["f"])}
        for name in ("LGBM", "XGB"):
            if name in self.models:
                p = self.models[name].predict_proba([_tree_x(r)])[0]
                out[name] = {c: float(p[i]) for i, c in enumerate(CLASSES)}
        for k, p in out.items():
            zs = sum(max(v, 1e-4) for v in p.values())
            out[k] = {c: max(p[c], 1e-4) / zs for c in CLASSES}
        return out

    def predict_many(self, rows: list[dict[str, Any]]) -> list[dict[str, dict[str, float]] | None]:
        """Same as predict for many rows; tree models are scored in one batch."""
        ok = [r for r in rows if self.k is not None and r["sigma_h"] and not r["missing"]]
        tree: dict[str, list] = {}
        for name in ("LGBM", "XGB"):
            if name in self.models and ok:
                tree[name] = list(self.models[name].predict_proba([_tree_x(r) for r in ok]))
        res, j = [], 0
        for r in rows:
            if not (self.k is not None and r["sigma_h"] and not r["missing"]):
                res.append(None)
                continue
            out = {"CLIM": dict(self.base), "LOGIT": self.models["LOGIT"].proba(r["f"])}
            for name, ps in tree.items():
                out[name] = {c: float(ps[j][i]) for i, c in enumerate(CLASSES)}
            j += 1
            for k, p in out.items():
                zs = sum(max(v, 1e-4) for v in p.values())
                out[k] = {c: max(p[c], 1e-4) / zs for c in CLASSES}
            res.append(out)
        return res

    def forecast(self, r: dict[str, Any], model: str = "LOGIT", grade: str = "INSUFFICIENT EVIDENCE") -> dict[str, Any]:
        """The full forecast record (section 6). Immutable once issued."""
        base = {"horizon": f"{self.H}M", "issued_minute": r["m"], "spot": r["spot"], "model": model,
                "model_version": VERSION, "data_coverage": round(r["coverage"], 3), "quality_grade": grade,
                "decision_use": False, "inputs": "index 1-minute bars only"}
        ps = self.predict(r)
        if ps is None or model not in ps:
            why = r["missing"] or ([f"head has {self.n} training rows (needs {MIN_TRAIN_ROWS})"] if self.k is None else
                                   [f"{model}: {self.status.get(model, 'not available')}"])
            return {**base, "state": "INSUFFICIENT EVIDENCE", "why": why, "p_up": None, "p_down": None, "p_range": None}
        p = ps[model]
        s = r["sigma_h"]
        exp_r = (p["UP"] - p["DOWN"]) * self.k * s           # probability-weighted, shrunk toward zero
        hi = r["spot"] * math.exp(self.zq["p90"] * s)
        lo = r["spot"] * math.exp(self.zq["p10"] * s)
        lean = max(p, key=p.get)
        if lean == "UP":
            inv = {"kind": "BELOW", "level": round(r["swing_lo"], 2), "rule": f"bullish view invalid below the {max(self.H, 5)}-minute swing low"}
        elif lean == "DOWN":
            inv = {"kind": "ABOVE", "level": round(r["swing_hi"], 2), "rule": f"bearish view invalid above the {max(self.H, 5)}-minute swing high"}
        else:
            inv = {"kind": "OUTSIDE", "level": [round(lo, 2), round(hi, 2)], "rule": "range view invalid on a close outside P10-P90"}
        ent = -sum(v * math.log(v) for v in p.values()) / math.log(3)
        return {**base, "state": "ISSUED", "lean": lean, "p_up": round(p["UP"], 4), "p_down": round(p["DOWN"], 4),
                "p_range": round(p["RANGE"], 4), "threshold_pts": round(self.k * s * r["spot"], 2),
                "expected_return_pct": round(exp_r * 100, 4), "expected_points": round(exp_r * r["spot"], 2),
                "expected_high": round(hi, 2), "expected_low": round(lo, 2),
                "expected_vol_pts": round(s * r["spot"], 2),
                "confidence": round(100 * (1 - ent) * self.n / (self.n + 1000)),
                "confidence_note": "0-100 sharpness x evidence; NOT a probability",
                "regime_probability": ({HMM_STATES[i]: round(r["hmm"][k], 3) for i, k in enumerate(HMM_FEATURES)} if r.get("hmm")
                                       else "UNAVAILABLE (HMM not fitted or before the first 5-minute block)"),
                "invalidation": inv}


# ---------------------------------------------------------------- scoring
def _phase(m: int) -> str:
    return "OPEN (first 60 min)" if m < 60 else "CLOSE (last 75 min)" if m >= 300 else "MIDDAY"


def _trend_state(f: dict[str, Any]) -> str:
    z = f.get("ropen")
    if z is None:
        return "UNKNOWN"
    return "STRONG UP" if z > 1.5 else "WEAK UP" if z > 0.5 else "STRONG DOWN" if z < -1.5 else "WEAK DOWN" if z < -0.5 else "SIDEWAYS"


def scorecard(items: list[tuple[dict[str, Any], dict[str, float], str]]) -> dict[str, Any]:
    """items: (row, probabilities, actual class)."""
    n = len(items)
    if not n:
        return {"n": 0}
    ll = sum(-math.log(max(p[c], 1e-9)) for _, p, c in items) / n
    br = sum(sum((p[k] - (k == c)) ** 2 for k in CLASSES) for _, p, c in items) / n
    pred = [max(p, key=p.get) for _, p, _ in items]
    act = [c for _, _, c in items]
    per = {}
    for c in CLASSES:
        tp = sum(1 for a, b in zip(pred, act) if a == c and b == c)
        pp = sum(1 for a in pred if a == c)
        ap = sum(1 for b in act if b == c)
        prec = tp / pp if pp else None
        rec = tp / ap if ap else None
        f1 = (2 * prec * rec / (prec + rec)) if prec and rec else None
        per[c] = {"precision": prec, "recall": rec, "f1": f1, "support": ap}
    recs = [v["recall"] for v in per.values() if v["recall"] is not None]
    bins: dict[int, list[tuple[float, bool]]] = {}
    for (_, p, c), pr in zip(items, pred):
        mp = p[pr]
        bins.setdefault(min(9, int(mp * 10)), []).append((mp, pr == c))
    ece = sum(len(b) / n * abs(sum(x for x, _ in b) / len(b) - sum(h for _, h in b) / len(b)) for b in bins.values())
    dir_items = [(p, c) for (_, p, c), pr in zip(items, pred) if c != "RANGE"]
    dir_acc = (sum(1 for p, c in dir_items if (p["UP"] > p["DOWN"]) == (c == "UP")) / len(dir_items)) if dir_items else None
    return {"n": n, "accuracy": sum(a == b for a, b in zip(pred, act)) / n, "balanced_accuracy": sum(recs) / len(recs) if recs else None,
            "directional_accuracy": dir_acc, "log_loss": ll, "brier": br, "calibration_error": ece, "per_class": per}


def _moves(items: list[tuple[dict[str, Any], dict[str, float], str]], head: "Head") -> dict[str, float]:
    errs = [((p["UP"] - p["DOWN"]) * head.k * r["sigma_h"] - r["r"]) * r["spot"] for r, p, _ in items]
    return {"mae_pts": sum(abs(e) for e in errs) / len(errs), "rmse_pts": math.sqrt(sum(e * e for e in errs) / len(errs))} if errs else {}


# ---------------------------------------------------------------- walk-forward with embargo and untouched holdout
def walk_forward(days: list[Day], horizons: tuple[int, ...] = BUILD_ORDER[:2], train_days: int = 120, test_days: int = 20,
                 embargo: int = 1, holdout_frac: float = 0.15, use_lgbm: bool = True,
                 progress: Callable[[str, int, int], None] | None = None) -> dict[str, Any]:
    days = sorted(days, key=lambda d: d.day)
    t0 = time.time()
    n_hold = int(len(days) * holdout_frac)
    work = days[:len(days) - n_hold] if n_hold else days
    folds = []
    s = train_days + embargo
    while s + test_days <= len(work):
        folds.append((s, s + test_days))
        s += test_days
    prev = {i: days[i - 1].c[-1] for i in range(1, len(days))}
    out: dict[str, Any] = {"version": VERSION, "config": {"train_days": train_days, "test_days": test_days, "embargo": embargo,
                                                          "holdout_days": n_hold, "range_share": RANGE_SHARE,
                                                          "horizons": [f"{h}M" for h in horizons]},
                           "days": len(days), "first_day": str(days[0].day) if days else None,
                           "last_day": str(days[-1].day) if days else None, "folds": len(folds), "by_horizon": {},
                           "holdout": {"days": n_hold, "status": "NOT RUN (only on request, once, at the end)"},
                           "decision_use": False}
    total, done = len(horizons) * max(len(folds), 1), 0
    for H in horizons:
        rows_by_day: dict[int, list[dict[str, Any]]] = {}
        refs: dict[int, dict[int, float]] = {}

        def ref(i: int) -> dict[int, float]:
            if i not in refs:
                refs[i] = sigma_reference(days[max(0, i - 20):i])
            return refs[i]

        def rows(i: int) -> list[dict[str, Any]]:
            if i not in rows_by_day:
                rows_by_day[i] = session_rows(days[i], H, prev.get(i), ref(i))
            return rows_by_day[i]

        agg: dict[str, list] = {}
        daily: dict[str, dict[Any, list[float]]] = {}
        heads: list[Head] = []
        hmm_status = "NOT RUN"
        for a, b in folds:
            tr_idx = range(a - embargo - train_days, a - embargo)
            hmm = RegimeHMM().fit([RegimeHMM.obs(days[i], ref(i)) for i in tr_idx]) if use_lgbm else RegimeHMM()
            hmm_status = hmm.status
            for i in list(tr_idx) + list(range(a, b)):
                add_hmm(rows(i), hmm.filtered(RegimeHMM.obs(days[i], ref(i))) if hmm.model is not None else [])
            train = [r for i in tr_idx for r in rows(i)]
            head = Head(H).fit(train, use_lgbm)
            heads.append(head)
            test = [r for i in range(a, b) for r in rows(i)]
            for r, ps in zip(test, head.predict_many(test)):
                if ps is None:
                    agg.setdefault("_unavailable", []).append(r)
                    continue
                c = label(r["r"], r["sigma_h"], head.k)
                for name, p in ps.items():
                    agg.setdefault(name, []).append((r, p, c))
                    daily.setdefault(name, {}).setdefault(r["day"], []).append(-math.log(max(p[c], 1e-9)))
            done += 1
            if progress:
                progress(f"{H}M fold {len(heads)} of {len(folds)}", done, total)
        res: dict[str, Any] = {"research_range_pct": dict(zip(("low", "target", "stretch"), RESEARCH_RANGE[H]))}
        issued = sum(len(v) for k, v in agg.items() if k == "CLIM")
        unavailable = len(agg.get("_unavailable", []))
        res["availability"] = issued / (issued + unavailable) if (issued + unavailable) else None
        for name, items in agg.items():
            if name == "_unavailable":
                continue
            sc = scorecard(items)
            sc.update(_moves(items, heads[-1]) if heads and heads[-1].k else {})
            if name != "CLIM" and "CLIM" in daily:
                from .replay import _block_bootstrap
                dd = [sum(v) / len(v) - sum(daily["CLIM"][k]) / len(daily["CLIM"][k]) for k, v in daily[name].items()]
                ci = _block_bootstrap(dd)
                sc["ll_minus_clim_ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
                sc["beats_baseline"] = bool(ci and ci[1] < 0)
            by_phase: dict[str, list] = {}
            by_trend: dict[str, list] = {}
            for it in items:
                by_phase.setdefault(_phase(it[0]["m"]), []).append(it)
                by_trend.setdefault(_trend_state(it[0]["f"]), []).append(it)
            sc["by_session_phase"] = {k: _brief(scorecard(v)) for k, v in sorted(by_phase.items())}
            sc["by_trend_state"] = {k: _brief(scorecard(v)) for k, v in sorted(by_trend.items())}
            res[name] = sc
        res["model_status"] = {**(heads[-1].status if heads else {"CLIM": "INSUFFICIENT EVIDENCE"}), "HMM": hmm_status}
        res["k_threshold"] = heads[-1].k if heads else None
        res["grade"] = _grade(len(folds), res)
        out["by_horizon"][f"{H}M"] = res
    out["seconds"] = round(time.time() - t0, 1)
    out["limitations"] = [
        "Index 1-minute bars only: no option flow, breadth, futures depth or volume features yet.",
        "HMM regime probabilities come from index 5-minute returns only; they are not the 20-regime engine.",
        "Trend state is an index-only proxy (distance from the open in volatility units), not the 20-regime engine.",
        "Expiry-day and IV-state rows need recorded chains; not in this replay.",
        "Accuracy targets are research ranges from the architecture, not acceptance criteria.",
    ]
    return out


def _brief(s: dict[str, Any]) -> dict[str, Any]:
    return {k: s.get(k) for k in ("n", "accuracy", "balanced_accuracy", "directional_accuracy", "log_loss", "brier")}


def _grade(n_folds: int, res: dict[str, Any]) -> str:
    if n_folds < 12:
        return "INSUFFICIENT EVIDENCE"
    best = [k for k in ("LOGIT", "LGBM", "XGB") if isinstance(res.get(k), dict) and res[k].get("beats_baseline")]
    return f"RESEARCH CANDIDATE ({', '.join(best)} beats base rate out of sample)" if best else "BASELINE NOT BEATEN"


def run_from_csv(und: str, csv_path: str, out_dir: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Entry point for a separate process: writes progress.json, then results.json (or a FAILED manifest)."""
    import json
    from pathlib import Path

    from . import validation as V
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def progress(note: str, done: int, total: int) -> None:
        try:
            (out / "progress.json").write_text(json.dumps({"note": note, "done": done, "total": total}), encoding="utf-8")
        except OSError:
            pass

    try:
        days = V.history_from_csv(Path(csv_path))
        hs = tuple(h for h in cfg.get("horizons", BUILD_ORDER[:2]) if h in HORIZONS) or BUILD_ORDER[:2]
        res = walk_forward(days, horizons=hs, train_days=cfg.get("train_days", 120), test_days=cfg.get("test_days", 20),
                           embargo=cfg.get("embargo", 1), holdout_frac=cfg.get("holdout_frac", 0.15), progress=progress)
        res["underlying"] = und
        res["status"] = "COMPLETE"
        (out / "results.json").write_text(json.dumps(res, default=str), encoding="utf-8")
        progress("finished", 1, 1)
        return res
    except Exception as e:  # noqa: BLE001
        err = {"status": "FAILED", "error": f"{type(e).__name__}: {e}"}
        (out / "results.json").write_text(json.dumps(err), encoding="utf-8")
        return err


# ---------------------------------------------------------------- live: one forecast per interval window
def features_at(d: Day, m: int, H: int, prev_close: float | None, sigma_ref: dict[int, float] | None) -> dict[str, Any] | None:
    """The same row session_rows builds at boundary m, from bars closed by m only (later bars may be None).
    Used live, where the target is not known yet ('r' is None)."""
    p0 = d.o[0] if d.o else None
    p = d.price(m) if m else p0
    if not p0 or not p:
        return None
    rets = [0.0] + [math.log(d.c[i] / (d.c[i - 1] if i else d.o[0])) for i in range(m)]
    past = rets[max(1, m - 29):m + 1] if m else []
    rv = math.sqrt(sum(x * x for x in past) / len(past)) if len(past) >= MIN_BARS_SIGMA else None
    ref = (sigma_ref or {}).get(m // 15)
    sig1 = rv if rv else ref
    missing = []
    if sig1 is None:
        missing.append("volatility (fewer than 5 bars and no history reference)")
    if prev_close is None:
        missing.append("previous close")
    tps = [(d.h[k] + d.lo[k] + d.c[k]) / 3 for k in range(m)]
    mean = sum(tps) / len(tps) if tps else p
    hi = max(d.h[:m]) if m else -math.inf
    lo = min(d.lo[:m]) if m else math.inf

    def back(n: int) -> float | None:
        pb = d.price(m - n) if m - n >= 0 else None
        return math.log(p / pb) / (sig1 * math.sqrt(n)) if (pb and sig1) else None

    f = {"r1": back(1), "r3": back(3), "r5": back(5), "r15": back(15), "r30": back(30),
         "ropen": (math.log(p / p0) / (sig1 * math.sqrt(max(m, 1)))) if sig1 else None,
         "dev_mean": (math.log(p / mean) / (sig1 * math.sqrt(max(m, 1)))) if sig1 else None,
         "range_pos": ((p - lo) / (hi - lo)) if m and hi > lo else 0.5,
         "rv_ratio": (rv / ref) if (rv and ref) else None,
         "tod": m / SESSION_MIN, "tod2": (m / SESSION_MIN) ** 2,
         "gap": (math.log(p0 / prev_close) / (sig1 * math.sqrt(15))) if (prev_close and sig1) else None}
    swing = max(H, 5)
    return {"day": d.day, "H": H, "m": m, "spot": p, "target_px": None, "r": None,
            "sigma_h": (sig1 * math.sqrt(H)) if sig1 else None, "f": f, "missing": missing,
            "swing_lo": min(d.lo[max(0, m - swing):m] or [p]), "swing_hi": max(d.h[max(0, m - swing):m] or [p]),
            "coverage": sum(v is not None for v in f.values()) / len(f)}


_TRAINED: dict[tuple, dict[str, Any]] = {}           # (underlying, session date, history key) -> trained heads
_TRAIN_LOCK = __import__("threading").Lock()
LIVE_TRAIN_DAYS = 120


class LiveHeads:
    """Runs the seven heads during a session. Models are trained once per day on history days BEFORE the session
    (in a background thread); then every interval boundary gets one forecast covering exactly [T, T+H]:
    15M at 09:15, 09:30, 09:45 ..., 1M every minute. Each window is scored against the actual close at T+H and
    whether the actual path stayed inside its P10-P90 band. Display only (decision_use False)."""

    def __init__(self, session_date, history: Callable[[str], list[Day]] | None = None) -> None:
        self.session_date = session_date
        self.history = history
        self.u: dict[str, dict[str, Any]] = {}
        self.lock = __import__("threading").RLock()

    # ---- state ----
    def _st(self, und: str) -> dict[str, Any]:
        if und not in self.u:
            self.u[und] = {"o": [None] * SESSION_MIN, "h": [None] * SESSION_MIN, "lo": [None] * SESSION_MIN,
                           "c": [None] * SESSION_MIN, "open": None, "last_m": 0, "fc": {h: {} for h in HORIZONS},
                           "status": "WAITING FOR BARS", "heads": None, "hmm": None, "ref": None, "prev_close": None,
                           "model": None, "note": None}
        return self.u[und]

    def _train(self, und: str) -> None:
        st = self._st(und)
        try:
            days = [d for d in (self.history(und) if self.history else []) if d.day < self.session_date]
        except Exception as e:  # noqa: BLE001 - history problems never stop the feed
            days, st["note"] = [], f"history unreadable: {type(e).__name__}"
        days = days[-(LIVE_TRAIN_DAYS + 21):]
        if len(days) < 30:
            with self.lock:
                st["status"] = "INSUFFICIENT EVIDENCE"
                st["note"] = f"{len(days)} history days before {self.session_date} (needs 30)"
            return
        key = (und, str(self.session_date), str(days[0].day), str(days[-1].day), len(days))
        with _TRAIN_LOCK:
            pack = _TRAINED.get(key)
            if pack is None:
                train = days[-LIVE_TRAIN_DAYS:]
                base_i = len(days) - len(train)
                hmm = RegimeHMM().fit([RegimeHMM.obs(d, sigma_reference(days[max(0, base_i + i - 20):base_i + i]))
                                       for i, d in enumerate(train)])
                heads = {}
                for H in HORIZONS:
                    rows = []
                    for i, d in enumerate(train):
                        j = base_i + i
                        ref = sigma_reference(days[max(0, j - 20):j])
                        rs = session_rows(d, H, days[j - 1].c[-1] if j else None, ref)
                        if hmm.model is not None:
                            add_hmm(rs, hmm.filtered(RegimeHMM.obs(d, ref)))
                        rows += rs
                    heads[H] = Head(H).fit(rows)
                pack = {"heads": heads, "hmm": hmm, "days": len(train), "first": str(train[0].day), "last": str(train[-1].day)}
                _TRAINED.clear()                      # one session's models at a time
                _TRAINED[key] = pack
        with self.lock:
            st["heads"], st["hmm"] = pack["heads"], pack["hmm"]
            st["ref"] = sigma_reference(days[-20:])
            st["prev_close"] = days[-1].c[-1] if days[-1].day < self.session_date else None
            st["note"] = f"trained on {pack['days']} days ({pack['first']} to {pack['last']})"
            st["status"] = "READY"
            self._catch_up(und)

    # ---- feed ----
    def on_bar(self, und: str, end_ms: int, o: float, h: float, lo: float, c: float, open_ms: int) -> None:
        m = int((end_ms - open_ms) // 60_000)                 # bars closed: 1 after 09:16
        if not 1 <= m <= SESSION_MIN:
            return
        with self.lock:
            st = self._st(und)
            k = m - 1
            st["o"][k], st["h"][k], st["lo"][k], st["c"][k] = o, h, lo, c
            if k == 0 or st["o"][0] is None:
                st["o"][0] = st["o"][0] or o
            st["last_m"] = max(st["last_m"], m)
            st["open_ms"] = open_ms
            if st["status"] == "WAITING FOR BARS":
                st["status"] = "TRAINING"
                __import__("threading").Thread(target=self._train, args=(und,), name=f"oracle-heads-{und}", daemon=True).start()
            elif st["status"] == "READY":
                self._catch_up(und)

    def _day(self, st: dict[str, Any]) -> Day:
        c = list(st["c"])
        for i in range(1, SESSION_MIN):                       # carry a missing minute, as the history loader does
            if c[i] is None and c[i - 1] is not None and i < st["last_m"]:
                c[i] = c[i - 1]
        return Day(self.session_date, st["o"], [x if x is not None else c[i] for i, x in enumerate(st["h"])],
                   [x if x is not None else c[i] for i, x in enumerate(st["lo"])], c)

    def _catch_up(self, und: str) -> None:
        st = self._st(und)
        if st["status"] != "READY" or st["o"][0] is None:
            return
        d = self._day(st)
        M = st["last_m"]
        probs = st["hmm"].filtered(RegimeHMM.obs_partial(d, st["ref"], M)) if st["hmm"] and st["hmm"].model is not None else []
        for H in HORIZONS:
            head: Head = st["heads"][H]
            model = "LGBM" if head.status.get("LGBM") == "OK" else "LOGIT" if head.status.get("LOGIT") == "OK" else "CLIM"
            book = st["fc"][H]
            for m in range(0, min(M, SESSION_MIN - H) + 1, H):
                if m not in book:
                    r = features_at(d, m, H, st["prev_close"], st["ref"])
                    if r is None:
                        continue
                    kb = m // 5 - 1
                    r["hmm"] = probs[kb] if 0 <= kb < len(probs) else None
                    fc = head.forecast(r, model=model)
                    s = r["sigma_h"]
                    if fc["state"] == "ISSUED" and s:
                        drift = fc["expected_points"] / r["spot"]
                        for q in ("p10", "p25", "p50", "p75", "p90"):
                            fc[q] = round(r["spot"] * math.exp(drift + (head.zq[q] - head.zq["p50"]) * s), 2)
                    fc.update(issued_ms=st["open_ms"] + m * 60_000, until_ms=st["open_ms"] + (m + H) * 60_000,
                              origin="LIVE" if m >= M - 1 else "LATE (made from bars up to its time)",
                              outcome="PENDING")
                    book[m] = fc
                fc = book[m]
                if fc.get("outcome") == "PENDING" and m + H <= M:
                    act = d.c[m + H - 1]
                    path = [x for x in d.c[m:m + H] if x is not None]
                    if fc["state"] != "ISSUED":
                        fc.update(outcome="NO FORECAST", actual_close=act)
                    else:
                        cls = label(math.log(act / fc["spot"]), fc["expected_vol_pts"] / fc["spot"], head.k)
                        fc.update(actual_close=act, actual_class=cls, hit=cls == fc["lean"],
                                  inside_band=fc["p10"] <= act <= fc["p90"],
                                  path_inside=all(fc["p10"] <= x <= fc["p90"] for x in path) if path else None,
                                  outcome="CHECKED")

    # ---- view ----
    def view(self, und: str) -> dict[str, Any]:
        with self.lock:
            st = self.u.get(und)
            if not st:
                return {"underlying": und, "status": "WAITING FOR BARS", "horizons": {}, "decision_use": False}
            out = {}
            for H in HORIZONS:
                fcs = [dict(v, m=m) for m, v in sorted(st["fc"][H].items())]
                chk = [f for f in fcs if f.get("outcome") == "CHECKED"]
                head = (st["heads"] or {}).get(H)
                out[f"{H}M"] = {"forecasts": fcs, "model": next((f["model"] for f in fcs if f.get("model")), None),
                                "checked": len(chk), "hits": sum(1 for f in chk if f["hit"]),
                                "inside_band": sum(1 for f in chk if f["inside_band"]),
                                "status": head.status if head else None}
            return {"underlying": und, "status": st["status"], "note": st["note"], "horizons": out,
                    "open_ms": st.get("open_ms"), "decision_use": False, "version": VERSION,
                    "rule": "One forecast per interval window, aligned to 09:15. Models trained on history days before today only."}
