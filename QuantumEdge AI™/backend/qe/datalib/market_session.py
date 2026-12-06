"""Market session intelligence (QEA-MSH-001 modules A, B, C, E, N and the session events of module F/G).

A logical component inside the existing app (spec 2.2): no new service, database or dependency. It reads
  config/nse_holidays.yaml     trading-holiday calendar (entered by hand from NSE circulars; 3.4)
  config/market_sessions.yaml  versioned segment schedules and global market hours
  data/market_session_verifications.json   who verified which schedule version, from which circular

and computes, per segment, the state from the calendar FIRST and the clock second (a holiday at 10:00 is
HOLIDAY, not REGULAR). Unknown calendar years give UNKNOWN. Schedule versions that are not verified are
flagged; where the unverified part alone decides the answer (for example 15:30-15:45 on F&O from 7 Dec),
the state is UNKNOWN.

Authority: none. This module never approves or rejects trades, changes risk, strategy or AI settings,
closes positions or touches the paper/live mode (spec 21.1). Its events are an audit record only.

Time zones: India uses a fixed UTC+05:30 (no daylight saving), identical to Asia/Kolkata. Other markets
use the IANA database through zoneinfo; where the PC has no time-zone database (Windows without the
tzdata package) those markets report UNKNOWN instead of guessing an offset (spec 16.3).
"""
from __future__ import annotations

import json
import copy
import threading
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any

import yaml

from . import market_hours as mh

IST = mh.IST
CFG = Path(__file__).resolve().parents[2] / "config" / "market_sessions.yaml"
STATES = ("HOLIDAY", "WEEKEND", "PREOPEN", "AUCTION", "REGULAR", "CLOSING_AUCTION", "CLOSING_SESSION",
          "POST_MARKET", "MUHURAT", "SPECIAL_SESSION", "SUSPENDED", "UNKNOWN", "CLOSED")
NAMES = {"NSE_EQUITY_CASH": "NSE equity (cash)", "NSE_EQUITY_DERIVATIVES": "NSE equity derivatives (F&O)",
         "NSE_CURRENCY_DERIVATIVES": "NSE currency derivatives", "MCX_COMMODITY": "MCX commodities"}


def tz_for(name: str) -> tzinfo | None:
    if name == "Asia/Kolkata":
        return IST
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError when the PC has no time-zone database
        return None


def _t(s: str | None) -> time | None:
    if not s:
        return None
    h, m = s.split(":")[:2]
    return time(int(h), int(m))


_YAML_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}


def _load_yaml(p: Path) -> dict:
    """Parsed YAML, re-read only when the file changes (modification time and size). One status call reads the
    same file about 20 times; parsing it each time took ~90 ms per call. Callers get a deep copy, as before."""
    try:
        st = p.stat()
        key, sig = str(p), (st.st_mtime_ns, st.st_size)
        hit = _YAML_CACHE.get(key)
        if hit is None or hit[0] != sig:
            hit = (sig, yaml.safe_load(p.read_text(encoding="utf-8")) or {})
            _YAML_CACHE[key] = hit
        return copy.deepcopy(hit[1])
    except (OSError, yaml.YAMLError):
        return {}


