"""Backtest jobs: replay recorded sessions (or simulated days) through the full paper pipeline."""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable

from ..config import get_config
from ..p01_acquisition.recorder_source import iter_session, load_manifest, load_universe
from ..p10_reconciliation.reconcile import analytics
from ..pipeline import Platform
from .strategy_study import StrategyStudy, aggregate as study_aggregate
from ..sim.synthetic import SCRIPTS, SimSession

FORWARD_MIN = 30
MIN_SAMPLE = 30
MAX_JOBS = 20


def _forward_return(closes: list[tuple[int, float]], t: int, minutes: int) -> float | None:
    """Index return from the 1-minute close at or before t to the close `minutes` later."""
    if not closes:
        return None
    import bisect
    ts = [x[0] for x in closes]
    i = bisect.bisect_right(ts, t) - 1
    j = bisect.bisect_right(ts, t + minutes * 60_000) - 1
    if i < 0 or j <= i or ts[j] < t + (minutes - 1) * 60_000:
        return None
    return closes[j][1] / closes[i][1] - 1


def signal_validation(p: Platform, minutes: int = FORWARD_MIN) -> dict[str, Any]:
    """Did the regime's direction (sign of D) match the index move over the next N minutes?"""
    rows = []
    for u in p.underlyings:
        s = p.candles.get(f"NSE_IDX_{u}", 1)
        closes = [(b.start_ms + 60_000, b.close) for b in (s.closed if s else [])]
        for h in p.regime.history.get(u, []):
            d = h.get("D")
            if not d or not h.get("code"):
                continue
            fr = _forward_return(closes, h["ts_ms"], minutes)
            if fr is None:
                continue
            rows.append({"underlying": u, "code": h["code"], "D": d, "fwd": fr, "hit": (fr > 0) == (d > 0) and fr != 0})
    return summarise_hits(rows, minutes)


def summarise_hits(rows: list[dict], minutes: int) -> dict[str, Any]:
    by_code: dict[int, list[dict]] = defaultdict(list)
    for r in rows:
        by_code[r["code"]].append(r)

    def st(rs: list[dict]) -> dict[str, Any]:
        n = len(rs)
        return {"n": n, "hit_rate": round(sum(r["hit"] for r in rs) / n, 3) if n else None,
                "avg_fwd_bps": round(sum(r["fwd"] for r in rs) / n * 1e4, 1) if n else None,
                "sample": "OK" if n >= MIN_SAMPLE else "INSUFFICIENT_SAMPLE"}

    return {"horizon_min": minutes, "overall": st(rows),
            "by_regime": {f"REG{c:02d}": st(v) for c, v in sorted(by_code.items())},
            "method": (f"For every regime evaluation with a direction (D not 0), a hit is when the index moved the same "
                       f"way over the next {minutes} minutes. 50% is a coin toss; cells under {MIN_SAMPLE} are not evidence.")}


def mistakes(trades: list[dict]) -> dict[str, Any]:
    closed = [t for t in trades if t.get("status") == "CLOSED" and t.get("net_pnl") is not None]
    losers = [t for t in closed if t["net_pnl"] <= 0]
    by_exit: dict[str, list[float]] = defaultdict(list)
    for t in losers:
        by_exit[t.get("exit_reason") or "UNKNOWN"].append(t["net_pnl"])
    gave_back = [t for t in losers if (t.get("mfe") or 0) > 0 and (t.get("mfe") or 0) >= abs(t["net_pnl"])]
    cost_killed = [t for t in losers if (t.get("gross_pnl") or 0) > 0]
    return {"closed": len(closed), "losers": len(losers),
            "by_exit_reason": {k: {"n": len(v), "total": round(sum(v), 2)} for k, v in sorted(by_exit.items(), key=lambda x: sum(x[1]))},
            "gave_back_open_profit": len(gave_back), "profitable_before_costs": len(cost_killed),
            "patterns": [p for p in (
                f"{len(gave_back)} losing trade(s) were in profit at some point (MFE ≥ the final loss): exits may be late." if gave_back else None,
                f"{len(cost_killed)} trade(s) made money before costs and lost after them: costs are decisive." if cost_killed else None,
            ) if p],
            "sample": "OK" if len(closed) >= MIN_SAMPLE else "INSUFFICIENT_SAMPLE"}


