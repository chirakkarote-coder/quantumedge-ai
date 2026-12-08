"""Paper-only automation workflows: "when this happens, do that", with a run history.

Triggers: an alert rule becoming TRIGGERED, or a time of day (IST, Monday to Friday).
Actions: NOTIFY (a line in the run history and the app log) or BACKTEST LATEST (start a
paper backtest of the newest recorded session). There is no action that places, changes
or cancels an order, and none can be added from the app. Workflows start disabled.
Saved to <data>/user_workflows.json.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("qe.automation")
IST = timezone(timedelta(hours=5, minutes=30))
ACTIONS = {"NOTIFY": "Add a line to the run history and the app log",
           "BACKTEST_LATEST": "Start a paper backtest of the newest recorded session"}
MAX_WORKFLOWS = 20
TIME_WINDOW_MIN = 10           # a time trigger fires once, within 10 minutes after its time
_NAME = re.compile(r"^[\w .,:/()%+-]{1,60}$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "user_workflows.json"


def load(data_dir: Path) -> list[dict[str, Any]]:
    try:
        return json.loads(_path(data_dir).read_text(encoding="utf-8")).get("workflows", [])
    except (OSError, ValueError, AttributeError):
        return []


def save(data_dir: Path, items: list[dict[str, Any]], rule_ids: set[str]) -> list[dict[str, Any]]:
    if len(items) > MAX_WORKFLOWS:
        raise ValueError(f"At most {MAX_WORKFLOWS} workflows.")
    clean = []
    for w in items:
        name = str(w.get("name", "")).strip()
        if not _NAME.match(name):
            raise ValueError("Each workflow needs a short name (letters, digits and basic punctuation).")
        trig = w.get("trigger") or {}
        if trig.get("type") == "rule":
            if str(trig.get("rule_id")) not in rule_ids:
                raise ValueError(f"'{name}': pick one of your saved alert rules.")
            trig = {"type": "rule", "rule_id": str(trig["rule_id"])}
        elif trig.get("type") == "time":
            if not _HHMM.match(str(trig.get("at", ""))):
                raise ValueError(f"'{name}': the time must be HH:MM (24-hour, IST).")
            trig = {"type": "time", "at": str(trig["at"])}
        else:
            raise ValueError(f"'{name}': the trigger must be an alert rule or a time of day.")
        if w.get("action") not in ACTIONS:
            raise ValueError(f"'{name}': unknown action.")
        clean.append({"id": str(w.get("id") or uuid.uuid4().hex[:8])[:16], "name": name, "trigger": trig,
                      "action": w["action"], "enabled": bool(w.get("enabled", False))})
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"workflows": clean}, indent=1), encoding="utf-8")
    return clean


class Automation:
    def __init__(self, data_dir: Path, rule_states: Callable[[], dict[str, str]],
                 latest_session: Callable[[], str | None], start_backtest: Callable[[str], str],
                 clock: Callable[[], float] = time.time, interval_s: float = 15.0) -> None:
        self.data_dir = data_dir
        self.rule_states = rule_states
        self.latest_session = latest_session
        self.start_backtest = start_backtest
        self.clock = clock
        self.interval_s = interval_s
        self.runs: deque[dict[str, Any]] = deque(maxlen=300)
        self.last_state: dict[str, str] = {}
        self.fired_on: dict[str, str] = {}
        self.last_check: float | None = None
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.lock = threading.Lock()

    def tick(self) -> list[dict[str, Any]]:
        now = self.clock()
        ist = datetime.fromtimestamp(now, IST)
        fired = []
        wfs = load(self.data_dir)
        states: dict[str, str] | None = None
        for w in wfs:
            t = w["trigger"]
            if t["type"] == "rule":
                if states is None:
                    states = self.rule_states()
                cur = states.get(t["rule_id"], "MISSING")
                prev = self.last_state.get(w["id"])
                self.last_state[w["id"]] = cur
                # fire on the change into TRIGGERED, never on the first look (avoids firing on app start)
                hit = w["enabled"] and cur == "TRIGGERED" and prev is not None and prev != "TRIGGERED"
                why = f"rule {t['rule_id']} became TRIGGERED"
            else:
                hh, mm = map(int, t["at"].split(":"))
                at = ist.replace(hour=hh, minute=mm, second=0, microsecond=0)
                day = ist.date().isoformat()
                hit = (w["enabled"] and ist.weekday() < 5 and at <= ist < at + timedelta(minutes=TIME_WINDOW_MIN)
                       and self.fired_on.get(w["id"]) != day)
                why = f"time {t['at']} IST"
                if hit:
                    self.fired_on[w["id"]] = day
            if hit:
                fired.append(self._run(w, why, now))
        with self.lock:
            self.last_check = now
        return fired

    def _run(self, w: dict[str, Any], why: str, now: float) -> dict[str, Any]:
        rec = {"ts": int(now * 1000), "workflow": w["name"], "workflow_id": w["id"], "trigger": why,
               "action": w["action"], "ok": True, "result": ""}
        try:
            if w["action"] == "NOTIFY":
                rec["result"] = "Notified"
            else:
                s = self.latest_session()
                if not s:
                    rec.update(ok=False, result="No recorded session found")
                else:
                    rec["result"] = f"Backtest {self.start_backtest(s)} started on {s}"
        except Exception as e:  # noqa: BLE001
            rec.update(ok=False, result=f"{type(e).__name__}: {e}"[:300])
        log.info("Automation '%s' (%s): %s", w["name"], why, rec["result"])
        with self.lock:
            self.runs.appendleft(rec)
        return rec

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.tick()
                self.last_error = None
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"[:300]
                log.warning("Automation check failed: %s", self.last_error)

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="automation", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict[str, Any]:
        with self.lock:
            return {"running": bool(self._thread and self._thread.is_alive()), "interval_s": self.interval_s,
                    "last_check": int(self.last_check * 1000) if self.last_check else None,
                    "last_error": self.last_error, "runs": list(self.runs)}
