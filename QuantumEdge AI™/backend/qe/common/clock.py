"""IST time helpers. Every record carries exchange_ts, receive_ts, process_ts."""
from datetime import datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def ms_to_ist(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=IST)


def ist_iso(ms: int) -> str:
    return ms_to_ist(ms).isoformat(timespec="milliseconds")


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def minutes_since_open(ms: int, open_hhmm: str = "09:15") -> float:
    dt = ms_to_ist(ms)
    o = parse_hhmm(open_hhmm)
    start = dt.replace(hour=o.hour, minute=o.minute, second=0, microsecond=0)
    return (dt - start).total_seconds() / 60.0


def in_window(ms: int, start: str, end: str) -> bool:
    t = ms_to_ist(ms).time()
    return parse_hhmm(start) <= t < parse_hhmm(end)
