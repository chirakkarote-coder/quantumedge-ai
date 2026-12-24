"""ORACLE Forecast Validation & Calibration Engine (OFVCE), stage 1 (Manoj's ORACLE spec, 4 Dec 2026).

Four separate forecast views, never mixed:
  OPEN  the Market-Open ORACLE, created once from the first index print at or after 09:15 and frozen, with
        1-, 5- and 15-minute forecast paths to 15:30 and Bull / Range / Bear scenario paths;
  1M, 3M, 5M, 15M  rolling engines. At each completed 1/5/15-minute boundary T (exchange time, 09:15 = boundary 0)
        each engine forecasts the index close at T+H, stores the record, and attaches the actual only when the
        1-minute bar ending at T+H has closed. No target is set after 15:30.

Model: EMPIRICAL CONDITIONAL baseline ("emp-cond-1.0"), not machine learning. It is built only from index
1-minute history of days BEFORE the session date (the rolling 1-minute file), so nothing comes from the future:
  - class thresholds (fixed before testing): a move is SIDEWAYS when |log return| < 0.5 x the median |return|
    at that horizon in the history; otherwise UP or DOWN;
  - rolling engines condition on two features at T: the sign of the last-H return (UP/FLAT/DOWN by the same
    threshold) and whether price is above or below the day's open (6 buckets);
  - the opening forecast conditions on the opening gap (open vs previous close: UP/FLAT/DOWN);
  - probabilities are bucket frequencies smoothed toward all-history frequencies (alpha 20 rolling, 5 opening);
    the expected move is the bucket mean shrunk toward zero (n / (n + 50) rolling, n / (n + 10) opening);
    expected high / low are the 90th / 10th percentile excursions in the bucket;
  - confidence (0-100) = (1 - normalised entropy of the probabilities) x n / (n + 30). It is NOT a probability.
Scenario survival: posterior over Bull / Range / Bear given the latest observed open-to-now return, with each
scenario's mean and spread at that time from the history; the original opening probabilities are never changed.

Every record is append-only. Actuals are separate validation events. Forecasts made while the app was replaying
the morning after a late start are labelled origin REBUILT (made from data available at their time, but not
issued live). Status vocabulary follows the spec: PENDING, VALIDATED, ACTUAL_UNAVAILABLE, SESSION_ENDED.
Display and research only (decision_use False); nothing here feeds strategies, risk or execution.
"""
from __future__ import annotations

import bisect
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from ..common.clock import IST

MODEL_VERSION = "emp-cond-1.0"
ENGINES = (1, 5, 15)                     # opening-forecast paths
ROLLING = (1, 3, 5, 15)                  # rolling engines (3M added 11 Dec 2026, same empirical model)
ROLL_NAMES = tuple(f"{H}M" for H in ROLLING)
SESSION_MIN = 375                        # 09:15-15:30
MIN_HISTORY_DAYS = 5
ALPHA_ROLL, ALPHA_OPEN = 20.0, 5.0
SHRINK_ROLL, SHRINK_OPEN = 50.0, 10.0
CLASSES = ("UP", "SIDEWAYS", "DOWN")
DECAY_ENDS = ("10:00", "11:00", "12:00", "13:00", "14:00", "15:30")


# ---------------------------------------------------------------- helpers
def _open_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST).timestamp() * 1000)


