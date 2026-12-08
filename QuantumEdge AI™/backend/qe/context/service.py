"""Context data service: polls the approved free sources in a background thread
and keeps the latest values with their governance fields (QEA-UI-002 C4).

Isolation rule: nothing here is imported by the pipeline. Context data is only
served to the browser for display; it is never a decision input.
"""
from __future__ import annotations

import logging
import re
import threading
import urllib.parse
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from . import fetch as F
from . import correlation as C
from .sources import (CORR_BASE, CORR_DAYS, CORR_SYMBOLS, FRED_LICENCE, FRED_SERIES, INTERVALS_S, RSS_FEEDS, RSS_LICENCE, YAHOO_LICENCE,
                      YAHOO_SYMBOLS)

log = logging.getLogger("qe.context")
IST = timezone(timedelta(hours=5, minutes=30))
_GN_REMARK = "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
REMARK_QUERY = {"Central bank": "decision", "Inflation": "data", "Growth": "data"}
CALENDAR_FILE = Path(__file__).resolve().parents[2] / "config" / "economic_calendar.yaml"


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _hms(ms: int) -> str:
    from datetime import datetime, timedelta, timezone
    return datetime.fromtimestamp(ms / 1000, timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M:%S")


def _lag_text(ms: int) -> str:
    s = ms / 1000
    return f"{s:.0f} s" if s < 120 else f"{s / 60:.0f} min" if s < 7200 else f"{s / 3600:.1f} h"


def freshness(age_ms: int | None, expected_s: float, stated_delay_min: int | None = None) -> str:
    """FRESH within twice the polling interval (plus any stated provider delay), else STALE."""
    if age_ms is None:
        return "UNAVAILABLE"
    limit = 2 * expected_s * 1000 + (stated_delay_min or 0) * 60_000
    return "FRESH" if age_ms <= limit else "STALE"


REGION = {"Indian market": "India", "Policy": "India", "Global": "Global", "Commodities": "Global"}
REMARK_TTL_S = 900


def _nth_sunday(y: int, m: int, n: int) -> date:
    d = date(y, m, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def us_eastern_offset_h(d: date) -> int:
    """US Eastern UTC offset on day d (noon). The IANA time-zone database (zoneinfo) is used first
    (QEA-MSH-001 16.3); only where the PC has none (Windows without tzdata) the published US rule is used:
    daylight time from the 2nd Sunday of March to the 1st Sunday of November."""
    try:
        from zoneinfo import ZoneInfo
        off = datetime(d.year, d.month, d.day, 12, tzinfo=ZoneInfo("America/New_York")).utcoffset()
        return int(off.total_seconds() // 3600)
    except Exception:  # noqa: BLE001 - no time-zone database
        return -4 if _nth_sunday(d.year, 3, 2) <= d < _nth_sunday(d.year, 11, 1) else -5


def event_start_ms(day: str, hhmm: str | None, country: str | None) -> tuple[int, str]:
    """Start of an event in epoch ms. US times in the calendar are US Eastern (BLS/BEA convention)."""
    d = date.fromisoformat(day)
    if hhmm and country == "US":
        h, m = (int(x) for x in str(hhmm).split(":"))
        off = us_eastern_offset_h(d)
        dt = datetime(d.year, d.month, d.day, h, m, tzinfo=timezone(timedelta(hours=off)))
        ist = dt.astimezone(IST).strftime("%d %b %H:%M")
        return int(dt.timestamp() * 1000), f"{hhmm} US Eastern ({ist} IST)"
    if country == "US":
        dt = datetime(d.year, d.month, d.day, tzinfo=timezone(timedelta(hours=us_eastern_offset_h(d))))
        return int(dt.timestamp() * 1000), "time not published by the source; countdown to the start of that day in US Eastern time"
    dt = datetime(d.year, d.month, d.day, tzinfo=IST)
    return int(dt.timestamp() * 1000), "time not published by the source; countdown to the start of the day (IST)"


class ContextService:
    def __init__(self, env: Callable[[str], str | None], get: Callable[..., bytes] = F.http_get,
                 calendar_file: Path = CALENDAR_FILE, pause: Callable[[float], None] = time.sleep) -> None:
        self.env = env
        self.get = get
        self.calendar_file = calendar_file
        self.pause = pause
        self.lock = threading.Lock()
        self.markets: dict[str, dict[str, Any]] = {}
        self.yields: dict[str, dict[str, Any]] = {}
        self.headlines: list[dict[str, Any]] = []
        self.remarks: dict[str, dict[str, Any]] = {}       # calendar event key -> latest headlines after it
        self.status: dict[str, dict[str, Any]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.corr: dict[str, Any] = {}
        self._due = {"yahoo": 0.0, "fred": 0.0, "rss": 0.0, "remarks": 0.0, "corr": 0.0}

    # ---- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="context-feeds", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def refresh(self, which: str | None = None) -> None:
        for k in self._due:
            if which in (None, k):
                self._due[k] = 0.0

    def _loop(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            for k, fn in (("yahoo", self.poll_yahoo), ("fred", self.poll_fred), ("rss", self.poll_rss),
                          ("remarks", self.poll_remarks), ("corr", self.poll_corr)):
                if now >= self._due[k]:
                    self._due[k] = now + INTERVALS_S.get(k, REMARK_TTL_S)
                    try:
                        fn()
                    except Exception as e:   # one bad source never stops the others
                        log.warning("context source %s failed: %s", k, type(e).__name__)
            self._stop.wait(2.0)

    def _set_status(self, sid: str, ok: bool, detail: str = "", **kw: Any) -> None:
        s = self.status.setdefault(sid, {})
        s.update(kw)
        s["checked_ms"] = _now_ms()
        s["ok"] = ok
        s["detail"] = detail
        if ok:
            s["last_ok_ms"] = s["checked_ms"]

    # ---- sources -------------------------------------------------------------
    def poll_yahoo(self) -> None:
        for sym, label, group, delay in YAHOO_SYMBOLS:
            if self._stop.is_set():
                return
            sid = f"yahoo:{sym}"
            try:
                d = F.parse_yahoo_chart(self.get(F.yahoo_url(sym), accept="application/json"))
            except Exception as e:
                self._set_status(sid, False, str(e)[:120] if isinstance(e, F.FetchError) else type(e).__name__,
                                 source="Yahoo Finance", label=label)
                continue
            d.update(symbol=sym, label=label, group=group, stated_delay_min=delay, received_ms=_now_ms())
            with self.lock:
                self.markets[sym] = d
            self._set_status(sid, True, source="Yahoo Finance", label=label)
            self.pause(0.3)          # be gentle: about 22 requests a minute

    def poll_corr(self) -> None:
        """Daily closes for NIFTY 50 and each instrument, then the correlation of daily returns."""
        def daily(sym: str) -> dict[str, float]:
            return C.parse_daily(self.get(C.daily_url(sym), accept="application/json"))
        try:
            base = C.returns(daily(CORR_BASE[0]))
        except Exception as e:  # noqa: BLE001
            self._set_status("yahoo-daily:" + CORR_BASE[0], False, type(e).__name__, source="Yahoo Finance", label="NIFTY 50 daily")
            with self.lock:
                self.corr = {"error": f"NIFTY 50 daily closes unavailable ({type(e).__name__})", "checked_ms": _now_ms(), "rows": []}
            return
        rows = []
        for sym, label in CORR_SYMBOLS:
            if self._stop.is_set():
                return
            try:
                other = C.returns(daily(sym))
            except Exception as e:  # noqa: BLE001
                rows.append({"symbol": sym, "label": label, "status": "UNAVAILABLE", "reason": type(e).__name__})
                continue
            rows.append({"symbol": sym, "label": label, "status": "DERIVED",
                         "same_day": C.pair(base, other, CORR_DAYS, lead=False),
                         "lead": C.pair(base, other, CORR_DAYS, lead=True)})
            self.pause(0.3)
        with self.lock:
            self.corr = {"checked_ms": _now_ms(), "rows": rows, "error": None}
        self._set_status("yahoo-daily:corr", True, f"{len(rows)} instruments", source="Yahoo Finance", label="Daily closes")

    def corr_view(self) -> dict[str, Any]:
        with self.lock:
            c = dict(self.corr)
        return {**c, "base": CORR_BASE[1], "days": CORR_DAYS, "min_pairs": C.MIN_PAIRS, "decision_use": False,
                "method": ("Pearson correlation of daily log returns over the last %d trading days, both from Yahoo daily "
                           "closes. Same day: both returns on the same date. Lead: the other market's previous trading "
                           "day against NIFTY's day (US markets close after India). Co-movement, not cause." % CORR_DAYS),
                "buckets": "Strong positive >= 0.6, Positive >= 0.3, Neutral between -0.3 and 0.3, Negative <= -0.3, Strong negative <= -0.6",
                "licence": YAHOO_LICENCE}

    def poll_fred(self) -> None:
        key = (self.env("FRED_API_KEY") or "").strip()
        for series, label, group in FRED_SERIES:
            sid = f"fred:{series}"
            if not key:
                self._set_status(sid, False, "No FRED API key. Add a free key in Administration > Context Data Sources.",
                                 source="FRED", label=label)
                continue
            try:
                d = F.parse_fred(self.get(F.fred_url(series, key), accept="application/json"))
            except Exception as e:
                msg = str(e) if isinstance(e, F.FetchError) else type(e).__name__
                self._set_status(sid, False, msg.replace(key, "[KEY]")[:120], source="FRED", label=label)
                continue
            d.update(series=series, label=label, group=group, received_ms=_now_ms())
            with self.lock:
                self.yields[series] = d
            self._set_status(sid, True, source="FRED", label=label)

    def poll_rss(self) -> None:
        items: list[dict[str, Any]] = []
        for fid, label, url, topic in RSS_FEEDS:
            if self._stop.is_set():
                return
            sid = f"rss:{fid}"
            try:
                got = F.parse_rss(self.get(url, accept="application/rss+xml, application/xml, text/xml"), fid, label, topic)
            except Exception as e:
                self._set_status(sid, False, str(e)[:120] if isinstance(e, F.FetchError) else type(e).__name__,
                                 source=label, label=label)
                continue
            now = _now_ms()
            for it in got:
                it["received_ms"] = now
            items += got
            self._set_status(sid, True, f"{len(got)} headlines", source=label, label=label)
        if items or not self.headlines:
            with self.lock:
                self.headlines = F.dedupe_headlines(items)[:200]

    def poll_remarks(self, today: date | None = None) -> None:
        """For calendar events that have started (today or the last 3 days), the latest news
        headlines that mention them, as remarks. Headlines are reports, not the official result."""
        today = today or datetime.now(IST).date()
        for ev in self.calendar_view(today, with_remarks=False).get("events", []):
            if ev["status"] == "UPCOMING" or self._stop.is_set():
                continue
            key = f'{ev["date"]}|{ev["country"]}|{ev["event"]}'
            q = REMARK_QUERY.get(ev.get("category") or "", "") + " " + re.sub(r"\(.*?\)", "", ev["event"])
            q = " ".join(q.split()) + {"IN": " India", "US": " US", "EA": " euro area"}.get(ev.get("country") or "", "")
            url = _GN_REMARK + urllib.parse.quote_plus(q)
            try:
                got = F.parse_rss(self.get(url, accept="application/rss+xml, application/xml"), "gn_remark", "Google News", "Remark")
            except Exception as e:  # noqa: BLE001
                self.remarks[key] = {"ok": False, "detail": type(e).__name__, "checked_ms": _now_ms(), "items": []}
                continue
            start = int(datetime.fromisoformat(ev["date"]).replace(tzinfo=IST).timestamp() * 1000)
            items = sorted((h for h in got if (h.get("published_ms") or 0) >= start),
                           key=lambda h: -(h.get("published_ms") or 0))[:3]
            self.remarks[key] = {"ok": True, "checked_ms": _now_ms(), "query": q,
                                 "items": [{**h, **F.headline_tone(h["title"])} for h in items]}
            self.pause(1.0)

    # ---- views ---------------------------------------------------------------
    def markets_view(self) -> dict[str, Any]:
        now = _now_ms()
        rows = []
        with self.lock:
            snap = dict(self.markets)
        for sym, label, group, delay in YAHOO_SYMBOLS:
            st = self.status.get(f"yahoo:{sym}", {})
            d = snap.get(sym)
            row = {"symbol": sym, "label": label, "group": group, "source_name": "Yahoo Finance",
                   "source_type": "COMMERCIAL (unofficial endpoint)", "provenance": "REAL (third party)",
                   "licence_status": "RESTRICTED", "decision_use": False,
                   "stated_delay": ("real-time" if delay == 0 else f"{delay} min" if delay else "not stated by the provider")}
            if d is None:
                row.update(freshness_status="UNAVAILABLE", reason=st.get("detail") or "Not fetched yet")
            else:
                age = now - d["source_ms"]
                row.update({k: d[k] for k in ("value", "previous_close", "change_pct", "currency", "exchange",
                                              "exchange_tz", "spark", "source_ms", "received_ms")})
                lag = max(0, d["received_ms"] - d["source_ms"])
                row.update(measured_delay_ms=lag,
                           stated_delay=(f"{row['stated_delay']} stated; " if delay is not None else "")
                           + f"measured {_lag_text(lag)} behind (price time {_hms(d['source_ms'])} IST, received {_hms(d['received_ms'])} IST)")
                row.update(age_ms=age, delay_status="LIVE" if delay == 0 else "DELAYED",
                           freshness_status=freshness(now - d["received_ms"], INTERVALS_S["yahoo"]),
                           last_error=None if st.get("ok", True) else st.get("detail"))
            rows.append(row)
        yrows = []
        with self.lock:
            ysnap = dict(self.yields)
        for series, label, group in FRED_SERIES:
            st = self.status.get(f"fred:{series}", {})
            d = ysnap.get(series)
            row = {"series": series, "label": label, "group": group, "source_name": "FRED (St. Louis Fed)",
                   "source_type": "OFFICIAL", "provenance": "REAL", "licence_status": "APPROVED (attribution required)",
                   "decision_use": False, "stated_delay": "daily series", "unit": "%"}
            if d is None:
                row.update(freshness_status="UNAVAILABLE", reason=st.get("detail") or "Not fetched yet")
            else:
                row.update(value=d["value"], date=d["date"], previous=d["previous"], change_bp=d["change_bp"],
                           received_ms=d["received_ms"], delay_status="DAILY", freshness_status="FRESH")
            yrows.append(row)
        return {"now_ms": now, "markets": rows, "yields": yrows,
                "licence": {"yahoo": YAHOO_LICENCE, "fred": FRED_LICENCE},
                "rule": "CONTEXT ONLY: never used by the regime, strategy, risk or supervisor services."}

    def news_view(self, topic: str | None = None, limit: int = 60, region: str | None = None) -> dict[str, Any]:
        with self.lock:
            items = [h for h in self.headlines if (not topic or h["topic"] == topic)
                     and (not region or REGION.get(h["topic"], "Global") == region)][:limit]
        items = [{**h, "region": REGION.get(h["topic"], "Global"), **F.headline_tone(h["title"])} for h in items]
        feeds = [{"id": fid, "label": label, "topic": t, **{k: v for k, v in self.status.get(f"rss:{fid}", {}).items()
                                                            if k in ("ok", "detail", "last_ok_ms", "checked_ms")}}
                 for fid, label, _u, t in RSS_FEEDS]
        return {"now_ms": _now_ms(), "items": items, "feeds": feeds, "licence": RSS_LICENCE,
                "rule": "Headlines and links only. Tone is keyword tagging of the headline's own direction words "
                        "(a fixed, visible word list), not a validated sentiment model and not market impact.",
                "tones": F.TONES}

    def calendar_view(self, today: date | None = None, days_back: int = 3, with_remarks: bool = True) -> dict[str, Any]:
        today = today or datetime.now(IST).date()
        try:
            data = yaml.safe_load(self.calendar_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as e:
            return {"events": [], "sources": {}, "error": type(e).__name__}
        sources = data.get("sources") or {}
        out = []
        for ev in data.get("events") or []:
            d0 = ev["date"] if isinstance(ev["date"], date) else date.fromisoformat(str(ev["date"]))
            d1 = ev.get("end") or d0
            d1 = d1 if isinstance(d1, date) else date.fromisoformat(str(d1))
            if d1 < today - timedelta(days=days_back):
                continue
            src = sources.get(ev.get("source"), {})
            out.append({"date": d0.isoformat(), "end": d1.isoformat(), "time": ev.get("time"),
                        "country": ev.get("country"), "event": ev.get("event"), "category": ev.get("category"),
                        "source": src.get("name"), "source_type": src.get("type"), "source_url": src.get("url"),
                        "checked": str(src.get("checked")) if src.get("checked") else None,
                        "source_note": src.get("note"),
                        "expected": None, "actual": None, "consensus_status": "CONSENSUS UNAVAILABLE",
                        "days_away": (d0 - today).days, "status": ("TODAY" if d0 <= today <= d1 else
                                                                   "PAST" if d1 < today else "UPCOMING")})
        if with_remarks:
            for e in out:
                r = self.remarks.get(f'{e["date"]}|{e["country"]}|{e["event"]}')
                e["remarks"] = r
                if e["status"] != "UPCOMING" and r is None:
                    e["remarks"] = {"ok": None, "items": [], "detail": "Fetching the latest headlines…"}
        out.sort(key=lambda e: (e["date"], e["country"] or ""))
        return {"today": today.isoformat(), "events": out,
                "sources": {k: {kk: (str(vv) if kk == "checked" else vv) for kk, vv in v.items()} for k, v in sources.items()},
                "rule": "Official schedules only. Expected values are not available from a free permitted source. "
                        "Once an event starts, Remarks show the latest news headlines about it (Google News, links only, "
                        "refreshed every 15 minutes); they are press reports, so check the official source for the result."}

    def radar_view(self, expiries: dict[str, str] | None = None, today: date | None = None,
                   horizon_days: int = 30) -> dict[str, Any]:
        """Upcoming official events and option expiries with the time they start, for countdowns."""
        today = today or datetime.now(IST).date()
        out = []
        for e in self.calendar_view(today, days_back=0, with_remarks=False).get("events", []):
            if e["days_away"] > horizon_days or e["status"] == "PAST":
                continue
            at_ms, tz_note = event_start_ms(e["date"], e.get("time"), e.get("country"))
            out.append({"kind": "event", "title": e["event"], "country": e["country"], "category": e["category"],
                        "date": e["date"], "end": e["end"], "status": e["status"], "at_ms": at_ms,
                        "time_note": tz_note, "source": e["source"], "source_url": e["source_url"]})
        for u, exp in sorted((expiries or {}).items()):
            if not exp:
                continue
            d = date.fromisoformat(exp[:10])
            if d < today:
                continue
            at = datetime(d.year, d.month, d.day, 15, 30, tzinfo=IST)
            out.append({"kind": "expiry", "title": f"{'BANK NIFTY' if u == 'BANKNIFTY' else 'NIFTY'} option expiry",
                        "country": "IN", "category": "Expiry", "date": d.isoformat(), "end": d.isoformat(),
                        "status": "TODAY" if d == today else "UPCOMING", "at_ms": int(at.timestamp() * 1000),
                        "time_note": "15:30 IST, NSE close on expiry day",
                        "source": "Expiry of the option chain in use (DhanHQ)", "source_url": None})
        out.sort(key=lambda r: (r["date"], r["at_ms"] or 0))
        return {"now_ms": _now_ms(), "today": today.isoformat(), "items": out, "decision_use": False,
                "rule": "Official schedules only (economic_calendar.yaml) plus the expiry of the option chain in use. "
                        "Where a source publishes no time, the countdown runs to the start of that day in IST and says so."}

    def sources_view(self) -> dict[str, Any]:
        rows = []
        for k, v in sorted(self.status.items()):
            rows.append({"id": k, **v})
        return {"now_ms": _now_ms(), "sources": rows, "fred_key_set": bool((self.env("FRED_API_KEY") or "").strip()),
                "running": bool(self._thread and self._thread.is_alive())}
