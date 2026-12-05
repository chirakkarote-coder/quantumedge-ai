"""P06 — AIONA ORACLE multi-horizon forecasting (spec 4.3).

v1 skeleton ships the BASELINE only: a zero-drift random walk whose interval
comes from blended realised and implied volatility. Every later model must
beat it to be eligible. The quantile gradient-boosting champion and the
scenario classifier are STUBS (see `ChampionModel`).

Forecasts are immutable vintages. Outputs are labelled UNCALIBRATED until a
calibration study passes; the scenario estimates are shown as 'lean', never
as probabilities.

In-session calibration (display only): every scored forecast leaves a standardised
residual z = ln(realised / spot) / sigma_h. Once a horizon has CAL_MIN scored forecasts,
the band is rescaled by k = (80th percentile of |z|) / 1.2816, so the P10–P90 band
catches about 80% of what actually happened so far today. Only forecasts whose
horizon has already ended are used, so nothing is taken from the future. The raw
quantiles stay on the vintage and remain the ones strategies read; the calibrated
band sits beside them under `calibrated` and its coverage is measured separately.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

HORIZONS = [1, 3, 5, 10, 15, 30, 45, 60, "close"]
Z = {"p10": -1.2816, "p25": -0.6745, "p50": 0.0, "p75": 0.6745, "p90": 1.2816}
MODEL_VERSION = "rw-baseline-1.1.0"
CAL_MIN = 20          # scored forecasts at a horizon before its band is rescaled
CAL_WINDOW = 300      # most recent residuals used per horizon
K_LIMITS = (0.35, 2.5)


def _q(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    i = (len(xs) - 1) * q
    lo = int(i)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (i - lo)


@dataclass(frozen=True)
class ForecastVintage:
    forecast_id: str
    underlying: str
    vintage_ms: int
    horizon: str
    horizon_min: float
    spot: float
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    expected_move_pts: float
    sigma_annual: float
    valid_until_ms: int
    status: str
    scenario_lean: dict[str, Any]
    model_version: str = MODEL_VERSION
    input_snapshot_id: str | None = None
    invalidation_level: float | None = None
    sigma_h: float | None = None                  # log-return sd over the horizon
    calibrated: dict[str, Any] | None = None      # display-only rescaled band (see module note)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AccuracyTracker:
    """Pinball loss, interval coverage and hit rate per horizon (spec 4.3)."""
    rows: list[dict[str, Any]] = field(default_factory=list)

    def score(self, v: ForecastVintage, realised: float) -> dict[str, Any]:
        pin = 0.0
        for q, key in ((0.1, "p10"), (0.25, "p25"), (0.5, "p50"), (0.75, "p75"), (0.9, "p90")):
            pred = getattr(v, key)
            diff = realised - pred
            pin += max(q * diff, (q - 1) * diff)
        c = v.calibrated or {}
        row = {"horizon": v.horizon, "underlying": v.underlying, "pinball": pin / 5,
               "abs_err_p50": abs(realised - v.p50), "covered_80": v.p10 <= realised <= v.p90,
               "covered_50": v.p25 <= realised <= v.p75, "width_80": v.p90 - v.p10, "width_50": v.p75 - v.p25,
               "realised": realised, "forecast_id": v.forecast_id}
        if c.get("p10") is not None:
            row.update(cal=True, covered_80_cal=c["p10"] <= realised <= c["p90"], covered_50_cal=c["p25"] <= realised <= c["p75"],
                       width_80_cal=c["p90"] - c["p10"], width_50_cal=c["p75"] - c["p25"])
        self.rows.append(row)
        return row

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        avg = lambda rs, k: sum(r[k] for r in rs) / len(rs)  # noqa: E731
        for h in {r["horizon"] for r in self.rows}:
            rs = [r for r in self.rows if r["horizon"] == h]
            o = {"n": len(rs), "mae_p50": avg(rs, "abs_err_p50"), "pinball": avg(rs, "pinball"),
                 "coverage_80": avg(rs, "covered_80"), "coverage_50": avg(rs, "covered_50"),
                 "width_80": avg(rs, "width_80"), "width_50": avg(rs, "width_50"),
                 "target_coverage": "0.78-0.82", "target_coverage_50": "0.45-0.55"}
            cs = [r for r in rs if r.get("cal")]
            if cs:
                o.update(n_cal=len(cs), coverage_80_cal=avg(cs, "covered_80_cal"), coverage_50_cal=avg(cs, "covered_50_cal"),
                         width_80_cal=avg(cs, "width_80_cal"), width_50_cal=avg(cs, "width_50_cal"),
                         width_80_raw_same=avg(cs, "width_80"))
            out[str(h)] = o
        return out


class Oracle:
    def __init__(self, new_id) -> None:
        self.new_id = new_id
        self.vintages: list[ForecastVintage] = []
        self.pending: list[ForecastVintage] = []
        self.tracker = AccuracyTracker()
        self.resid: dict[str, list[float]] = {}   # horizon -> standardised residuals, oldest first

    def scale(self, horizon: str) -> tuple[float | None, int]:
        """Calibration factor for a horizon from residuals already scored (None until CAL_MIN)."""
        zs = self.resid.get(horizon) or []
        if len(zs) < CAL_MIN:
            return None, len(zs)
        k = _q([abs(z) for z in zs], 0.8) / Z["p90"]
        return max(K_LIMITS[0], min(K_LIMITS[1], k)), len(zs)

    @staticmethod
    def realised_vol(closes: list[float], bar_min: int = 5) -> float | None:
        if len(closes) < 6:
            return None
        rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
        if len(rets) < 5:
            return None
        sd = math.sqrt(sum(r * r for r in rets) / len(rets))
        return sd * math.sqrt(252 * 375 / bar_min)

    def forecast(self, underlying: str, now_ms: int, spot: float, closes: list[float],
                 atm_iv_pct: float | None, minutes_left: float, invalidation: float | None = None,
                 snapshot_id: str | None = None) -> list[ForecastVintage]:
        rv = self.realised_vol(closes)
        iv = atm_iv_pct / 100 if atm_iv_pct else None
        if rv is None and iv is None:
            return []
        sigma = (0.5 * rv + 0.5 * iv) if (rv and iv) else (rv or iv)
        out = []
        for h in HORIZONS:
            hm = minutes_left if h == "close" else float(h)
            if hm <= 0:
                continue
            s = sigma * math.sqrt(hm / (252 * 375))
            q = {k: spot * math.exp(z * s) for k, z in Z.items()}
            kh, n = self.scale(str(h))
            cal: dict[str, Any] = {"n": n, "needed": CAL_MIN}
            if kh is not None:
                cal.update({k: round(spot * math.exp(z * s * kh), 2) for k, z in Z.items()},
                           k=round(kh, 3), status="CALIBRATED_IN_SESSION")
            else:
                cal["status"] = "COLLECTING"
            v = ForecastVintage(
                forecast_id=self.new_id(now_ms), underlying=underlying, vintage_ms=now_ms,
                horizon=str(h), horizon_min=hm, spot=spot,
                p10=round(q["p10"], 2), p25=round(q["p25"], 2), p50=round(q["p50"], 2),
                p75=round(q["p75"], 2), p90=round(q["p90"], 2),
                expected_move_pts=round(spot * s * 0.7979, 2), sigma_annual=round(sigma, 4),
                valid_until_ms=int(now_ms + hm * 60_000),
                status="UNCALIBRATED",
                scenario_lean={"label": "lean", "continuation": None, "reversal": None,
                               "consolidation": None, "note": "scenario classifier not built (stub)"},
                input_snapshot_id=snapshot_id, invalidation_level=invalidation,
                sigma_h=s, calibrated=cal,
            )
            out.append(v)
        self.vintages.extend(out)
        self.pending.extend(out)
        if len(self.vintages) > 5000:
            self.vintages = self.vintages[-5000:]
        return out

    def mark_to_market(self, underlying: str, now_ms: int, spot: float) -> None:
        keep = []
        for v in self.pending:
            if v.underlying == underlying and now_ms >= v.valid_until_ms:
                if spot and spot > 0:
                    self.tracker.score(v, spot)
                    if v.sigma_h:
                        # if the check ran late, compare against the sd for the time that actually passed
                        late = max(1.0, (now_ms - v.vintage_ms) / 60_000 / v.horizon_min) if v.horizon_min else 1.0
                        zs = self.resid.setdefault(v.horizon, [])
                        zs.append(math.log(spot / v.spot) / (v.sigma_h * math.sqrt(late)))
                        del zs[:-CAL_WINDOW]
            else:
                keep.append(v)
        self.pending = keep

    def latest(self, underlying: str) -> list[ForecastVintage]:
        if not self.vintages:
            return []
        ts = max((v.vintage_ms for v in self.vintages if v.underlying == underlying), default=None)
        return [v for v in self.vintages if v.underlying == underlying and v.vintage_ms == ts]


class ChampionModel:  # pragma: no cover - stub
    """STUB: quantile gradient-boosting per horizon (P10..P90 of forward log
    return), conditioned on regime and session phase. Trains only through the
    Stage 20 promotion pipeline; runs in SHADOW until promoted."""

    def predict(self, *_a, **_k):
        raise NotImplementedError("Champion forecaster not built; baseline is active.")