def _hhmm(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%H:%M")


def _q(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    i = (len(xs) - 1) * q
    lo = int(i)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (i - lo)


def _median(xs: list[float]) -> float:
    return _q(xs, 0.5) or 0.0


def _cls(r: float, th: float) -> str:
    return "UP" if r > th else "DOWN" if r < -th else "SIDEWAYS"


def _entropy(p: dict[str, float]) -> float:
    return -sum(v * math.log(v) for v in p.values() if v > 0)


def _smooth(counts: dict[str, int], base: dict[str, float], alpha: float) -> dict[str, float]:
    n = sum(counts.values())
    return {c: (counts.get(c, 0) + alpha * base[c]) / (n + alpha) for c in CLASSES}


def _confidence(p: dict[str, float], n: int) -> int:
    return int(round(100 * (1 - _entropy(p) / math.log(3)) * n / (n + 30)))


def _norm_pdf(x: float, mu: float, sd: float) -> float:
    sd = max(sd, 1e-6)
    return math.exp(-0.5 * ((x - mu) / sd) ** 2) / sd


def _kl(p: dict[str, float], q: dict[str, float]) -> float:
    return sum(p[k] * math.log(p[k] / max(q[k], 1e-9)) for k in p if p[k] > 0)


# ---------------------------------------------------------------- history
@dataclass
class Day:
    day: date
    o: list[float | None]
    h: list[float | None]
    lo: list[float | None]
    c: list[float | None]

    def price(self, m: int) -> float | None:
        """Price at boundary m (minutes after 09:15): the close of the bar ending then; boundary 0 = the open."""
        return self.o[0] if m == 0 else self.c[m - 1]


def days_from_rows(rows: Iterable[Iterable[Any]]) -> list[Day]:
    """rows: (epoch_s, open, high, low, close) 1-minute index bars. Days missing the open or >10% of bars are skipped."""
    by: dict[date, list[list[float | None]]] = {}
    for r in rows:
        try:
            t, o, h, lo, c = int(float(r[0])), float(r[1]), float(r[2]), float(r[3]), float(r[4])
        except (TypeError, ValueError, IndexError):
            continue
        dt = datetime.fromtimestamp(t, IST)
        m = (dt.hour * 60 + dt.minute) - (9 * 60 + 15)
        if not 0 <= m < SESSION_MIN:
            continue
        d = by.setdefault(dt.date(), [[None] * SESSION_MIN for _ in range(4)])
        d[0][m], d[1][m], d[2][m], d[3][m] = o, h, lo, c
    out = []
    for d in sorted(by):
        o, h, lo, c = by[d]
        if o[0] is None or sum(x is not None for x in c) < 0.9 * SESSION_MIN:
            continue
        for i in range(1, SESSION_MIN):            # carry the last close over the odd missing minute
            if c[i] is None:
                c[i] = c[i - 1]
                o[i] = h[i] = lo[i] = c[i]
        out.append(Day(d, o, h, lo, c))
    return out


# ---------------------------------------------------------------- model
class EmpiricalModel:
    """Empirical conditional baseline built from history days strictly before the session date."""

    def __init__(self, days: list[Day], session_date: date, max_days: int = 60) -> None:
        self.days = [d for d in days if d.day < session_date][-max_days:]
        self.session_date = session_date
        self.ok = len(self.days) >= MIN_HISTORY_DAYS
        self.note = (f"{len(self.days)} history days ({self.days[0].day} to {self.days[-1].day})" if self.days
                     else "no history days")
        if not self.ok:
            self.note += f"; needs at least {MIN_HISTORY_DAYS}"
            return
        self.roll = {H: self._build_roll(H) for H in ROLLING}
        self._build_open()

    # rolling --------------------------------------------------------
    def _build_roll(self, H: int) -> dict[str, Any]:
        samples = []
        for d in self.days:
            p0 = d.price(0)
            for m in range(0, SESSION_MIN - H + 1):
                p, pt, pp = d.price(m), d.price(m + H), d.price(max(0, m - H))
                if not (p and pt and pp):
                    continue
                hi = max(d.h[m:m + H]); lo = min(d.lo[m:m + H])
                samples.append((math.log(p / pp), p >= p0, math.log(pt / p), math.log(hi / p), math.log(lo / p)))
        th = 0.5 * _median([abs(s[2]) for s in samples])
        allc = {c: 0 for c in CLASSES}
        buckets: dict[tuple[str, bool], dict[str, Any]] = {}
        for prev, above, r, hx, lx in samples:
            k = (_cls(prev, th) if prev else "SIDEWAYS", above)
            b = buckets.setdefault(k, {"n": 0, "counts": {c: 0 for c in CLASSES}, "r": [], "hi": [], "lo": []})
            c = _cls(r, th)
            b["n"] += 1
            b["counts"][c] += 1
            allc[c] += 1
            b["r"].append(r); b["hi"].append(hx); b["lo"].append(lx)
        n = sum(allc.values()) or 1
        base = {c: allc[c] / n for c in CLASSES}
        for b in buckets.values():
            b["mean"] = sum(b["r"]) / b["n"]
            b["hi90"], b["lo10"] = _q(b["hi"], 0.9), _q(b["lo"], 0.1)
            b["r10"], b["r90"] = _q(b["r"], 0.1), _q(b["r"], 0.9)
            del b["hi"], b["lo"]
        return {"th": th, "base": base, "buckets": buckets, "n": n}

    def predict_roll(self, H: int, spot: float, prev: float, day_open: float) -> dict[str, Any]:
        R = self.roll[H]
        prev_r = math.log(spot / prev) if prev else 0.0
        k = (_cls(prev_r, R["th"]) if prev_r else "SIDEWAYS", spot >= day_open)
        b = R["buckets"].get(k)
        nb = b["n"] if b else 0
        p = _smooth(b["counts"] if b else {}, R["base"], ALPHA_ROLL)
        mu = (b["mean"] * nb / (nb + SHRINK_ROLL)) if b else 0.0
        hi = b["hi90"] if b else None
        lo = b["lo10"] if b else None
        return {"p": p, "mu": mu, "pred": spot * math.exp(mu), "high": spot * math.exp(hi) if hi is not None else None,
                "low": spot * math.exp(lo) if lo is not None else None, "n": nb, "th": R["th"],
                "bucket": {"last_move": k[0], "vs_open": "ABOVE" if k[1] else "BELOW"},
                "base": R["base"], "confidence": _confidence(p, nb)}

    # opening --------------------------------------------------------
    def _build_open(self) -> None:
        rows = []
        prev_close = None
        for d in self.days:
            o = d.price(0)
            path = [math.log(d.price(m) / o) for m in range(1, SESSION_MIN + 1)]
            gap = math.log(o / prev_close) if prev_close else None
            rows.append({"gap": gap, "path": path, "max": math.log(max(d.h) / o), "min": math.log(min(d.lo) / o)})
            prev_close = d.c[-1]
        self.prev_close_last = prev_close
        gaps = [abs(r["gap"]) for r in rows if r["gap"] is not None]
        self.gap_th = 0.5 * _median(gaps) if gaps else 0.0
        for r in rows:
            r["gb"] = _cls(r["gap"], self.gap_th) if r["gap"] is not None else None
        self.open_rows = rows
        self.th_t = [0.5 * _median([abs(r["path"][t]) for r in rows]) for t in range(SESSION_MIN)]
        th_close = self.th_t[-1]
        for r in rows:
            r["scn"] = {"UP": "BULL", "DOWN": "BEAR", "SIDEWAYS": "RANGE"}[_cls(r["path"][-1], th_close)]

    def predict_open(self, open_px: float, prev_close: float | None) -> dict[str, Any]:
        gap = math.log(open_px / prev_close) if prev_close else None
        gb = _cls(gap, self.gap_th) if gap is not None else None
        rows = self.open_rows
        sub = [r for r in rows if gb is not None and r["gb"] == gb]
        paths: dict[int, list[dict[str, Any]]] = {}
        for H in ENGINES:
            pts = []
            for m in range(H, SESSION_MIN + 1, H):
                t = m - 1
                th = self.th_t[t]
                allc = {c: 0 for c in CLASSES}
                for r in rows:
                    allc[_cls(r["path"][t], th)] += 1
                base = {c: allc[c] / len(rows) for c in CLASSES}
                cnt = {c: 0 for c in CLASSES}
                for r in sub:
                    cnt[_cls(r["path"][t], th)] += 1
                p = _smooth(cnt, base, ALPHA_OPEN)
                mean = (sum(r["path"][t] for r in sub) / len(sub)) if sub else 0.0
                mu = mean * len(sub) / (len(sub) + SHRINK_OPEN)
                xs = [r["path"][t] for r in (sub if len(sub) >= 5 else rows)]
                pts.append({"m": m, "pred": round(open_px * math.exp(mu), 2), "p": {k: round(v, 4) for k, v in p.items()},
                            "dir": max(p, key=p.get), "low": round(open_px * math.exp(_q(xs, 0.1)), 2),
                            "high": round(open_px * math.exp(_q(xs, 0.9)), 2), "th": th,
                            "base_dir": max(base, key=base.get), "base_p": round(max(base.values()), 4)})
            paths[H] = pts
        # scenarios
        allc = {s: sum(1 for r in rows if r["scn"] == s) for s in ("BULL", "RANGE", "BEAR")}
        base = {s: allc[s] / len(rows) for s in allc}
        cnt = {s: sum(1 for r in sub if r["scn"] == s) for s in allc}
        n = len(sub)
        prior = {s: (cnt[s] + ALPHA_OPEN * base[s]) / (n + ALPHA_OPEN) for s in allc}
        scen = []
        for s in ("BULL", "RANGE", "BEAR"):
            cls_rows = [r for r in rows if r["scn"] == s] or rows
            checkpoints = []
            for m in range(15, SESSION_MIN + 1, 15):
                xs = [r["path"][m - 1] for r in cls_rows]
                sd_all = (sum(x * x for x in (r["path"][m - 1] for r in rows)) / len(rows)) ** 0.5
                mu = sum(xs) / len(xs)
                sd = (sum((x - mu) ** 2 for x in xs) / len(xs)) ** 0.5 if len(xs) >= 3 else sd_all
                checkpoints.append({"m": m, "mu": mu, "sd": max(sd, 0.25 * sd_all, 1e-5),
                                    "pred": round(open_px * math.exp(mu), 2)})
            tgt = checkpoints[-1]["pred"]
            rng = (round(open_px * math.exp(_q([r["min"] for r in cls_rows], 0.25)), 2),
                   round(open_px * math.exp(_q([r["max"] for r in cls_rows], 0.75)), 2))
            th_c = self.th_t[-1]
            scen.append({"scenario": s, "probability": round(prior[s], 4), "history_days": len([r for r in rows if r["scn"] == s]),
                         "expected_target_close": tgt, "expected_range": rng, "expected_duration": "09:15-15:30",
                         "path": checkpoints,
                         "trigger": {"BULL": f"price holds above the open and extends above {open_px * math.exp(th_c):,.1f}",
                                     "RANGE": f"price stays between {open_px * math.exp(-th_c):,.1f} and {open_px * math.exp(th_c):,.1f}",
                                     "BEAR": f"price holds below the open and extends below {open_px * math.exp(-th_c):,.1f}"}[s],
                         "invalidation": {"BULL": f"close below {open_px * math.exp(-th_c):,.1f}",
                                          "RANGE": f"close outside {open_px * math.exp(-th_c):,.1f}-{open_px * math.exp(th_c):,.1f}",
                                          "BEAR": f"close above {open_px * math.exp(th_c):,.1f}"}[s]})
        scen.sort(key=lambda x: -x["probability"])
        p_day = paths[15][-1]["p"] if paths[15] else {c: 1 / 3 for c in CLASSES}
        return {"gap": gap, "gap_bucket": gb, "gap_threshold": self.gap_th, "bucket_days": n, "paths": paths,
                "scenarios": scen, "day_p": p_day,
                "expected_high": round(open_px * math.exp(_q([r["max"] for r in (sub if n >= 5 else rows)], 0.75)), 2),
                "expected_low": round(open_px * math.exp(_q([r["min"] for r in (sub if n >= 5 else rows)], 0.25)), 2),
                "expected_close": paths[15][-1]["pred"] if paths[15] else open_px,
                "expected_volatility_pts": round(open_px * (sum(r["path"][-1] ** 2 for r in rows) / len(rows)) ** 0.5, 1),
                "confidence": _confidence({c: p_day[c] for c in CLASSES}, n)}


# ---------------------------------------------------------------- storage
class Store:
    """Append-only JSON lines under <data>/oracle/<date>/<underlying>/. None = memory only (backtests)."""

    def __init__(self, root: Path | None) -> None:
        self.root = Path(root) if root else None
        if self.root:
            self.root.mkdir(parents=True, exist_ok=True)

    def append(self, name: str, rec: dict[str, Any]) -> None:
        if self.root:
            with open(self.root / name, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")

    def load(self, name: str) -> list[dict[str, Any]]:
        if not self.root or not (self.root / name).exists():
            return []
        out = []
        for line in (self.root / name).read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return out

    def write_once(self, name: str, rec: dict[str, Any]) -> dict[str, Any]:
        """Write a frozen record; if one already exists, return it unchanged instead."""
        if self.root and (self.root / name).exists():
            try:
                return json.loads((self.root / name).read_text(encoding="utf-8"))
            except ValueError:
                pass
        if self.root:
            (self.root / name).write_text(json.dumps(rec), encoding="utf-8")
        return rec

    def write(self, name: str, rec: dict[str, Any]) -> None:
        if self.root:
            (self.root / name).write_text(json.dumps(rec, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- metrics
def metrics(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """Price, direction and probability metrics over one engine's records (never mixed across engines)."""
    val = [r for r in recs if r.get("status") == "VALIDATED"]
    out: dict[str, Any] = {"count": len(recs), "validated": len(val),
                           "pending": sum(r.get("status") == "PENDING" for r in recs),
                           "unavailable": sum(r.get("status") in ("ACTUAL_UNAVAILABLE", "SESSION_ENDED") for r in recs)}
    if not val:
        return out
    errs = [r["actual"] - r["predicted_price"] for r in val]
    ae = [abs(e) for e in errs]
    mv = [abs(r["actual"] - r["spot"]) for r in val]
    out.update(mae=sum(ae) / len(ae), rmse=(sum(e * e for e in errs) / len(errs)) ** 0.5, max_abs_error=max(ae),
               bias=sum(errs) / len(errs), mape_pct=100 * sum(a / r["actual"] for a, r in zip(ae, val)) / len(val),
               mae_no_change=sum(mv) / len(mv))
    out["normalised_mae"] = out["mae"] / out["mae_no_change"] if out["mae_no_change"] else None
    hit = [r["predicted_direction"] == r["actual_direction"] for r in val]
    base_hit = [r.get("base_direction") == r["actual_direction"] for r in val]
    out.update(directional_accuracy=sum(hit) / len(hit), baseline_accuracy=sum(base_hit) / len(base_hit))
    conf = {a: {p: 0 for p in CLASSES} for a in CLASSES}
    for r in val:
        conf[r["actual_direction"]][r["predicted_direction"]] += 1
    per, recalls = {}, []
    for c in CLASSES:
        tp = conf[c][c]
        pred_n = sum(conf[a][c] for a in CLASSES)
        act_n = sum(conf[c].values())
        prec = tp / pred_n if pred_n else None
        rec = tp / act_n if act_n else None
        f1 = (2 * prec * rec / (prec + rec)) if prec and rec else None
        per[c] = {"precision": prec, "recall": rec, "f1": f1, "predicted": pred_n, "actual": act_n}
        if rec is not None:
            recalls.append(rec)
    out.update(confusion=conf, per_class=per, balanced_accuracy=sum(recalls) / len(recalls) if recalls else None)
    brier = ll = 0.0
    bins: dict[int, list[tuple[float, bool]]] = {}
    for r in val:
        p = r["p"]
        brier += sum((p[c] - (1.0 if r["actual_direction"] == c else 0.0)) ** 2 for c in CLASSES)
        ll += -math.log(max(p[r["actual_direction"]], 1e-9))
        mp = max(p.values())
        bins.setdefault(min(9, int(mp * 10)), []).append((mp, r["predicted_direction"] == r["actual_direction"]))
    n = len(val)
    out.update(brier=brier / n, log_loss=ll / n,
               calibration_error=sum(len(b) / n * abs(sum(x for x, _ in b) / len(b) - sum(h for _, h in b) / len(b))
                                     for b in bins.values()),
               reliability=[{"bin": f"{k / 10:.1f}-{(k + 1) / 10:.1f}", "n": len(b), "avg_prob": sum(x for x, _ in b) / len(b),
                             "hit_rate": sum(h for _, h in b) / len(b)} for k, b in sorted(bins.items())],
               avg_confidence=sum(r.get("confidence", 0) for r in val) / n,
               avg_entropy=sum(_entropy(r["p"]) for r in val) / n)
    rng = [r for r in val if r.get("predicted_low") is not None and r.get("predicted_high") is not None]
    if rng:
        out["range_coverage"] = sum(r["predicted_low"] <= r["actual"] <= r["predicted_high"] for r in rng) / len(rng)
    by: dict[str, list[bool]] = {}
    for r, h in zip(val, hit):
        by.setdefault(f"REG{r['regime']:02d}" if r.get("regime") else "none", []).append(h)
    out["by_regime"] = {k: {"n": len(v), "accuracy": sum(v) / len(v)} for k, v in sorted(by.items())}
    return out


# ---------------------------------------------------------------- error intelligence (spec 22.4-22.5)
ERROR_CLASSES = ("DIRECTION", "REVERSAL", "MAGNITUDE", "PATH", "TIMING", "VOLATILITY", "PROBABILITY_CALIBRATION",
                 "REGIME", "FEATURE_AVAILABILITY")
NOT_COMPUTED = {"DATA_QUALITY": "inputs pass the market-data gates before they reach ORACLE; failures show as ACTUAL_UNAVAILABLE",
                "MODEL_INSTABILITY": "needs model versions to change; one model version so far",
                "EVENT": "no event feed is wired to ORACLE yet"}


def classify_error(r: dict[str, Any], regime_now: int | None) -> dict[str, Any]:
    """Error classes and a root-cause verdict for one validated forecast. Rules, not learned; display only."""
    th = (r.get("threshold_pct") or 0) / 100
    spot, act = r["spot"], r["actual"]
    pd, ad = r["predicted_direction"], r["actual_direction"]
    p_act = (r.get("p") or {}).get(ad, 0.0)
    pmax = max((r.get("p") or {"x": 0}).values())
    lo, hi = r.get("predicted_low"), r.get("predicted_high")
    cl = []
    wrong = pd != ad
    if wrong:
        cl.append("DIRECTION")
        if {pd, ad} == {"UP", "DOWN"}:
            cl.append("REVERSAL")
        reached = (pd == "UP" and r.get("actual_high", 0) > spot * (1 + th)) or \
                  (pd == "DOWN" and r.get("actual_low", 1e18) < spot * (1 - th))
        if reached:
            cl.append("TIMING")                    # the predicted move happened inside the window, not at the target
        if pmax >= 0.6:
            cl.append("PROBABILITY_CALIBRATION")
    if lo is not None and hi is not None:
        if not lo <= act <= hi:
            cl.append("MAGNITUDE")
        elif r.get("actual_high", act) > hi or r.get("actual_low", act) < lo:
            cl.append("PATH")
    if th and abs(math.log(act / spot)) > 4 * th:
        cl.append("VOLATILITY")
    if r.get("regime") and regime_now and r["regime"] != regime_now:
        cl.append("REGIME")
    if (r.get("inputs") or {}).get("bucket_samples", 999) < 30:
        cl.append("FEATURE_AVAILABILITY")
    if not wrong and not cl:
        verdict = "CORRECT"
    elif not wrong:
        verdict = "DIRECTION RIGHT, RANGE OR PATH MISSED"
    elif "REGIME" in cl:
        verdict = "REGIME CHANGE DURING THE FORECAST"
    elif "FEATURE_AVAILABILITY" in cl:
        verdict = "WEAK MODEL (thin evidence for this situation)"
    elif "PROBABILITY_CALIBRATION" in cl and p_act < 0.2:
        verdict = "POORLY CALIBRATED (confident and wrong)"
    elif p_act >= 0.2:
        verdict = "REASONABLE FORECAST, UNLIKELY OUTCOME"
    else:
        verdict = "WEAK MODEL"
    return {"classes": cl, "verdict": verdict, "p_actual": round(p_act, 4)}


def error_summary(recs: list[dict[str, Any]]) -> dict[str, Any]:
    val = [r for r in recs if r.get("status") == "VALIDATED" and r.get("error_analysis")]
    cls = {c: 0 for c in ERROR_CLASSES}
    ver: dict[str, int] = {}
    for r in val:
        for c in r["error_analysis"]["classes"]:
            cls[c] = cls.get(c, 0) + 1
        v = r["error_analysis"]["verdict"]
        ver[v] = ver.get(v, 0) + 1
    return {"validated": len(val), "classes": cls, "verdicts": dict(sorted(ver.items(), key=lambda kv: -kv[1])),
            "not_computed": NOT_COMPUTED}


# ---------------------------------------------------------------- engine
@dataclass
class _U:
    day_open: float | None = None
    open_ms: int | None = None
    snapshot: dict[str, Any] | None = None
    bars: dict[int, tuple[float, float, float]] = field(default_factory=dict)    # bar end ms -> (close, high, low)
    ends: list[int] = field(default_factory=list)
    recs: dict[str, dict[str, Any]] = field(default_factory=dict)                # forecast id -> record (+ actual)
    keys: dict[tuple[str, int], str] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    survival: list[dict[str, Any]] = field(default_factory=list)
    drift: list[dict[str, Any]] = field(default_factory=list)
    scorecard: dict[str, Any] | None = None
    store: Store | None = None
    model: EmpiricalModel | None = None
    model_note: str = ""
    regime_now: int | None = None


class OracleValidator:
    def __init__(self, session_date: date, history: Callable[[str], list[Day]] | None = None,
                 store_root: Callable[[str], Path | None] | None = None, max_days: int = 60) -> None:
        self.session_date = session_date
        self.max_days = max_days
        self.history = history
        self.store_root = store_root
        self.u: dict[str, _U] = {}
        self.close_ms = _open_ms(session_date) + SESSION_MIN * 60_000

    # ---- setup ----
    def _state(self, und: str) -> _U:
        if und in self.u:
            return self.u[und]
        st = _U()
        st.store = Store(self.store_root(und) if self.store_root else None)
        try:
            days = self.history(und) if self.history else []
        except Exception as e:  # noqa: BLE001  history problems must never stop the feed
            days, st.model_note = [], f"history unreadable: {type(e).__name__}"
        st.model = EmpiricalModel(days, self.session_date, self.max_days)
        st.model_note = st.model_note or st.model.note
        for r in st.store.load("forecasts.jsonl"):                       # forecasts already issued today stay as issued
            st.recs[r["forecast_id"]] = dict(r)
            st.keys[(r["engine"], r["created_ms"])] = r["forecast_id"]
            st.order.append(r["forecast_id"])
        for v in st.store.load("validations.jsonl"):
            if v.get("forecast_id") in st.recs:
                st.recs[v["forecast_id"]].update({k: v[k] for k in v if k != "forecast_id"})
        st.survival = st.store.load("survival.jsonl")
        st.drift = st.store.load("drift.jsonl")
        self.u[und] = st
        return st

    # ---- feed ----
    def on_open(self, und: str, ms: int, price: float, regime: int | None, rebuilt: bool) -> None:
        """First index print at or after 09:15: freeze the Market-Open ORACLE, start the rolling engines."""
        st = self._state(und)
        if st.day_open is not None or ms < _open_ms(self.session_date) or ms >= self.close_ms:
            return
        st.day_open, st.open_ms = price, ms
        m = st.model
        if not m.ok:
            snap = {"engine": "OPEN", "status": "UNAVAILABLE", "reason": m.note, "trading_date": self.session_date.isoformat(),
                    "instrument": und, "model_version": MODEL_VERSION}
        else:
            prev = m.prev_close_last
            o = m.predict_open(price, prev)
            first = {H: o["paths"][H][0] for H in ENGINES}
            snap = {"engine": "OPEN", "status": "FROZEN", "forecast_id": f"{und}-{self.session_date.isoformat()}-OPEN",
                    "trading_date": self.session_date.strftime("%d%m%Y"), "instrument": und,
                    "forecast_ms": _open_ms(self.session_date), "input_ms": ms, "opening_price": price,
                    "previous_close": prev, "gap_pct": None if o["gap"] is None else round(100 * o["gap"], 3),
                    "gap_bucket": o["gap_bucket"], "bucket_days": o["bucket_days"],
                    "oracle_1m_open": first[1]["pred"], "oracle_5m_open": first[5]["pred"], "oracle_15m_open": first[15]["pred"],
                    "direction": {"UP": "BULLISH", "DOWN": "BEARISH", "SIDEWAYS": "NEUTRAL"}[max(o["day_p"], key=o["day_p"].get)],
                    "p_up": o["day_p"]["UP"], "p_down": o["day_p"]["DOWN"], "p_sideways": o["day_p"]["SIDEWAYS"],
                    "expected_high": o["expected_high"], "expected_low": o["expected_low"], "expected_close": o["expected_close"],
                    "expected_volatility_pts": o["expected_volatility_pts"], "confidence": o["confidence"],
                    "regime": regime, "model_version": MODEL_VERSION, "history": m.note,
                    "data_quality": "history " + m.note, "origin": "REBUILT" if rebuilt else "LIVE",
                    "paths": {str(H): o["paths"][H] for H in ENGINES}, "scenarios": o["scenarios"],
                    "attribution": {"method": "bucket only (no model weights)", "inputs": {"opening_gap": o["gap_bucket"]},
                                    "causal": "NOT AVAILABLE"}}
        st.snapshot = st.store.write_once("open_snapshot.json", snap)     # frozen: an earlier one wins
        if st.snapshot.get("status") == "FROZEN" and not st.survival:
            st.survival.append({"ms": st.snapshot["forecast_ms"], "probs": {s["scenario"]: s["probability"]
                                                                            for s in st.snapshot["scenarios"]}, "kl_from_open": 0.0})
        for H in ROLLING:
            self._make(und, st, H, _open_ms(self.session_date), price, price, regime, rebuilt)

    def on_bar(self, und: str, end_ms: int, close: float, high: float, low: float, regime: int | None,
               rebuilt: bool) -> None:
        """A 1-minute index bar ending at end_ms has closed (validated by CVMD upstream)."""
        st = self._state(und)
        if st.day_open is None or end_ms > self.close_ms:
            return
        st.bars[end_ms] = (close, high, low)
        st.regime_now = regime if regime is not None else st.regime_now
        bisect.insort(st.ends, end_ms)
        self._resolve(und, st, end_ms)
        m = (end_ms - _open_ms(self.session_date)) // 60_000
        for H in ROLLING:
            if m % H == 0 and end_ms + H * 60_000 <= self.close_ms:
                prev_ms = end_ms - H * 60_000
                prev = st.bars.get(prev_ms, (st.day_open,))[0] if prev_ms > _open_ms(self.session_date) else st.day_open
                self._make(und, st, H, end_ms, close, prev, regime, rebuilt)
        if m % 15 == 0:
            self._survive(st, end_ms, close)
        if end_ms >= self.close_ms:
            self.finish(und)

    # ---- forecasts ----
    def _make(self, und: str, st: _U, H: int, at_ms: int, spot: float, prev: float, regime: int | None,
              rebuilt: bool) -> None:
        eng = f"{H}M"
        if (eng, at_ms) in st.keys:
            return                                                   # already issued (e.g. before a restart)
        if not st.model.ok:
            return
        pr = st.model.predict_roll(H, spot, prev, st.day_open)
        p = {c: round(pr["p"][c], 4) for c in CLASSES}
        fid = f"{und}-{eng}-{_hhmm(at_ms).replace(':', '')}-{self.session_date.strftime('%Y%m%d')}"
        rec = {"forecast_id": fid, "engine": eng, "instrument": und, "trading_date": self.session_date.isoformat(),
               "created_ms": at_ms, "target_start_ms": at_ms, "target_ms": at_ms + H * 60_000, "spot": spot,
               "predicted_price": round(pr["pred"], 2), "predicted_high": round(pr["high"], 2) if pr["high"] else None,
               "predicted_low": round(pr["low"], 2) if pr["low"] else None,
               "predicted_direction": max(p, key=p.get), "p": p, "confidence": pr["confidence"],
               "base_direction": max(pr["base"], key=pr["base"].get), "threshold_pct": round(100 * pr["th"], 4),
               "regime": regime, "model_version": MODEL_VERSION, "inputs": {**pr["bucket"], "bucket_samples": pr["n"]},
               "data_quality": "history " + st.model.note, "origin": "REBUILT" if rebuilt else "LIVE", "status": "PENDING"}
        st.store.append("forecasts.jsonl", rec)
        st.recs[fid] = rec
        st.keys[(eng, at_ms)] = fid
        st.order.append(fid)
        if H == 15 and st.snapshot and st.snapshot.get("status") == "FROZEN":
            self._drift(st, rec)

    def _resolve(self, und: str, st: _U, end_ms: int) -> None:
        for fid in st.order:
            r = st.recs[fid]
            if r["status"] != "PENDING" or r["target_ms"] > end_ms:
                continue
            bar = st.bars.get(r["target_ms"])
            if bar is None:
                v = {"forecast_id": fid, "status": "ACTUAL_UNAVAILABLE", "validated_ms": end_ms}
            else:
                lo_i = bisect.bisect_right(st.ends, r["created_ms"])
                hi_i = bisect.bisect_right(st.ends, r["target_ms"])
                win = [st.bars[e] for e in st.ends[lo_i:hi_i]]
                actual = bar[0]
                v = {"forecast_id": fid, "status": "VALIDATED", "validated_ms": end_ms, "actual": actual,
                     "actual_high": max(b[1] for b in win), "actual_low": min(b[2] for b in win),
                     "actual_direction": _cls(math.log(actual / r["spot"]), r["threshold_pct"] / 100),
                     "error": round(actual - r["predicted_price"], 2)}
                v["error_analysis"] = classify_error({**r, **v}, st.regime_now)
            r.update({k: x for k, x in v.items() if k != "forecast_id"})
            st.store.append("validations.jsonl", v)

    # ---- opening path, survival, drift, decay ----
    def open_path(self, st: _U, H: int) -> list[dict[str, Any]]:
        s = st.snapshot or {}
        if s.get("status") != "FROZEN":
            return []
        o = _open_ms(self.session_date)
        out = []
        for pt in s["paths"][str(H)]:
            t = o + pt["m"] * 60_000
            bar = st.bars.get(t)
            row = {"target_ms": t, "predicted_price": pt["pred"], "predicted_direction": pt["dir"], "p": pt["p"],
                   "predicted_low": pt["low"], "predicted_high": pt["high"], "base_direction": pt["base_dir"],
                   "spot": s["opening_price"], "status": "PENDING"}
            if bar is not None:
                row.update(status="VALIDATED", actual=bar[0], error=round(bar[0] - pt["pred"], 2),
                           actual_direction=_cls(math.log(bar[0] / s["opening_price"]), pt["th"]))
            elif t <= (st.ends[-1] if st.ends else 0):
                row["status"] = "ACTUAL_UNAVAILABLE"
            out.append(row)
        return out

    def _survive(self, st: _U, ms: int, price: float) -> None:
        s = st.snapshot or {}
        if s.get("status") != "FROZEN":
            return
        m = (ms - _open_ms(self.session_date)) // 60_000
        r = math.log(price / s["opening_price"])
        prior = {x["scenario"]: x["probability"] for x in s["scenarios"]}
        like = {}
        for x in s["scenarios"]:
            cp = next((c for c in x["path"] if c["m"] == m), None)
            if cp is None:
                return
            like[x["scenario"]] = _norm_pdf(r, cp["mu"], cp["sd"])
        z = sum(prior[k] * like[k] for k in prior) or 1e-12
        post = {k: round(prior[k] * like[k] / z, 4) for k in prior}
        if sum(post.values()) == 0:
            post = dict(prior)
        if not any(x["ms"] == ms for x in st.survival):
            st.survival.append({"ms": ms, "probs": post, "observed_return_pct": round(100 * r, 3),
                                "kl_from_open": round(_kl({k: max(v, 1e-9) for k, v in post.items()}, prior), 4),
                                "entropy": round(_entropy(post), 4)})
            st.store.append("survival.jsonl", st.survival[-1])

    def _drift(self, st: _U, rec: dict[str, Any]) -> None:
        """Opening 15-minute path entry for this target vs the rolling 15M forecast for the same target."""
        if any(d["ms"] == rec["created_ms"] for d in st.drift):
            return
        o = next((p for p in st.snapshot["paths"]["15"] if _open_ms(self.session_date) + p["m"] * 60_000 == rec["target_ms"]), None)
        if o is None:
            return
        tv = 0.5 * sum(abs(o["p"][c] - rec["p"][c]) for c in CLASSES)
        sd = max((o["high"] - o["low"]) / 2.563, 1e-6)
        dpx = abs(rec["predicted_price"] - o["pred"])
        score = round(100 * (0.5 * tv + 0.5 * min(1.0, dpx / (2 * sd))))
        width_o = o["high"] - o["low"]
        width_r = (rec["predicted_high"] or 0) - (rec["predicted_low"] or 0)
        od, cd = o["dir"], rec["predicted_direction"]
        recent = [d["current"] for d in st.drift[-4:]] + [cd]
        changes = sum(1 for a, b in zip(recent, recent[1:]) if a != b)
        if changes >= 3:
            cls = "Forecast instability"
        elif od == cd:
            cls = "Stable trend" if od != "SIDEWAYS" else "Range formation"
        elif od in ("UP", "DOWN") and cd == "SIDEWAYS":
            cls = "Trend weakening"
        elif od == "SIDEWAYS" and cd in ("UP", "DOWN"):
            cls = "Trend acceleration"
        else:
            cls = "Reversal"
        # the rolling range is for 15 minutes and the opening one from 09:15, so the volatility label compares
        # the rolling width with the opening path's 15-minute step only roughly
        rec_d = {"ms": rec["created_ms"], "target_ms": rec["target_ms"], "opening": od, "current": cd,
                 "score": score, "class": cls, "tv_distance": round(tv, 4), "price_gap": round(dpx, 2),
                 "width_ratio": round(width_r / width_o, 3) if width_o else None}
        st.drift.append(rec_d)
        st.store.append("drift.jsonl", rec_d)

    def decay(self, st: _U) -> dict[str, Any]:
        rows = [r for r in self.open_path(st, 1) if r["status"] == "VALIDATED"]
        if not rows:
            return {"windows": [], "half_life": None, "note": "no validated opening-path targets yet"}
        o = _open_ms(self.session_date)
        wins = []
        for end in DECAY_ENDS:
            h, mi = map(int, end.split(":"))
            t_end = o + ((h * 60 + mi) - (9 * 60 + 15)) * 60_000
            xs = [r for r in rows if r["target_ms"] <= t_end]
            if not xs or (wins and wins[-1]["n"] == len(xs)):
                continue
            wins.append({"window": f"09:15-{end}", "n": len(xs),
                         "accuracy": sum(r["predicted_direction"] == r["actual_direction"] for r in xs) / len(xs),
                         "baseline": sum(r["base_direction"] == r["actual_direction"] for r in xs) / len(xs),
                         "mae": sum(abs(r["error"]) for r in xs) / len(xs)})
        # half-life: first 30-minute window (at least 20 validated targets) whose accuracy is at or below the
        # accuracy of always predicting the history's most common class over the same targets
        half = None
        for i in range(len(rows)):
            w = [r for r in rows if rows[i]["target_ms"] - 30 * 60_000 < r["target_ms"] <= rows[i]["target_ms"]]
            if len(w) < 20:
                continue
            acc = sum(r["predicted_direction"] == r["actual_direction"] for r in w) / len(w)
            base = sum(r["base_direction"] == r["actual_direction"] for r in w) / len(w)
            if acc <= base:
                half = {"reached_ms": rows[i]["target_ms"], "minutes": (rows[i]["target_ms"] - o) // 60_000,
                        "window_accuracy": acc, "baseline": base}
                break
        return {"windows": wins, "half_life": half,
                "note": None if half else "half-life not reached so far (or fewer than 20 validated targets in a window)"}

    # ---- close ----
    def finish(self, und: str) -> dict[str, Any] | None:
        st = self.u.get(und)
        if st is None or st.scorecard is not None:
            return st.scorecard if st else None
        for fid in st.order:
            r = st.recs[fid]
            if r["status"] == "PENDING":
                v = {"forecast_id": fid, "status": "SESSION_ENDED"}
                r["status"] = "SESSION_ENDED"
                st.store.append("validations.jsonl", v)
        st.scorecard = self.scorecard(und)
        st.store.write("scorecard.json", st.scorecard)
        return st.scorecard

    def scorecard(self, und: str) -> dict[str, Any]:
        st = self._state(und)
        eng = {e: metrics([st.recs[f] for f in st.order if st.recs[f]["engine"] == e]) for e in ROLL_NAMES}
        openm = {str(H): metrics(self.open_path(st, H)) for H in ENGINES}
        dirs = [st.recs[f]["predicted_direction"] for f in st.order if st.recs[f]["engine"] == "15M"]
        regs = [st.recs[f].get("regime") for f in st.order if st.recs[f]["engine"] == "1M"]
        s = st.snapshot or {}
        limitations = ["Empirical baseline model (emp-cond-1.0); not machine learning and not validated.",
                       f"History: {st.model_note}."]
        if s.get("origin") == "REBUILT":
            limitations.append("The opening forecast was rebuilt after a late start (from data available at 09:15), not issued live.")
        if any(st.recs[f].get("origin") == "REBUILT" for f in st.order):
            limitations.append("Some rolling forecasts were rebuilt while the app replayed the morning.")
        return {"trading_date": self.session_date.strftime("%d%m%Y"), "instrument": und, "model_version": MODEL_VERSION,
                "market_open": {k: s.get(k) for k in ("status", "direction", "p_up", "p_down", "p_sideways", "expected_high",
                                                      "expected_low", "expected_close", "regime", "confidence", "origin")},
                "rolling": eng, "opening_paths": openm, "decay": self.decay(st),
                "errors": {e: error_summary([st.recs[f] for f in st.order if st.recs[f]["engine"] == e]) for e in ROLL_NAMES},
                "drift": {"avg": (sum(d["score"] for d in st.drift) / len(st.drift)) if st.drift else None,
                          "max": max((d["score"] for d in st.drift), default=None),
                          "classes": {c: sum(1 for d in st.drift if d["class"] == c) for c in {d["class"] for d in st.drift}}},
                "direction_changes_15m": sum(1 for a, b in zip(dirs, dirs[1:]) if a != b),
                "regime_changes": sum(1 for a, b in zip(regs, regs[1:]) if a != b and a and b),
                "path_survival": st.survival[-1] if st.survival else None,
                "grade": "INSUFFICIENT EVIDENCE",
                "grade_note": "Grades need many validated sessions; one day of results is not evidence of skill.",
                "limitations": limitations, "decision_use": False}

    # ---- views ----
    def view(self, und: str, limit: int = 60) -> dict[str, Any]:
        st = self._state(und)
        out: dict[str, Any] = {"instrument": und, "model_version": MODEL_VERSION, "model": st.model_note,
                               "model_ok": st.model.ok, "decision_use": False, "validation": "UNVALIDATED",
                               "open": None, "engines": {}, "pending": []}
        s = st.snapshot
        if s:
            out["open"] = {k: v for k, v in s.items() if k != "paths"}
            out["open_paths"] = {str(H): self.open_path(st, H) for H in ENGINES}
        for e in ROLL_NAMES:
            recs = [st.recs[f] for f in st.order if st.recs[f]["engine"] == e]
            out["engines"][e] = {"latest": recs[-1] if recs else None, "history": recs[-limit:][::-1], "metrics": metrics(recs),
                                 "status": "RUNNING" if st.model.ok and st.day_open is not None else
                                 ("UNAVAILABLE: " + st.model_note if not st.model.ok else "WAITING FOR 09:15")}
        out["pending"] = sorted([st.recs[f] for f in st.order if st.recs[f]["status"] == "PENDING"], key=lambda r: r["target_ms"])
        out["opening_metrics"] = {str(H): metrics(self.open_path(st, H)) for H in ENGINES} if s and s.get("status") == "FROZEN" else {}
        out["survival"] = st.survival
        out["drift"] = st.drift[-30:]
        out["decay"] = self.decay(st)
        out["errors"] = {e: error_summary([st.recs[f] for f in st.order if st.recs[f]["engine"] == e]) for e in ROLL_NAMES}
        out["scorecard"] = st.scorecard
        out["actual_path"] = [{"t": e, "c": st.bars[e][0]} for e in st.ends]
        return out


def history_from_csv(path: Path) -> list[Day]:
    """Read the rolling 1-minute file (time_ist, epoch_s, open, high, low, close, ...)."""
    import csv
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as fh:
        rd = csv.reader(fh)
        next(rd, None)
        return days_from_rows((r[1], r[2], r[3], r[4], r[5]) for r in rd if len(r) >= 6)


def history_before(days: list[Day], d: date) -> list[Day]:
    return [x for x in days if x.day < d]


def yesterday(d: date) -> date:
    return d - timedelta(days=1)
