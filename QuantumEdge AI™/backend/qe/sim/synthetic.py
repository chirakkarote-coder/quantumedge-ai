"""Synthetic market session generator.

Used for demos and tests while no recorded DhanHQ sessions exist. Every value
it produces is labelled provenance=SYNTHETIC and must never be mistaken for
exchange data. Lot sizes, strike steps and prices below are simulator
parameters only; the real platform reads them from the instrument master.

The path is a seeded random walk with scripted drift/volatility segments, so a
session is fully reproducible from (date, seed, script).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterator

from ..common.clock import IST
from ..common.enums import Provenance
from ..common.models import ChainRow, ChainSnapshot, Instrument, Observation
from ..p04_features import black76

UNDERLYINGS = {
    # name: (start spot, strike step, lot size, base IV, sim expiry days)
    "NIFTY": (24500.0, 50.0, 75, 0.13, [6, 13]),
    "BANKNIFTY": (52000.0, 100.0, 35, 0.15, [27]),
}

# Scripted segments: (minutes, drift per minute in %, vol multiplier, chop)
SCRIPTS = {
    "trend_up": [(20, 0.0, 1.0, False), (200, 0.004, 0.7, False), (155, 0.0, 1.0, False)],
    "trend_down": [(20, 0.0, 1.0, False), (200, -0.004, 0.7, False), (155, 0.0, 1.0, False)],
    "sideways": [(375, 0.0, 0.5, False)],
    # Trend with pullbacks toward VWAP: exercises entries, ratchet and exits.
    "staircase": [(20, 0.0, 1.0, False)] + [(25, 0.008, 0.6, False), (15, -0.006, 0.6, False)] * 8
                 + [(35, 0.0, 0.8, False)],
    "choppy": [(375, 0.0, 1.6, True)],
    "mixed": [(30, 0.0, 1.0, False), (90, 0.006, 0.8, False), (60, 0.0, 1.5, True),
              (90, -0.006, 0.9, False), (105, 0.0, 0.6, False)],
}


def round_tick(x: float, tick: float = 0.05) -> float:
    return round(round(x / tick) * tick, 2)


@dataclass
class SimSession:
    session_date: date
    seed: int = 7
    script: str = "mixed"
    minutes: int = 375
    step_s: int = 1
    option_step_s: int = 2
    chain_step_s: int = 15
    option_window: int = 4
    universe: dict[str, Instrument] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rng = random.Random(f"{self.session_date}/{self.seed}/{self.script}")
        self.open_dt = datetime.combine(self.session_date, datetime.min.time(), IST).replace(hour=9, minute=15)
        self.spots = {u: v[0] for u, v in UNDERLYINGS.items()}
        self.fut_vol = {u: 0 for u in UNDERLYINGS}
        self.fut_oi = {u: 1_000_000 for u in UNDERLYINGS}
        self.expiries: dict[str, list[str]] = {}
        for u, (spot, step, lot, iv, exp_days) in UNDERLYINGS.items():
            self.expiries[u] = [(self.session_date + timedelta(days=d)).isoformat() for d in exp_days]
            self._add(Instrument(f"NSE_IDX_{u}", f"IDX{u}", "IDX_I", u, "IDX", tick_size=0.05))
            fexp = self.expiries[u][-1]
            self._add(Instrument(f"NSE_FUT_{u}_{fexp}", f"FUT{u}", "NSE_FNO", u, "FUT",
                                 expiry=fexp, lot_size=lot, tick_size=0.05))
            atm = round(spot / step) * step
            for exp in self.expiries[u]:
                for k in range(-15, 16):
                    strike = atm + k * step
                    for kind in ("CE", "PE"):
                        iid = f"NSE_OPT_{u}_{exp}_{int(strike)}_{kind}"
                        self._add(Instrument(iid, f"{u}{exp}{int(strike)}{kind}", "NSE_FNO", u,
                                             kind, expiry=exp, strike=strike, lot_size=lot,
                                             tick_size=0.05, freeze_qty=lot * 24))

    def _add(self, inst: Instrument) -> None:
        self.universe[inst.instrument_id] = inst

    def _segment(self, minute: float):
        acc = 0
        for seg in SCRIPTS[self.script]:
            acc += seg[0]
            if minute < acc:
                return seg
        return SCRIPTS[self.script][-1]

    def _T(self, expiry: str, ts: datetime) -> float:
        exp = datetime.fromisoformat(expiry).replace(hour=15, minute=30, tzinfo=IST)
        return max((exp - ts).total_seconds(), 60) / (365 * 86400)

    def _iv(self, u: str, strike: float, F: float, minute: float) -> float:
        base = UNDERLYINGS[u][3]
        _, _, volm, _ = self._segment(minute)
        m = math.log(strike / F)
        return base * (0.85 + 0.15 * volm) * (1 + 0.8 * m * m * 100 - 0.4 * m)

    def _quote(self, px: float, lot: int, spread_pct: float = 0.004):
        half = max(0.05, round_tick(px * spread_pct / 2))
        bid = max(0.05, round_tick(px - half))
        ask = round_tick(bid + 2 * half)
        q = lambda: lot * self.rng.randint(5, 60)  # noqa: E731
        return bid, ask, q(), q()

    def events(self) -> Iterator[tuple[int, str, object]]:
        total_s = self.minutes * 60
        seq = 0
        cum_chop = {u: 0.0 for u in UNDERLYINGS}
        for s in range(0, total_s + 1, self.step_s):
            ts = self.open_dt + timedelta(seconds=s)
            ms = int(ts.timestamp() * 1000)
            minute = s / 60
            drift, volm, = self._segment(minute)[1:3]
            chop = self._segment(minute)[3]
            for u, (start, step, lot, iv, _) in UNDERLYINGS.items():
                sig = iv / math.sqrt(252 * 375 * 60) * self.step_s ** 0.5 * volm
                shock = self.rng.gauss(0, sig)
                if chop:  # mean-reverting zig-zag around the open
                    cum_chop[u] += shock
                    shock += -0.02 * math.log(self.spots[u] / start)
                self.spots[u] *= math.exp(drift / 100 / 60 * self.step_s + shock)
                spot = round_tick(self.spots[u])
                seq += 1
                yield ms, "obs", Observation(f"NSE_IDX_{u}", ms, ms + 15, ms + 20, ltp=spot,
                                             provenance=Provenance.SYNTHETIC, seq=seq)
                fexp = self.expiries[u][-1]
                fut = round_tick(spot * (1 + 0.0004 * (self._T(fexp, ts) * 365)))
                vol_add = int(lot * self.rng.randint(5, 40) * (1 + 3 * abs(drift) * 50) * volm)
                self.fut_vol[u] += vol_add
                self.fut_oi[u] += int(math.copysign(lot * self.rng.randint(0, 6), drift or shock))
                bid, ask, bq, aq = self._quote(fut, lot, 0.0002)
                seq += 1
                yield ms, "obs", Observation(f"NSE_FUT_{u}_{fexp}", ms, ms + 15, ms + 20, ltp=fut,
                                             bid=bid, ask=ask, bid_qty=bq, ask_qty=aq,
                                             volume=self.fut_vol[u], oi=self.fut_oi[u],
                                             provenance=Provenance.SYNTHETIC, seq=seq)
                if s % self.option_step_s == 0:
                    exp = self.expiries[u][0]
                    T = self._T(exp, ts)
                    atm = round(spot / step) * step
                    for k in range(-self.option_window, self.option_window + 1):
                        strike = atm + k * step
                        for kind in ("CE", "PE"):
                            iid = f"NSE_OPT_{u}_{exp}_{int(strike)}_{kind}"
                            if iid not in self.universe:
                                continue
                            sigma = self._iv(u, strike, fut, minute)
                            px = max(0.05, round_tick(black76.price(fut, strike, T, sigma, kind)))
                            bid, ask, bq, aq = self._quote(px, lot)
                            seq += 1
                            yield ms, "obs", Observation(
                                iid, ms, ms + 15, ms + 20, ltp=px, bid=bid, ask=ask,
                                bid_qty=bq, ask_qty=aq, iv=round(sigma * 100, 2),
                                greeks=black76.greeks(fut, strike, T, sigma, kind),
                                provenance=Provenance.SYNTHETIC, seq=seq)
                if s % self.chain_step_s == 0:
                    for exp in self.expiries[u]:
                        yield ms, "chain", self._chain(u, exp, ts, ms, spot, fut, minute)

    def _chain(self, u, exp, ts, ms, spot, fut, minute) -> ChainSnapshot:
        _, step, lot, _, _ = UNDERLYINGS[u]
        T = self._T(exp, ts)
        atm = round(spot / step) * step
        rows = []
        for k in range(-15, 16):
            strike = atm + k * step
            for kind in ("CE", "PE"):
                sigma = self._iv(u, strike, fut, minute)
                px = max(0.05, round_tick(black76.price(fut, strike, T, sigma, kind)))
                bid, ask, bq, aq = self._quote(px, lot)
                g = black76.greeks(fut, strike, T, sigma, kind)
                dist = abs(k)
                rows.append(ChainRow(strike, kind, px, bid, ask, bq, aq,
                                     oi=int(lot * 4000 / (1 + dist)), volume=int(lot * 20000 / (1 + dist)),
                                     iv=round(sigma * 100, 2), **g))
        return ChainSnapshot(f"SIM-{u}-{exp}-{ms}", u, exp, ms, spot, rows, Provenance.SYNTHETIC)
