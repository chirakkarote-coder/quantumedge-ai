"""Command line entry point: ``qe-recorder <command>``."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from datetime import date, datetime, time as dtime
from pathlib import Path

from .packets import IST


def _master_path(data_dir: Path, d: date) -> Path:
    return data_dir / "master" / f"instruments_{d.isoformat()}.csv"


def cmd_fetch_master(args) -> int:
    from .config import Settings
    from .instruments import MasterError, download_master, parse_master

    s = Settings.from_env(require_credentials=False)
    p = _master_path(s.data_dir, datetime.now(IST).date())
    try:                               # option 5 always fetches a fresh copy; a failed fetch keeps the old file
        download_master(p)
    except MasterError as e:
        print(f"Instrument master: {e}", file=sys.stderr)
        return 1
    insts = parse_master(p.read_text(encoding="utf-8", errors="replace"))
    by = {}
    for i in insts:
        by.setdefault((i.underlying, i.kind), set()).add(i.expiry)
    print(f"Saved {p} ({len(insts)} NIFTY/BANKNIFTY contracts)")
    for (u, k), exps in sorted(by.items()):
        print(f"  {u:10s} {k:4s} expiries: {', '.join(sorted(exps)[:4])}{' ...' if len(exps) > 4 else ''}")
    return 0 if insts else 1


def cmd_record(args) -> int:
    from .config import Settings
    from .dq import write_report
    from .instruments import MasterError, load_master
    from .recorder import Recorder
    from .store import SessionStore

    s = Settings.from_env()
    today = datetime.now(IST).date()
    mp = _master_path(s.data_dir, today)
    try:
        master = load_master(mp)
    except MasterError as e:
        print(str(e), file=sys.stderr)
        return 2
    until = datetime.combine(today, dtime.fromisoformat(args.until), IST)
    if until <= datetime.now(IST):
        print(f"--until {args.until} IST is already past.", file=sys.stderr)
        return 2
    store = SessionStore(s.data_dir)
    rec = Recorder(s, master, store, today=today, record_chain=not args.no_chain, record_depth=not args.no_depth)
    print(f"Recording to {store.dir} until {until:%H:%M} IST. Ctrl+C stops early and still saves.")

    async def go():
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, task.cancel)
            except NotImplementedError:  # Windows
                pass
        try:
            await rec.run(until)
        except asyncio.CancelledError:
            pass

    try:
        asyncio.run(go())
    except KeyboardInterrupt:
        pass
    out = store.close()
    print(f"Saved session {out}: {store.counts}")
    if rec.feed.fatal_reason:
        print(f"Feed stopped: {rec.feed.fatal_reason}", file=sys.stderr)
    rep = write_report(out)
    print(f"DQ verdict {rep['verdict']}, coverage {rep['market_coverage']:.1%}. Report: {out / 'dq_report.md'}")
    return 0 if not rec.feed.fatal_reason else 3


def cmd_dq(args) -> int:
    from .config import Settings
    from .dq import load_rules, write_report

    rules = load_rules(Path(args.rules)) if args.rules else None
    if args.session:
        dirs = [Path(args.session)]
    else:
        root = Settings.from_env(require_credentials=False).data_dir / "sessions"
        dirs = sorted(p for p in root.iterdir() if p.is_dir()) if root.exists() else []
    if not dirs:
        print("No sessions found.")
        return 1
    worst = 0
    counted = 0
    for d in dirs:
        rep = write_report(d, rules)
        counted += rep["counts_toward_m1"]
        worst = max(worst, {"PASS": 0, "DEGRADED": 1, "FAIL": 2}[rep["verdict"]])
        fails = [c["id"] for c in rep["checks"] if c["status"] != "PASS"]
        print(f"{d.name:28s} {rep['verdict']:9s} coverage {rep['market_coverage']:6.1%}  "
              f"M1 {'yes' if rep['counts_toward_m1'] else 'no ':3s}  {' '.join(fails)}")
    if len(dirs) > 1 or not args.session:
        print(f"\nSessions counting toward the M1 gate: {counted} of 5 needed")
    return worst


def cmd_simulate(args) -> int:
    from .config import Settings
    from .dq import write_report
    from .simulate import FAULTS, generate_session

    faults = tuple(f for f in args.faults.split(",") if f) if args.faults else ()
    bad = set(faults) - set(FAULTS)
    if bad:
        print(f"Unknown faults {bad}; choose from {FAULTS}", file=sys.stderr)
        return 2
    root = Path(args.out) if args.out else Settings.from_env(require_credentials=False).data_dir / "simulated"
    d = generate_session(root, date.fromisoformat(args.date) if args.date else datetime.now(IST).date(),
                         step_s=args.step, faults=faults)
    rep = write_report(d)
    print(f"Simulated session {d}: verdict {rep['verdict']}")
    print((d / "dq_report.md").read_text())
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="qe-recorder", description="QuantumEdge AI M1: DhanHQ session recorder and DQ suite")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("fetch-master", help="download today's DhanHQ instrument master").set_defaults(fn=cmd_fetch_master)

    r = sub.add_parser("record", help="record a live session (feed, 20-level depth, option chains)")
    r.add_argument("--until", default="15:35", help="stop time, IST HH:MM (default 15:35)")
    r.add_argument("--no-chain", action="store_true", help="skip option chain snapshots")
    r.add_argument("--no-depth", action="store_true", help="skip the 20-level depth feed")
    r.set_defaults(fn=cmd_record)

    q = sub.add_parser("dq", help="run the data-quality suite on one session or all sessions")
    q.add_argument("session", nargs="?", help="session folder (default: every session under data/sessions)")
    q.add_argument("--rules", help="alternative dq_rules.toml")
    q.set_defaults(fn=cmd_dq)

    s = sub.add_parser("simulate", help="write a synthetic session for offline testing")
    s.add_argument("--date", help="trading date YYYY-MM-DD (default today)")
    s.add_argument("--step", type=float, default=5.0, help="seconds between synthetic ticks")
    s.add_argument("--faults", default="", help="comma list: crossed_quote,feed_gap,outlier,duplicate,off_grid,unknown_instrument")
    s.add_argument("--out", help="output root (default data/simulated)")
    s.set_defaults(fn=cmd_simulate)

    args = p.parse_args(argv)
    return args.fn(args)
