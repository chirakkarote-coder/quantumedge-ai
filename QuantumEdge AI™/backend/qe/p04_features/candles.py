"""Candle builder (spec 3.3). Bars align to the 09:15 IST open.

A bar is CLOSED when the first observation of the next interval arrives (the
500 ms grace period is applied by the caller's clock in live mode). Signals
use CLOSED bars only. Index candles carry no volume; volume measures use the
current futures contract, labelled PROXY for the index.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..common.clock import IST, ms_to_ist
from ..common.enums import CandleState

TIMEFRAMES = (1, 3, 5, 10, 15, 30, 45, 60)


@dataclass
class Candle:
    instrument_id: str
    timeframe: int
    start_ms: int
    end_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float | None = None
    oi: float | None = None
    n_obs: int = 1
    state: CandleState = CandleState.OPEN
    version: int = 1

    def to_dict(self) -> dict:
        return {"instrument_id": self.instrument_id, "timeframe": self.timeframe,
                "start_ms": self.start_ms, "end_ms": self.end_ms, "open": self.open,
                "high": self.high, "low": self.low, "close": self.close,
                "volume": self.volume, "oi": self.oi, "n_obs": self.n_obs,
                "state": self.state.value, "version": self.version}


def bucket_start(ms: int, tf: int) -> int:
    dt = ms_to_ist(ms)
    open_dt = dt.replace(hour=9, minute=15, second=0, microsecond=0)
    mins = int((dt - open_dt).total_seconds() // 60)
    b = open_dt.timestamp() * 1000 + (mins // tf) * tf * 60_000
    return int(b)


@dataclass
class CandleSeries:
    instrument_id: str
    timeframe: int
    closed: list[Candle] = field(default_factory=list)
    current: Candle | None = None
    last_cum_volume: float | None = None

    def update(self, ms: int, price: float, cum_volume: float | None = None,
               oi: float | None = None) -> Candle | None:
        """Add a print. Returns the bar that just closed, if any."""
        start = bucket_start(ms, self.timeframe)
        vol_inc = None
        if cum_volume is not None:
            vol_inc = 0.0 if self.last_cum_volume is None else max(0.0, cum_volume - self.last_cum_volume)
            self.last_cum_volume = cum_volume
        closed = None
        if self.current is not None and start != self.current.start_ms:
            self.current.state = CandleState.CLOSED
            closed = self.current
            self.closed.append(closed)
            self.current = None
        if self.current is None:
            self.current = Candle(self.instrument_id, self.timeframe, start,
                                  start + self.timeframe * 60_000, price, price, price, price,
                                  volume=vol_inc, oi=oi)
        else:
            c = self.current
            c.high, c.low, c.close = max(c.high, price), min(c.low, price), price
            c.n_obs += 1
            if vol_inc is not None:
                c.volume = (c.volume or 0.0) + vol_inc
            if oi is not None:
                c.oi = oi
        return closed

    def arrays(self):
        cs = self.closed
        return ([c.open for c in cs], [c.high for c in cs], [c.low for c in cs],
                [c.close for c in cs], [c.volume for c in cs], [c.oi for c in cs])


class CandleBook:
    """All series for all instruments and timeframes in use."""

    def __init__(self, timeframes=(1, 5, 15)) -> None:
        self.timeframes = timeframes
        self.series: dict[tuple[str, int], CandleSeries] = {}

    def update(self, instrument_id: str, ms: int, price: float, cum_volume=None, oi=None):
        closed = []
        for tf in self.timeframes:
            key = (instrument_id, tf)
            s = self.series.get(key)
            if s is None:
                s = self.series[key] = CandleSeries(instrument_id, tf)
            c = s.update(ms, price, cum_volume, oi)
            if c is not None:
                closed.append(c)
        return closed

    def get(self, instrument_id: str, tf: int) -> CandleSeries | None:
        return self.series.get((instrument_id, tf))


CHART_INTERVALS_S = (5, 15, 30, 60, 180, 300, 900)


def bars_from_ticks(instrument_id: str, ticks: list[tuple[int, float]], interval_s: int) -> list[dict]:
    """Display bars of any interval from the raw index prints (no volume for an index).

    Bars align to the 09:15 IST open like the main candles; the last bar is OPEN.
    Used only for charts; signals keep using the CLOSED 1/5/15-minute candles.
    """
    step = int(interval_s) * 1000
    out: list[dict] = []
    cur: dict | None = None
    for ms, px in ticks:
        if px is None:
            continue
        dt = ms_to_ist(ms)
        open_ms = int(dt.replace(hour=9, minute=15, second=0, microsecond=0).timestamp() * 1000)
        start = open_ms + ((ms - open_ms) // step) * step
        if cur is None or start != cur["start_ms"]:
            if cur is not None:
                cur["state"] = CandleState.CLOSED.value
                out.append(cur)
            cur = {"instrument_id": instrument_id, "timeframe": interval_s / 60, "interval_s": interval_s,
                   "start_ms": start, "end_ms": start + step, "open": px, "high": px, "low": px, "close": px,
                   "volume": None, "oi": None, "n_obs": 1, "state": CandleState.OPEN.value, "version": 1}
        else:
            cur["high"], cur["low"], cur["close"] = max(cur["high"], px), min(cur["low"], px), px
            cur["n_obs"] += 1
    if cur is not None:
        out.append(cur)
    return out
