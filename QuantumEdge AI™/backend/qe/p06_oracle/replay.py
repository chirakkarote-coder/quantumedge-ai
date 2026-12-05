"""ORACLE historical replay and walk-forward validation (ORACLE-TECH-001 v2.0, Parts XI-XIII, sections 34-37).

Replay (section 19): each history day is replayed minute by minute through the same OracleValidator the
live app uses. The 09:15 Market-Open ORACLE is frozen from the open print, the 1M/5M/15M engines forecast
after each bar closes, and each forecast is validated only once its target bar has closed.

Timestamp convention (19.3): a forecast is issued immediately after the bar that ends at its timestamp has
closed, and uses that bar's close. 1-minute index bars are treated as available at their end time; DhanHQ
history carries no separate availability time, which is stated as a limitation.

Point in time (14, 21): the model for day D is fitted only on days before D minus an embargo. A leakage guard
checks every forecast and validation while the replay runs and fails the run on any breach.

Walk-forward (20): days in time order are split into folds of [validation | embargo | test]. For each fold the
candidate configurations (training-window lengths) are scored on the validation days only; the best one by
log loss is then scored once on the untouched test days. Every forecast is refitted from days strictly before
its own day, so training data always precedes the day it predicts. Labels end at 15:30 on their own day, so
no label overlaps another day; the embargo removes the days just before a block from its training window.

Reproducibility (19.5): each run writes a manifest with the dataset checksum, model and config versions,
environment and an output checksum. The same data and config give the same output checksum.

Research only: decision_use is False, nothing is promoted, and the grade stays INSUFFICIENT EVIDENCE until
the spec's minimum evidence (12+ out-of-sample test windows) is met and the model beats its baselines.
"""
from __future__ import annotations

import hashlib
import json
import math
import platform as _platform
import random
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

from . import validation as V
from .validation import CLASSES, ENGINES, SESSION_MIN, Day, EmpiricalModel, OracleValidator, _open_ms

REPLAY_VERSION = "oracle-replay-1.0"
MIN_TEST_WINDOWS = 12


class LeakageError(RuntimeError):
    pass


# ---------------------------------------------------------------- replay one day
def replay_day(und: str, day: Day, history: list[Day], train_days: int, embargo: int = 0,
               guard: bool = True) -> dict[str, Any]:
    """Replay one session. history: all known days (any order); only days before day minus embargo are used."""
    prior = sorted((d for d in history if d.day < day.day), key=lambda d: d.day)
    if embargo:
        prior = prior[:-embargo] if len(prior) > embargo else []
    train = prior[-train_days:]
    ov = OracleValidator(day.day, history=lambda _u: train, max_days=max(train_days, 1))
    t0 = _open_ms(day.day)
    ov.on_open(und, t0, day.o[0], None, False)
    st = ov.u[und]
    if guard:
        last_train = max((d.day for d in st.model.days), default=None)
        if last_train is not None and last_train >= day.day:
            raise LeakageError(f"{und} {day.day}: model trained on {last_train}, not before the session")
    seen = {f for f in st.order}
    for m in range(1, SESSION_MIN + 1):
        end = t0 + m * 60_000
        ov.on_bar(und, end, day.c[m - 1], day.h[m - 1], day.lo[m - 1], None, False)
        if guard:
            for fid in st.order:
                r = st.recs[fid]
                if fid not in seen:
                    seen.add(fid)
                    if r["created_ms"] > end:
                        raise LeakageError(f"{fid} issued at {r['created_ms']} before its input bar closed ({end})")
                if r["status"] == "VALIDATED" and r["target_ms"] > end:
                    raise LeakageError(f"{fid} validated before its target bar closed")
    ov.finish(und)
    keep = ("engine", "created_ms", "target_ms", "spot", "predicted_price", "predicted_low", "predicted_high",
            "predicted_direction", "base_direction", "p", "confidence", "actual", "actual_direction", "status",
            "error_analysis")
    recs = [{k: st.recs[f].get(k) for k in keep} for f in st.order]
    snap = st.snapshot or {}
    open_rec = None
    if snap.get("status") == "FROZEN":
        close = day.c[-1]
        th = st.model.th_t[-1] if st.model.ok else 0.0
        act = V._cls(math.log(close / day.o[0]), th)
        p = {"UP": snap["p_up"], "DOWN": snap["p_down"], "SIDEWAYS": snap["p_sideways"]}
        open_rec = {"p": p, "predicted_direction": max(p, key=p.get), "actual_direction": act,
                    "predicted_price": snap["expected_close"], "actual": close, "spot": day.o[0],
                    "predicted_low": snap.get("expected_low"), "predicted_high": snap.get("expected_high"),
                    "base_direction": "SIDEWAYS", "confidence": snap.get("confidence"), "status": "VALIDATED"}
    return {"day": day.day.isoformat(), "train_days": len(train), "model_ok": st.model.ok,
            "records": recs, "open": open_rec}


