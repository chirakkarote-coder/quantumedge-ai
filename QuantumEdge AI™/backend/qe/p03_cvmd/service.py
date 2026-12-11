"""P03 — Common Validated Market Data Service (spec Section 3.2).

Every consumer reads market data through this service and asks for a named
gate profile (DQ-01 ... DQ-12) instead of re-implementing checks.
Thresholds come from configuration and are starting values.
"""
from __future__ import annotations

import math
import operator
from collections import defaultdict, deque
from dataclasses import dataclass, field

from ..common.clock import in_window
from ..common.enums import GateResult, Provenance, Quality
from ..common.models import ChainSnapshot, Instrument, Observation
from ..config import Config

RULE_VERSION = "cvmd-1.0.0"


@dataclass
class GateCheck:
    result: GateResult
    reasons: list[str] = field(default_factory=list)
    age_ms: int | None = None

    @property
    def ok(self) -> bool:
        return self.result in (GateResult.PASS, GateResult.PASS_WITH_RESTRICTIONS)


def on_tick_grid(price: float, tick: float) -> bool:
    if tick <= 0:
        return True
    n = price / tick
    return abs(n - round(n)) < 1e-6 * max(1.0, abs(n))


class CVMD:
    def __init__(self, cfg: Config, universe: dict[str, Instrument]) -> None:
        self.cfg = cfg
        self.universe = universe
        self.latest: dict[str, Observation] = {}
        self.chains: dict[tuple[str, str], ChainSnapshot] = {}
        self.seen: set[tuple[str, int, int | None]] = set()
        self.returns: dict[str, deque] = defaultdict(lambda: deque(maxlen=200))
        self.counters: dict[str, int] = defaultdict(int)
        self.gaps: list[dict] = []
        self.last_update: dict[str, int] = {}
        self.clock_lag: deque = deque(maxlen=300)      # receive_ms - exchange_ms (LTT) on index ticks
        self.by_inst: dict[str, dict] = {}              # per instrument: ticks accepted / rejected and why

    # ---- validation -------------------------------------------------------
    def ingest(self, obs: Observation) -> Observation:
        reasons: list[str] = []
        quality = Quality.VALID
        inst = self.universe.get(obs.instrument_id)

        key = (obs.instrument_id, obs.exchange_ms, obs.seq)
        if key in self.seen:
            self.counters["duplicates"] += 1
            obs.quality, obs.quality_reasons = Quality.INVALID, ["DQ_DUPLICATE"]
            return obs
        self.seen.add(key)

        if inst is None:
            quality, reasons = Quality.INVALID, ["DQ_UNKNOWN_INSTRUMENT"]
        else:
            needs_book = inst.kind in ("FUT", "CE", "PE")
            if obs.ltp is None and not (needs_book and obs.bid and obs.ask):
                quality = Quality.INCOMPLETE
                reasons.append("DQ_MISSING_PRICE")
            if needs_book and (obs.bid is None or obs.ask is None):
                quality = Quality.INCOMPLETE if quality == Quality.VALID else quality
                reasons.append("DQ_MISSING_BID_ASK")
            for name in ("ltp", "bid", "ask"):
                v = getattr(obs, name)
                if v is not None and v <= 0:
                    quality = Quality.INVALID
                    reasons.append(f"DQ_NONPOSITIVE_{name.upper()}")
                elif v is not None and not on_tick_grid(v, inst.tick_size):
                    quality = Quality.INVALID
                    reasons.append(f"DQ_OFF_TICK_{name.upper()}")
            if obs.bid is not None and obs.ask is not None and obs.bid > obs.ask:
                quality = Quality.INVALID
                reasons.append("DQ_CROSSED_QUOTE")
            if quality == Quality.VALID:
                quality, r = self._consistency_and_outliers(obs, inst)
                reasons += r
            if not in_window(obs.exchange_ms, self.cfg.session["open"], self.cfg.session["close"]):
                reasons.append("DQ_OUTSIDE_SESSION")
            self._continuity(obs)
            if inst.kind == "IDX" and obs.receive_ms and obs.exchange_ms:
                self.clock_lag.append(obs.receive_ms - obs.exchange_ms)

        obs.quality = quality
        obs.quality_reasons = reasons
        self.counters[quality.value] += 1
        st = self.by_inst.setdefault(obs.instrument_id, {"accepted": 0, "rejected": 0, "reasons": {}})
        if quality in (Quality.VALID, Quality.DEGRADED):
            st["accepted"] += 1
        else:
            st["rejected"] += 1
            for r in reasons or [quality.value]:
                st["reasons"][r] = st["reasons"].get(r, 0) + 1
        if quality in (Quality.VALID, Quality.DEGRADED):
            self.latest[obs.instrument_id] = obs
        return obs

    def _consistency_and_outliers(self, obs: Observation, inst: Instrument):
        reasons: list[str] = []
        price = obs.ltp if obs.ltp is not None else obs.mid
        prev = self.latest.get(obs.instrument_id)
        if prev is not None and price is not None:
            prev_price = prev.ltp if prev.ltp is not None else prev.mid
            if prev_price:
                r = math.log(price / prev_price)
                hist = self.returns[obs.instrument_id]
                if len(hist) >= 30:
                    sd = (sum(map(operator.mul, hist, hist)) / len(hist)) ** 0.5     # same sum, without a generator
                    if sd > 0 and abs(r) > self.cfg.cvmd["outlier_tick_vol_multiple"] * sd:
                        hist.append(r)
                        return Quality.DEGRADED, ["DQ_OUTLIER_QUARANTINE"]
                hist.append(r)
        if inst.kind == "FUT":
            spot = self.latest.get(f"NSE_IDX_{inst.underlying}")
            if spot and spot.ltp and price:
                basis = abs(price / spot.ltp - 1) * 100
                if basis > self.cfg.cvmd["futures_basis_max_pct"]:
                    return Quality.DEGRADED, ["DQ_BASIS_OUT_OF_RANGE"]
        if inst.kind in ("CE", "PE") and inst.strike is not None and price is not None:
            spot = self.latest.get(f"NSE_IDX_{inst.underlying}")
            if spot and spot.ltp:
                intrinsic = max(0.0, spot.ltp - inst.strike) if inst.kind == "CE" \
                    else max(0.0, inst.strike - spot.ltp)
                if (obs.ask or price) < intrinsic - inst.tick_size - 1e-9:
                    return Quality.DEGRADED, ["DQ_BELOW_INTRINSIC"]
        return Quality.VALID, reasons

    def _continuity(self, obs: Observation) -> None:
        last = self.last_update.get(obs.instrument_id)
        self.last_update[obs.instrument_id] = obs.exchange_ms
        # Minute candles fetched for the morning before the recording (4 prints a minute for an index, one for a
        # future) are spaced 15-60 s apart by design: not feed gaps. On 11 Dec 2026 they showed "Feed gaps 586".
        if obs.source == "DHAN_1MIN_CANDLE":
            return
        # Expected update period is not measured yet; use 5 s as the v1 placeholder.
        if last and obs.exchange_ms - last > self.cfg.cvmd["continuity_gap_multiple"] * 5000:
            self.gaps.append({"instrument_id": obs.instrument_id, "from_ms": last,
                              "to_ms": obs.exchange_ms, "backfill": "REQUESTED (stub)"})

    def ingest_chain(self, snap: ChainSnapshot) -> None:
        self.chains[(snap.underlying, snap.expiry)] = snap

    # ---- gate profiles ----------------------------------------------------
    def gate(self, profile: str, instrument_id: str, now_ms: int) -> GateCheck:
        prof = self.cfg.cvmd["profiles"][profile]
        obs = self.latest.get(instrument_id)
        if obs is None:
            return GateCheck(GateResult.BLOCKED, ["DQ_NO_DATA"])
        reasons = []
        allowed = prof["provenance"]
        prov = obs.provenance.value
        # The simulator's SYNTHETIC data is allowed through REAL-only gates only
        # when explicitly running a simulation; the label stays on every record.
        if prov not in allowed and not (prov == "SYNTHETIC" and self.cfg.get("allow_synthetic")) \
                and not (prov == "ESTIMATED" and self.cfg.get("allow_modelled")):
            reasons.append(f"DQ_PROVENANCE_{prov}")
        age = now_ms - obs.quote_ms
        if prof.get("max_age_ms") is not None and age > prof["max_age_ms"]:
            reasons.append("DQ_STALE")
        if obs.quality not in (Quality.VALID, Quality.DEGRADED):
            reasons.append(f"DQ_{obs.quality.value}")
        if reasons:
            return GateCheck(GateResult.BLOCKED, reasons, age)
        if obs.quality == Quality.DEGRADED:
            return GateCheck(GateResult.PASS_WITH_RESTRICTIONS, obs.quality_reasons, age)
        return GateCheck(GateResult.PASS, [], age)

    def chain_gate(self, underlying: str, expiry: str, now_ms: int) -> GateCheck:
        snap = self.chains.get((underlying, expiry))
        if snap is None:
            return GateCheck(GateResult.BLOCKED, ["DQ_NO_CHAIN"])
        age = now_ms - snap.captured_ms
        if age > self.cfg.cvmd["profiles"]["DQ-06"]["chain_max_age_ms"]:
            return GateCheck(GateResult.BLOCKED, ["DQ_CHAIN_STALE"], age)
        return GateCheck(GateResult.PASS, [], age)

    def health(self, now_ms: int) -> dict:
        out = {}
        for und in self.cfg.markets["underlyings"]:
            g = self.gate("DQ-04", f"NSE_IDX_{und}", now_ms)
            st = self.by_inst.get(f"NSE_IDX_{und}") or {"accepted": 0, "rejected": 0, "reasons": {}}
            out[und] = {"result": g.result.value, "age_ms": g.age_ms, "reasons": g.reasons,
                        "ticks_accepted": st["accepted"], "ticks_rejected": st["rejected"],
                        "reject_reasons": dict(sorted(st["reasons"].items(), key=lambda kv: -kv[1])[:5])}
        lag = sorted(self.clock_lag)
        med = lag[len(lag) // 2] if lag else None
        out["clock"] = {"median_lag_ms": med, "samples": len(lag),
                        "note": None if med is None or abs(med) < 60_000 else
                        "This PC's clock and DhanHQ's trade times differ by more than a minute: sync the Windows clock "
                        "(Settings > Time & language > Sync now)."}
        out["counters"] = dict(self.counters)
        out["rule_version"] = RULE_VERSION
        return out


def label_for_provenance(p: Provenance) -> str:
    return p.value
