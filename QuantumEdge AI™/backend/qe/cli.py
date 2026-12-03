"""Command line: run a replay over a recorded session or a synthetic day.

  python -m qe.cli replay <session_dir>        # a folder written by qe_recorder
  python -m qe.cli simulate --script mixed      # built-in synthetic session
  python -m qe.cli lock                         # verify the live-execution lock
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .config import get_config
from .p00_platform.mode import verify_live_lock
from .p01_acquisition.recorder_source import iter_session, load_manifest, load_universe
from .pipeline import Platform
from .sim.synthetic import SimSession


def summary(p: Platform) -> dict:
    a = p.analytics()
    return {"status": p.status()["platform"], "live_lock": p.lock.to_dict()["live_lock"],
            "evaluations": len(p.selections), "no_trade": len(p.no_trades),
            "trades": len(p.trades), "portfolio": a["portfolio"], "no_trade_reasons": a["no_trade"]["by_reason"],
            "decision_fingerprint": p.journal.fingerprint()[:16]}


def run_sim(script: str, day: str | None, seed: int, minutes: int) -> Platform:
    d = date.fromisoformat(day) if day else date(2026, 12, 3)
    sim = SimSession(d, seed=seed, script=script, minutes=minutes)
    p = Platform(get_config(), sim.universe, d, deterministic_seed=f"sim/{d}/{seed}/{script}",
                 allow_synthetic=True)
    p.run(sim.events())
    return p


def run_replay(session_dir: str) -> Platform:
    d = Path(session_dir)
    universe = load_universe(d)
    manifest = load_manifest(d)
    day = date.fromisoformat(manifest.get("trading_date") or d.name[:10])
    # A recorder session written by its simulator is replayed as SYNTHETIC.
    p = Platform(get_config(), universe, day, deterministic_seed=f"replay/{d.name}",
                 allow_synthetic=bool(manifest.get("simulated")))
    p.run(iter_session(d))
    return p


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qe")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("replay")
    r.add_argument("session_dir")
    s = sub.add_parser("simulate")
    s.add_argument("--script", default="mixed", choices=["mixed", "staircase", "trend_up", "trend_down", "sideways", "choppy"])
    s.add_argument("--date")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--minutes", type=int, default=375)
    sub.add_parser("lock")
    a = ap.parse_args(argv)
    if a.cmd == "lock":
        st = verify_live_lock(get_config())
        print(json.dumps(st.to_dict(), indent=2))
        return 0 if st.engaged else 2
    p = run_replay(a.session_dir) if a.cmd == "replay" else run_sim(a.script, a.date, a.seed, a.minutes)
    print(json.dumps(summary(p), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