# ---------------------------------------------------------------- scoring
def _score(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """metrics() plus the climatology (base-rate) log loss on the same records, for the baseline comparison."""
    m = V.metrics(recs)
    val = [r for r in recs if r.get("status") == "VALIDATED"]
    if val:
        n = len(val)
        freq = {c: sum(r["actual_direction"] == c for r in val) / n for c in CLASSES}
        m["log_loss_climatology"] = -sum(math.log(max(freq[r["actual_direction"]], 1e-9)) for r in val) / n
        m["log_loss_uniform"] = math.log(3)
    return m


def _day_ll(day_recs: list[dict[str, Any]], engine: str) -> tuple[float, int]:
    xs = [-math.log(max(r["p"][r["actual_direction"]], 1e-9)) for r in day_recs
          if r["engine"] == engine and r.get("status") == "VALIDATED"]
    return (sum(xs), len(xs))


def _block_bootstrap(diffs: list[float], seed: int = 7, n: int = 2000) -> tuple[float, float] | None:
    """95% CI of the mean of per-day values, resampling whole days (keeps intraday dependence)."""
    if len(diffs) < 5:
        return None
    rnd = random.Random(seed)
    k = len(diffs)
    means = sorted(sum(diffs[rnd.randrange(k)] for _ in range(k)) / k for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def _checksum(days: list[Day]) -> str:
    h = hashlib.sha256()
    for d in days:
        h.update(d.day.isoformat().encode())
        h.update(json.dumps([d.o[0], d.c], separators=(",", ":")).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- walk-forward
def walk_forward(und: str, days: list[Day], candidates: tuple[int, ...] = (20, 60, 120), val_days: int = 20,
                 test_days: int = 20, embargo: int = 0, min_train: int = V.MIN_HISTORY_DAYS,
                 progress: Callable[[str, int, int], None] | None = None, with_models: bool = True) -> dict[str, Any]:
    days = sorted(days, key=lambda d: d.day)
    t_start = time.time()
    first = min_train + embargo
    usable = len(days) - first
    folds: list[dict[str, Any]] = []
    if usable >= val_days + embargo + test_days:
        n_folds = (usable - val_days - embargo) // test_days
        s0 = len(days) - n_folds * test_days                 # last fold ends on the last day
        for i in range(n_folds):
            ts = s0 + i * test_days
            folds.append({"val": (ts - embargo - val_days, ts - embargo), "test": (ts, ts + test_days)})
    cache: dict[tuple[int, int], dict[str, Any]] = {}
    total = sum((f["val"][1] - f["val"][0]) * len(candidates) + (f["test"][1] - f["test"][0]) for f in folds)
    done = 0

    def run(i: int, tw: int) -> dict[str, Any]:
        nonlocal done
        if (i, tw) not in cache:
            cache[(i, tw)] = replay_day(und, days[i], days, tw, embargo)
            done += 1
            if progress:
                progress(f"{days[i].day} window {tw}", done, max(total, 1))
        return cache[(i, tw)]

    out_folds, test_recs, open_recs, ll_diff = [], [], [], {e: [] for e in ("1M", "5M", "15M")}
    for k, f in enumerate(folds):
        for key in [key for key in cache if key[0] < f["val"][0]]:
            del cache[key]                                   # days before this fold are never replayed again
        scores = {}
        for tw in candidates:
            recs = [r for i in range(*f["val"]) for r in run(i, tw)["records"]]
            sc = {e: _score([r for r in recs if r["engine"] == e]) for e in ("1M", "5M", "15M")}
            lls = [sc[e].get("log_loss") for e in sc if sc[e].get("log_loss") is not None]
            scores[tw] = {"log_loss": sum(lls) / len(lls) if lls else math.inf, "by_engine": sc}
        best = min(candidates, key=lambda c: scores[c]["log_loss"])
        reps = [run(i, best) for i in range(*f["test"])]
        recs = [r for rp in reps for r in rp["records"]]
        test_recs += recs
        open_recs += [rp["open"] for rp in reps if rp["open"]]
        for rp in reps:
            day_val = [r for r in rp["records"] if r.get("status") == "VALIDATED"]
            for e in ll_diff:
                xs = [r for r in day_val if r["engine"] == e]
                if xs:
                    s, n = _day_ll(xs, e)
                    ll_diff[e].append(s / n - math.log(3))      # model minus uniform, per day (negative = better)
        out_folds.append({
            "fold": k + 1, "validation": [days[f["val"][0]].day.isoformat(), days[f["val"][1] - 1].day.isoformat()],
            "test": [days[f["test"][0]].day.isoformat(), days[f["test"][1] - 1].day.isoformat()],
            "chosen_train_days": best,
            "validation_log_loss": {str(c): round(scores[c]["log_loss"], 4) for c in candidates},
            "test_metrics": {e: _brief(_score([r for r in recs if r["engine"] == e])) for e in ("1M", "5M", "15M")},
        })
    overall = {e: _brief(_score([r for r in test_recs if r["engine"] == e])) for e in ("1M", "5M", "15M")}
    for e in overall:
        ci = _block_bootstrap(ll_diff[e])
        overall[e]["log_loss_vs_uniform_ci95"] = [round(ci[0], 4), round(ci[1], 4)] if ci else None
    grade, why = _grade(len(out_folds), overall)
    models = None
    if folds and with_models:
        from .ensemble import research
        if progress:
            progress("independent models, ensemble, calibration, Meta-ORACLE", done, max(total, 1))
        models = research(days, folds, train_days=max(candidates), embargo=embargo)
        models["grade"] = ("INSUFFICIENT EVIDENCE" if len(folds) < MIN_TEST_WINDOWS else
                           "CHALLENGER BEATS BASELINE (paper research)" if any(
                               v.get("beats_baseline") for h in models["by_horizon"].values()
                               for k, v in h.items() if k in ("ENSEMBLE_CAL", "META")) else "NO DEMONSTRATED SKILL")
    errors = {e: V.error_summary([r for r in test_recs if r["engine"] == e]) for e in ("1M", "5M", "15M")}
    return {"underlying": und, "folds": out_folds, "overall_test": overall, "models": models, "errors": errors,
            "market_open": _brief(_score(open_recs)) if open_recs else None,
            "grade": grade, "grade_reason": why, "n_days": len(days),
            "first_day": days[0].day.isoformat() if days else None, "last_day": days[-1].day.isoformat() if days else None,
            "config": {"candidates_train_days": list(candidates), "val_days": val_days, "test_days": test_days,
                       "embargo_days": embargo, "selection": "lowest mean validation log loss over 1M/5M/15M"},
            "seconds": round(time.time() - t_start, 1)}


def _brief(m: dict[str, Any]) -> dict[str, Any]:
    keys = ("validated", "directional_accuracy", "baseline_accuracy", "balanced_accuracy", "log_loss",
            "log_loss_climatology", "log_loss_uniform", "brier", "calibration_error", "mae", "mae_no_change",
            "normalised_mae", "range_coverage", "avg_confidence")
    return {k: (round(m[k], 4) if isinstance(m.get(k), float) else m.get(k)) for k in keys if k in m}


def _grade(n_folds: int, overall: dict[str, Any]) -> tuple[str, str]:
    if n_folds < MIN_TEST_WINDOWS:
        return ("INSUFFICIENT EVIDENCE",
                f"{n_folds} out-of-sample test window(s); the spec's minimum is {MIN_TEST_WINDOWS} (section 20.5).")
    better = [e for e, m in overall.items() if m.get("log_loss_vs_uniform_ci95") and m["log_loss_vs_uniform_ci95"][1] < 0
              and m.get("log_loss") is not None and m.get("log_loss_climatology") is not None
              and m["log_loss"] < m["log_loss_climatology"]]
    if not better:
        return ("NO DEMONSTRATED SKILL", "Enough windows, but no horizon beats both the uniform and base-rate baselines "
                                         "with a 95% interval clear of zero.")
    return ("EVIDENCE OF SKILL (paper research)", f"{', '.join(better)} beat the baselines out of sample. "
            "Not promoted: promotion needs your approval and paper forward validation (sections 57.3-57.4).")


# ---------------------------------------------------------------- run with manifest
def run_walk_forward(und: str, days: list[Day], out_dir: Path | None, **cfg: Any) -> dict[str, Any]:
    prog_path = out_dir / "progress.json" if out_dir else None

    def progress(note: str, done: int, total: int) -> None:
        if prog_path:
            try:
                prog_path.write_text(json.dumps({"note": note, "done": done, "total": total}), encoding="utf-8")
            except OSError:
                pass

    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    res = walk_forward(und, days, progress=progress, **cfg)
    progress("finished", 1, 1)
    body = json.dumps(res, sort_keys=True, separators=(",", ":"), default=str)
    res_wo_time = {k: v for k, v in res.items() if k != "seconds"}
    manifest = {
        "replay_id": hashlib.sha256((und + _checksum(days) + json.dumps(res["config"], sort_keys=True)).encode()).hexdigest()[:16],
        "replay_version": REPLAY_VERSION, "model_version": V.MODEL_VERSION, "underlying": und,
        "dataset": {"source": "DhanHQ index 1-minute history (rolling file)", "days": len(days),
                    "first": res["first_day"], "last": res["last_day"], "checksum_sha256": _checksum(days)},
        "config": res["config"], "horizons": ["OPEN", "1M", "5M", "15M"], "random_seed": 7,
        "environment": {"python": sys.version.split()[0], "platform": _platform.platform()},
        "started": started, "seconds": res["seconds"], "status": "COMPLETE",
        "output_checksum_sha256": hashlib.sha256(json.dumps(res_wo_time, sort_keys=True, default=str).encode()).hexdigest(),
        "limitations": [
            "Index bars are treated as available at their end time; DhanHQ history has no separate availability timestamp.",
            "Regime is not replayed here (index-only replay), so regime-specific results come from full backtests.",
            "Only the empirical baseline model exists so far; candidates differ only in training-window length.",
        ],
        "decision_use": False,
    }
    res["manifest"] = manifest
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        (out_dir / "results.json").write_text(body, encoding="utf-8")
    return res


def run_from_csv(und: str, csv_path: str, out_dir: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Entry point for a separate process (keeps the app responsive while a long replay runs)."""
    days = V.history_from_csv(Path(csv_path))
    try:
        return run_walk_forward(und, days, Path(out_dir), **cfg)
    except Exception as e:  # noqa: BLE001
        err = {"status": "FAILED", "error": f"{type(e).__name__}: {e}"}
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "manifest.json").write_text(json.dumps(err), encoding="utf-8")
        return err