class MarketSession:
    def __init__(self, data_dir: Path | None = None, cfg: Path = CFG, holidays: Path = mh.HOLIDAY_FILE) -> None:
        self.cfg_path, self.hol_path = Path(cfg), Path(holidays)
        self.data_dir = Path(data_dir) if data_dir else None
        self.lock = threading.Lock()
        self.events_seen: set[str] = set()
        self._events_loaded = False

    # ------------------------------------------------------------------ configuration
    def config(self) -> dict:
        return _load_yaml(self.cfg_path)

    def holiday_cfg(self) -> dict:
        return _load_yaml(self.hol_path)

    def verifications(self) -> list[dict]:
        if not self.data_dir:
            return []
        p = self.data_dir / "market_session_verifications.json"
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("records", [])
        except (OSError, ValueError):
            return []

    def verify(self, segment: str, effective_from: str, circular: str, verified_by: str) -> dict:
        """A person read the exchange circular and confirms this schedule version (audit record, append only)."""
        if not self.data_dir:
            raise ValueError("no data folder")
        if segment not in (self.config().get("segments") or {}):
            raise ValueError(f"unknown segment {segment}")
        if not circular.strip():
            raise ValueError("the circular reference is required")
        p = self.data_dir / "market_session_verifications.json"
        recs = self.verifications()
        rec = {"segment": segment, "effective_from": str(effective_from), "circular": circular.strip()[:300],
               "verified_by": verified_by.strip()[:80] or "user", "verified_at": datetime.now(IST).isoformat(timespec="seconds"),
               "access_method": "MANUAL_REFERENCE"}
        recs.append(rec)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"records": recs}, indent=1), encoding="utf-8")
        return rec

    def version(self, segment: str, d: date) -> tuple[dict | None, dict | None]:
        """(version in force on d, the version before it); verification records applied."""
        seg = (self.config().get("segments") or {}).get(segment) or {}
        vs = sorted(seg.get("versions") or [], key=lambda v: str(v.get("effective_from")))
        cur = prev = None
        for v in vs:
            if str(v.get("effective_from")) <= d.isoformat():
                prev, cur = cur, dict(v)
        if cur:
            for r in self.verifications():
                if r["segment"] == segment and r["effective_from"] == str(cur.get("effective_from")):
                    cur.update(source_status="VERIFIED", circular=r["circular"], verified_on=r["verified_at"][:10],
                               verified_by=r["verified_by"])
        return cur, prev

    # ------------------------------------------------------------------ calendar (module A)
    def day(self, d: date) -> dict[str, Any]:
        hc = self.holiday_cfg()
        hol = {str(k): str(v) for k, v in (hc.get("holidays") or {}).items()}
        years = hc.get("years") or {}
        yrec = years.get(d.year) or years.get(str(d.year)) or {}
        verified = yrec.get("record_status") == "VERIFIED"
        clearing = {str(k): str(v) for k, v in (hc.get("clearing_holidays") or {}).items()}
        out = {"date": d.isoformat(), "calendar_status": "VERIFIED" if verified else "UNAVAILABLE",
               "calendar_source": yrec.get("source"), "clearing_allowed": (False if d.isoformat() in clearing else None),
               "holiday_name": None}
        if d.weekday() >= 5:
            out.update(trading_day=False, kind="WEEKEND")
        elif d.isoformat() in hol:
            out.update(trading_day=False, kind="HOLIDAY", holiday_name=hol[d.isoformat()])
        elif not verified:
            out.update(trading_day=None, kind="UNKNOWN")       # never inferred from the weekday alone
        else:
            out.update(trading_day=True, kind="TRADING")
        return out

    def next_holiday(self, d: date) -> dict | None:
        hol = {str(k): str(v) for k, v in (self.holiday_cfg().get("holidays") or {}).items()}
        nxt = sorted(k for k in hol if k > d.isoformat())
        if not nxt:
            return None
        k = nxt[0]
        return {"name": hol[k], "date": k, "days_remaining": (date.fromisoformat(k) - d).days}

    def special_sessions(self) -> list[dict]:
        hc = self.holiday_cfg()
        out = []
        for k, v in (hc.get("muhurat") or {}).items():
            out.append({"exchange": "NSE", "date": str(k), "session_type": "MUHURAT", "session_name": "Muhurat Trading",
                        "open_time": None, "close_time": None, "segments": [], "note": str(v),
                        "source": "NSE holiday circular (date only)", "verification_status": "PENDING",
                        "operational": False, "why": "Timings are notified separately and are not loaded, so the override is not active."})
        return out

    def calendar_view(self, start: date | None = None, end: date | None = None) -> dict:
        hc = self.holiday_cfg()
        start = start or datetime.now(IST).date().replace(day=1)
        end = end or start + timedelta(days=370)
        hol = {str(k): str(v) for k, v in (hc.get("holidays") or {}).items()}
        recs = []
        for k in sorted(hol):
            if start.isoformat() <= k <= end.isoformat():
                y = (hc.get("years") or {}).get(int(k[:4])) or {}
                recs.append({"calendar_id": f"NSE-{k}", "exchange": "NSE", "segment": y.get("segment", "Equity and equity derivatives"),
                             "trading_date": k, "holiday_type": "TRADING", "holiday_name": hol[k], "trading_allowed": False,
                             "clearing_allowed": None, "settlement_allowed": None, "special_session": False,
                             "source": y.get("source"), "access_method": y.get("access_method"),
                             "record_status": y.get("record_status", "UNAVAILABLE")})
        years = {str(k): v for k, v in (hc.get("years") or {}).items()}
        return {"calendar_version": hc.get("calendar_version"), "from": start.isoformat(), "to": end.isoformat(),
                "trading_holidays": recs, "clearing_holidays": {"status": "UNAVAILABLE",
                                                                "note": "Clearing/settlement holidays are not loaded; clearing status is UNKNOWN, never assumed."},
                "special_sessions": self.special_sessions(), "years": years, "changes": hc.get("changes") or [],
                "rule": "Entered by hand from NSE circulars (automated NSE collection is not authorised, QEA-MSH-001 3.4)."}

    # ------------------------------------------------------------------ status (modules B and C)
    def _next_open(self, segment: str, after: datetime) -> datetime | None:
        d = after.date()
        for i in range(0, 15):
            dd = d + timedelta(days=i)
            info = self.day(dd)
            if info["trading_day"] is None:
                return None                     # calendar unknown: no countdown to a guessed session
            if not info["trading_day"]:
                continue
            v, _ = self.version(segment, dd)
            if not v:
                return None
            first = (v.get("preopen_order_entry") or v.get("regular"))[0]
            at = datetime.combine(dd, _t(first), IST)
            if at > after:
                return at
        return None

    def status(self, segment: str = "NSE_EQUITY_DERIVATIVES", now: datetime | None = None,
               expiry_today: bool | None = None) -> dict[str, Any]:
        n = (now or datetime.now(IST)).astimezone(IST)
        d, t = n.date(), n.time()
        info = self.day(d)
        v, prev = self.version(segment, d)
        base = {"exchange": "NSE" if segment.startswith("NSE") else segment.split("_")[0], "segment": segment,
                "segment_name": NAMES.get(segment, segment), "timezone": "Asia/Kolkata",
                "current_time": n.isoformat(timespec="seconds"), "is_trading_day": info["trading_day"],
                "calendar_status": info["calendar_status"], "holiday_name": info["holiday_name"],
                "session_schedule_status": (v or {}).get("source_status", "UNAVAILABLE"),
                "schedule_source": (v or {}).get("source"), "schedule_effective_from": str((v or {}).get("effective_from")),
                "next_holiday": self.next_holiday(d), "decision_use": False,
                "data_provenance": "OFFICIAL_CALENDAR (manual reference)" if info["calendar_status"] == "VERIFIED" else "UNAVAILABLE",
                "open_time": None, "close_time": None, "time_to_close_seconds": None, "time_to_open_seconds": None,
                "next_session_open": None}

        def done(state: str, name: str, **kw: Any) -> dict:
            out = {**base, "status": state, "session_name": name, **kw}
            if out["time_to_open_seconds"] is None and state not in ("REGULAR", "CLOSING_SESSION", "CLOSING_AUCTION"):
                nx = self._next_open(segment, n)
                if nx:
                    out["next_session_open"] = nx.isoformat(timespec="minutes")
                    out["time_to_open_seconds"] = int((nx - n).total_seconds())
            out["display"] = _display(out)
            return out

        if info["kind"] == "WEEKEND":
            return done("WEEKEND", "Weekend")
        if info["kind"] == "HOLIDAY":
            return done("HOLIDAY", f"NSE holiday: {info['holiday_name']}")
        if info["kind"] == "UNKNOWN":
            return done("UNKNOWN", f"No verified NSE holiday calendar for {d.year}")
        if not v or not v.get("regular") or not v["regular"][0]:
            return done("UNKNOWN", "No session schedule configured for this segment")
        r0, r1 = _t(v["regular"][0]), _t(v["regular"][1])
        close = r1
        if segment == "NSE_EQUITY_DERIVATIVES" and expiry_today and v.get("expiring_index_close"):
            close = _t(v["expiring_index_close"])     # expiring index contracts stop earlier on expiry day
        base.update(open_time=v["regular"][0], close_time=close.strftime("%H:%M") if close else None,
                    expiring_index_close=v.get("expiring_index_close"))
        for key, state, name in (("preopen_order_entry", "PREOPEN", "Pre-open order entry"),
                                 ("preopen_matching", "AUCTION", "Pre-open matching and confirmation"),
                                 ("preopen_buffer", "PREOPEN", "Pre-open buffer")):
            w = v.get(key)
            if w and _t(w[0]) <= t < _t(w[1]):
                return done(state, name, time_to_open_seconds=int((datetime.combine(d, r0, IST) - n).total_seconds()))
        if close is None:
            if t >= r0:
                return done("UNKNOWN", "Closing time not configured for this segment")
        elif r0 <= t < close:
            pend = v.get("source_status") != "VERIFIED"
            prev_close = _t((prev or {}).get("regular", [None, None])[1]) if prev else None
            if pend and prev_close and prev_close < close and t >= prev_close and not expiry_today:
                return done("UNKNOWN", f"Extended session after {prev_close:%H:%M} (schedule from "
                            f"{v.get('effective_from')} not verified)",
                            time_to_close_seconds=int((datetime.combine(d, close, IST) - n).total_seconds()))
            return done("REGULAR", "Regular trading",
                        time_to_close_seconds=int((datetime.combine(d, close, IST) - n).total_seconds()))
        if t < r0:
            return done("CLOSED", "Before pre-open")
        if v.get("closing_session") is None and segment == "NSE_EQUITY_CASH" and t < time(16, 0):
            return done("POST_MARKET", "Regular session ended (closing auction schedule not verified)")
        return done("POST_MARKET", "Trading session ended")

    def status_all(self, now: datetime | None = None, expiry_today: bool | None = None) -> dict:
        segs = list((self.config().get("segments") or {}).keys())
        return {"segments": [self.status(s, now, expiry_today if s == "NSE_EQUITY_DERIVATIVES" else None) for s in segs],
                "decision_use": False}

    # ------------------------------------------------------------------ global clocks (module N)
    def global_status(self, now: datetime | None = None) -> dict:
        n = now or datetime.now(timezone.utc)
        out = []
        for m in self.config().get("global_markets") or []:
            if m.get("nse"):
                s = self.status("NSE_EQUITY_CASH", n)
                out.append({"code": m["code"], "market": m["market"], "city": m["city"], "timezone": m["timezone"],
                            "local_time": n.astimezone(IST).strftime("%H:%M"), "status": s["status"],
                            "session_name": s["session_name"], "dst": False, "utc_offset_min": 330,
                            "next_open": s.get("next_session_open"), "time_to_close_seconds": s.get("time_to_close_seconds"),
                            "time_to_open_seconds": s.get("time_to_open_seconds"), "holiday": s.get("holiday_name"),
                            "schedule_status": s["session_schedule_status"], "calendar_status": s["calendar_status"],
                            "source": "NSE schedule (config/market_sessions.yaml) and NSE holiday calendar"})
                continue
            z = tz_for(m["timezone"])
            row = {"code": m["code"], "market": m["market"], "city": m["city"], "timezone": m["timezone"],
                   "schedule_status": "PENDING_VERIFICATION", "calendar_status": "UNAVAILABLE (local holidays not loaded)",
                   "source": "Regular exchange hours in config/market_sessions.yaml", "note": m.get("note")}
            if z is None:
                out.append({**row, "status": "UNKNOWN", "local_time": None,
                            "session_name": "No time-zone database on this PC (install tzdata)"})
                continue
            loc = n.astimezone(z)
            row.update(local_time=loc.strftime("%H:%M"), dst=bool(loc.dst()), utc_offset_min=int(loc.utcoffset().total_seconds() // 60))
            row.update(_global_state(m, loc))
            out.append(row)
        out.sort(key=lambda r: -(r.get("utc_offset_min") if r.get("utc_offset_min") is not None else -10_000))
        return {"markets": out, "generated_at": n.astimezone(IST).isoformat(timespec="seconds"), "decision_use": False,
                "rule": "Ordered east to west by current UTC offset. Foreign holidays are not loaded; schedules are PENDING_VERIFICATION."}

    # ------------------------------------------------------------------ session events (modules F/G, 21)
    def _events_path(self) -> Path | None:
        return (self.data_dir / "market_session_events.jsonl") if self.data_dir else None

    def _load_events(self) -> None:
        if self._events_loaded:
            return
        self._events_loaded = True
        p = self._events_path()
        if p and p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                try:
                    self.events_seen.add(json.loads(line)["key"])
                except (ValueError, KeyError):
                    continue

    def tick(self, now: datetime | None = None) -> list[dict]:
        """Emit each operational event once per day and segment (restart-safe). Audit only: no authority."""
        n = (now or datetime.now(IST)).astimezone(IST)
        out = []
        with self.lock:
            self._load_events()
            for s in self.status_all(n)["segments"]:
                seg, st = s["segment"], s["status"]
                ev = {"HOLIDAY": "HOLIDAY_CONFIRMED", "PREOPEN": "PREOPEN_STARTED", "AUCTION": "PREOPEN_STARTED",
                      "REGULAR": "MARKET_OPENED", "POST_MARKET": "SEGMENT_CLOSED"}.get(st)
                if not ev or (ev == "HOLIDAY_CONFIRMED" and s["calendar_status"] != "VERIFIED"):
                    continue
                key = f"{n.date()}|{seg}|{ev}"
                if key in self.events_seen:
                    continue
                self.events_seen.add(key)
                rec = {"key": key, "event": ev, "segment": seg, "date": n.date().isoformat(),
                       "at": n.isoformat(timespec="seconds"), "schedule_status": s["session_schedule_status"],
                       "calendar_status": s["calendar_status"], "authority": "NONE (audit record only)"}
                out.append(rec)
                p = self._events_path()
                if p:
                    try:
                        p.parent.mkdir(parents=True, exist_ok=True)
                        with open(p, "a", encoding="utf-8") as f:
                            f.write(json.dumps(rec) + "\n")
                    except OSError:
                        pass
        return out

    def events(self, limit: int = 100) -> list[dict]:
        p = self._events_path()
        if not p or not p.exists():
            return []
        rows = []
        for line in p.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows


def _display(s: dict) -> str:
    st = s["status"]
    if st == "REGULAR":
        return "OPEN" if s["session_schedule_status"] == "VERIFIED" else "OPEN (schedule not verified)"
    return {"PREOPEN": "PREOPEN", "AUCTION": "AUCTION", "CLOSING_AUCTION": "CLOSING", "CLOSING_SESSION": "CLOSING",
            "POST_MARKET": "CLOSED", "CLOSED": "CLOSED", "WEEKEND": "CLOSED", "HOLIDAY": "HOLIDAY", "MUHURAT": "SPECIAL",
            "SPECIAL_SESSION": "SPECIAL", "SUSPENDED": "SUSPENDED"}.get(st, "UNKNOWN")


def _global_state(m: dict, loc: datetime) -> dict:
    wd, t = loc.weekday(), loc.time()
    mins = t.hour * 60 + t.minute
    hm = lambda s: int(s[:2]) * 60 + int(s[3:5])  # noqa: E731
    for a, b in m.get("sessions") or []:
        A, B = hm(a), hm(b)
        start_days = m.get("start_days") or [0, 1, 2, 3, 4]
        if B > A:
            if wd in start_days and A <= mins < B:
                return {"status": "REGULAR", "session_name": "Regular trading", "closes_local": b}
        else:   # overnight session: starts on a start day, ends the next morning
            if (wd in start_days and mins >= A) or (((wd - 1) % 7) in start_days and mins < B):
                return {"status": "REGULAR", "session_name": "Regular trading (overnight session)", "closes_local": b}
    if wd >= 5 and not m.get("start_days"):
        return {"status": "WEEKEND", "session_name": "Weekend"}
    pre = m.get("preopen")
    if pre and wd < 5 and hm(pre[0]) <= mins < hm(pre[1]):
        return {"status": "PREOPEN", "session_name": "Pre-open / pre-market"}
    post = m.get("post")
    if post and wd < 5 and hm(post[0]) <= mins < hm(post[1]):
        return {"status": "POST_MARKET", "session_name": "After hours"}
    ss = m.get("sessions") or []
    if len(ss) > 1 and wd < 5 and hm(ss[0][1]) <= mins < hm(ss[1][0]):
        return {"status": "CLOSED", "session_name": "Lunch break"}
    return {"status": "CLOSED", "session_name": "Closed"}