def _run_one(cfg, label: str, universe, d: date, events: Iterable, seed: str, allow_synthetic: bool,
             stop: Callable[[], bool], allow_modelled: bool = False) -> dict[str, Any]:
    p = Platform(cfg, universe, d, deterministic_seed=seed, allow_synthetic=allow_synthetic, allow_modelled=allow_modelled)
    p.study = StrategyStudy(p.cfg, p.strategy, d.isoformat())
    n = 0
    for ts, kind, item in events:
        if stop():
            break
        if kind == "universe":
            for k, v in item.items():
                p.universe.setdefault(k, v)
            continue
        p.step(ts, kind, item)
        n += 1
    p.end_of_session()
    trades = p.trade_records()
    return {"label": label, "date": d.isoformat(), "events": n, "trades": trades, "no_trades": p.no_trades,
            "analytics": analytics(trades, p.no_trades), "signals": signal_validation(p), "mistakes": mistakes(trades),
            "oracle": p.oracle.tracker.summary(), "provenance": sorted(p.provenance_seen),
            "study": p.study.result(p.scalping, p.regime.history)}


def _run_task(kind: str, a: str, b: Any, stop: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """One backtest day (module-level so a separate process can run it)."""
    cfg = get_config()
    if kind == "session":
        sdir = Path(a)
        s = b
        man = load_manifest(sdir)
        d = date.fromisoformat(man.get("trading_date") or s[:10])
        hist = man.get("source") == "DHANHQ_HISTORY"
        return _run_one(cfg, (f"DhanHQ history {s} (1-minute candles, modelled bid/ask)" if hist else f"Recorded {s}")
                        + (" (simulated)" if man.get("simulated") else ""),
                        load_universe(sdir), d, iter_session(sdir), f"bt/{s}",
                        bool(man.get("simulated")), stop, allow_modelled=bool(man.get("modelled_spreads")))
    seed = int(b)
    d = date.today()
    sim = SimSession(d, seed=seed, script=a)
    return _run_one(cfg, f"Simulated {a} seed {seed} (SYNTHETIC)", sim.universe, d, sim.events(),
                    f"bt/sim/{a}/{seed}", True, stop)


class BacktestJobs:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.jobs: dict[str, dict[str, Any]] = {}
        self.lock = threading.Lock()
        self._load()

    # Finished backtests are kept on disk (data/research/backtests) so the Research Lab still has them after a
    # restart or a new build (7 Dec 2026: Research Lab showed N/A because no backtest survived a restart).
    def _dir(self) -> Path:
        return Path(self.data_dir) / "research" / "backtests"

    def _save(self, job: dict) -> None:
        import json
        try:
            self._dir().mkdir(parents=True, exist_ok=True)
            keep = {k: v for k, v in job.items() if not k.startswith("_")}
            (self._dir() / f"{job['id']}.json").write_text(json.dumps(keep, default=str), encoding="utf-8")
            olds = sorted(self._dir().glob("*.json"), key=lambda f: f.stat().st_mtime)[:-MAX_JOBS]
            for f in olds:
                f.unlink(missing_ok=True)
        except OSError:
            pass

    def _load(self) -> None:
        import json
        try:
            files = sorted(self._dir().glob("*.json"), key=lambda f: f.stat().st_mtime)[-MAX_JOBS:]
        except OSError:
            return
        for f in files:
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
                j["_stop"] = False
                self.jobs[j["id"]] = j
            except (OSError, ValueError, KeyError):
                continue

    def running(self) -> dict[str, Any] | None:
        return next((j for j in self.jobs.values() if j.get("state") == "RUNNING"), None)

    def start(self, sessions: list[str], sims: list[dict], auto: bool = False) -> dict[str, Any]:
        root = self.data_dir / "sessions"
        for s in sessions:
            if "/" in s or "\\" in s or ".." in s or not (root / s).is_dir():
                raise ValueError(f"session not found: {s}")
        for sm in sims:
            if sm.get("script") not in SCRIPTS:
                raise ValueError(f"unknown script {sm.get('script')}; choose from {sorted(SCRIPTS)}")
        if not sessions and not sims:
            raise ValueError("pick at least one recorded session or simulated day")
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "state": "RUNNING", "started": time.time(), "sessions": sessions, "sims": sims,
               "done": 0, "total": len(sessions) + len(sims), "runs": [], "error": None, "_stop": False, "auto": auto}
        with self.lock:
            self.jobs[jid] = job
            for old in sorted(self.jobs, key=lambda k: self.jobs[k]["started"])[:-MAX_JOBS]:
                self.jobs.pop(old, None)
        threading.Thread(target=self._work, args=(job,), daemon=True, name=f"backtest-{jid}").start()
        return self.public(job)

    def _work(self, job: dict) -> None:
        # Each day runs in a separate process (QE_BACKTEST_PROCESS=0 runs it in this thread): a backtest is
        # CPU-bound Python, and in-process it starved the app's own requests on Manoj's PC (4 Dec 2026).
        pool = None
        if os.environ.get("QE_BACKTEST_PROCESS", "1").strip() != "0":
            try:
                from concurrent.futures import ProcessPoolExecutor
                import multiprocessing as _mp
                pool = ProcessPoolExecutor(max_workers=1, mp_context=_mp.get_context("spawn"))
            except Exception:  # noqa: BLE001
                pool = None
        stop = lambda: job["_stop"]  # noqa: E731
        try:
            tasks = [("session", str(self.data_dir / "sessions" / s), s) for s in job["sessions"]] + \
                    [("sim", sm["script"], int(sm.get("seed", 7))) for sm in job["sims"]]
            for t in tasks:
                if stop():
                    break
                if pool is not None:
                    fut = pool.submit(_run_task, *t)
                    while not fut.done():
                        if stop():
                            fut.cancel()
                            break
                        time.sleep(0.5)
                    if not fut.done() or fut.cancelled():
                        break
                    try:
                        job["runs"].append(fut.result())
                    except Exception as e:  # noqa: BLE001  a broken worker process: fall back to this thread
                        from concurrent.futures.process import BrokenProcessPool
                        if not isinstance(e, BrokenProcessPool):
                            raise
                        pool.shutdown(wait=False, cancel_futures=True)
                        pool = None
                        job.setdefault("notes", []).append("separate process unavailable; ran in the app process")
                        job["runs"].append(_run_task(*t, stop=stop))
                else:
                    job["runs"].append(_run_task(*t, stop=stop))
                job["done"] += 1
            job["state"] = "STOPPED" if job["_stop"] else "FINISHED"
        except Exception as e:  # noqa: BLE001
            job.update(state="FAILED", error=f"{type(e).__name__}: {e}")
        finally:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
        job["finished"] = time.time()
        if job["state"] == "FINISHED":
            self._save(job)

    def stop(self, jid: str) -> None:
        if jid in self.jobs:
            self.jobs[jid]["_stop"] = True

    def public(self, job: dict, full: bool = False) -> dict[str, Any]:
        runs = job["runs"]
        all_trades = [t for r in runs for t in r["trades"]]
        all_nt = [x for r in runs for x in r["no_trades"]]
        out = {k: v for k, v in job.items() if not k.startswith("_") and k != "runs"}
        out["summary"] = {
            "analytics": analytics(all_trades, all_nt), "mistakes": mistakes(all_trades),
            "signals": _merge_signals([r["signals"] for r in runs]),
            "synthetic_runs": sum(1 for r in runs if "SYNTHETIC" in r["provenance"]),
            "strategy_study": study_aggregate([r.get("study") for r in runs]),
        } if runs else None
        out["runs"] = [{k: v for k, v in r.items() if full or k not in ("trades", "no_trades", "study")} for r in runs]
        out["decision_use"] = False
        out["note"] = ("Results from SYNTHETIC days test the machinery only and are not evidence of an edge."
                       if any("SYNTHETIC" in r["provenance"] for r in runs) else
                       "Includes DhanHQ history days: real 1-minute prices with MODELLED bid/ask, so fills and costs are estimates. "
                       "Treat results as indicative; under 30 closed trades is not evidence of an edge."
                       if any("ESTIMATED" in r["provenance"] for r in runs) else
                       "Paper fills on recorded quotes; one session is not evidence of an edge.")
        return out

    def get(self, jid: str, full: bool = False) -> dict[str, Any] | None:
        j = self.jobs.get(jid)
        return self.public(j, full) if j else None

    def list(self) -> list[dict[str, Any]]:
        return [{"id": j["id"], "state": j["state"], "started": j["started"], "done": j["done"], "total": j["total"],
                 "auto": bool(j.get("auto"))}
                for j in sorted(self.jobs.values(), key=lambda j: -j["started"])]

    def trades(self) -> list[dict]:
        out = []
        for j in self.jobs.values():
            for r in j["runs"]:
                for t in r["trades"]:
                    out.append({**t, "source": f"Backtest {j['id']} · {r['label']}"})
        return out


def _merge_signals(sigs: list[dict]) -> dict[str, Any]:
    # rebuild from per-regime cells (weighted by n)
    cells: dict[str, list[tuple[int, float, float]]] = defaultdict(list)
    for s in sigs:
        for k, v in s["by_regime"].items():
            if v["n"]:
                cells[k].append((v["n"], v["hit_rate"], v["avg_fwd_bps"]))

    def comb(xs: list[tuple[int, float, float]]) -> dict[str, Any]:
        n = sum(x[0] for x in xs)
        return {"n": n, "hit_rate": round(sum(x[0] * x[1] for x in xs) / n, 3) if n else None,
                "avg_fwd_bps": round(sum(x[0] * x[2] for x in xs) / n, 1) if n else None,
                "sample": "OK" if n >= MIN_SAMPLE else "INSUFFICIENT_SAMPLE"}

    allc = [x for v in cells.values() for x in v]
    return {"horizon_min": FORWARD_MIN, "overall": comb(allc), "by_regime": {k: comb(v) for k, v in sorted(cells.items())},
            "method": sigs[0]["method"] if sigs else ""}
