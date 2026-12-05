"""Intraday option-chain history for the Options Analytics panels (display only).

The API layer hands every option-chain snapshot the run produces to `ChainHistory`
after the pipeline has processed it; the pipeline never reads from here. From the
stored history it derives: OI change and build-up by strike (since the session's
first snapshot), unusual volume by strike, PCR through the day, and ATM IV
through the day and across expiries. The baseline is this session's first chain
snapshot, so "change" means change since then, not since the previous day.
"""
from __future__ import annotations

import statistics
import threading
from typing import Any

SAMPLE_MS = 60_000          # keep at most one snapshot a minute per expiry
MAX_SAMPLES = 450           # a full trading day at one a minute
UNUSUAL_MULT = 3.0          # interval volume at least 3x that strike's median interval
MIN_INTERVALS = 6


def _side(rows, kind):  # noqa: ANN001
    return {r.strike: r for r in rows if r.kind == kind}


def _summ(snap) -> dict[str, Any]:  # noqa: ANN001
    ce, pe = _side(snap.rows, "CE"), _side(snap.rows, "PE")
    strikes = sorted(set(ce) | set(pe))
    rows = {s: {"ce_oi": getattr(ce.get(s), "oi", None), "pe_oi": getattr(pe.get(s), "oi", None),
                "ce_vol": getattr(ce.get(s), "volume", None), "pe_vol": getattr(pe.get(s), "volume", None),
                "ce_ltp": getattr(ce.get(s), "ltp", None), "pe_ltp": getattr(pe.get(s), "ltp", None),
                "ce_iv": getattr(ce.get(s), "iv", None), "pe_iv": getattr(pe.get(s), "iv", None)} for s in strikes}
    tot = lambda k: sum(r[k] or 0 for r in rows.values())  # noqa: E731
    atm = min(strikes, key=lambda s: abs(s - snap.spot)) if strikes and snap.spot else None
    ivs = [v for v in ((rows[atm]["ce_iv"], rows[atm]["pe_iv"]) if atm is not None else ()) if v]
    return {"t": snap.captured_ms, "spot": snap.spot, "atm": atm, "rows": rows,
            "pcr_oi": round(tot("pe_oi") / tot("ce_oi"), 3) if tot("ce_oi") else None,
            "pcr_vol": round(tot("pe_vol") / tot("ce_vol"), 3) if tot("ce_vol") else None,
            "atm_iv": round(sum(ivs) / len(ivs), 2) if ivs else None,
            "provenance": getattr(getattr(snap, "provenance", None), "value", None)}


def buildup(d_price: float | None, d_oi: float | None) -> str | None:
    if d_price is None or d_oi is None or d_oi == 0:
        return None
    if d_oi > 0:
        return "LONG BUILD-UP" if d_price > 0 else "SHORT BUILD-UP" if d_price < 0 else "OI ADDED, PRICE FLAT"
    return "SHORT COVERING" if d_price > 0 else "LONG UNWINDING" if d_price < 0 else "OI CUT, PRICE FLAT"


PCR_KEEP = 6000            # every snapshot's PCR (DhanHQ allows one chain call per 3 s): a full day per expiry
PCR_INTERVALS_S = (0, 15, 30, 60, 180, 300, 900)


class ChainHistory:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self.pcr: dict[tuple[str, str], list[dict[str, Any]]] = {}     # one point per snapshot, not thinned

    def reset(self) -> None:
        with self.lock:
            self.data.clear()
            self.pcr.clear()

    def pcr_view(self, u: str, expiry: str | None = None, interval_s: int = 0) -> dict[str, Any]:
        """PCR at every option-chain snapshot, or the last value in each interval (0 = every snapshot)."""
        with self.lock:
            keys = sorted(k for k in self.pcr if k[0] == u)
            if not keys:
                return {"underlying": u, "available": False, "points": [], "expiries": [],
                        "note": "No option chain snapshots in this run yet.", "decision_use": False}
            exp = expiry if (u, expiry) in self.pcr else keys[0][1]
            pts = list(self.pcr[(u, exp)])
            expiries = [e for _u, e in keys]
        if interval_s:
            b: dict[int, dict] = {}
            for x in pts:
                b[x["t"] // (interval_s * 1000)] = x
            out = [{**x, "t": k * interval_s * 1000} for k, x in sorted(b.items())]
        else:
            out = pts
        gaps = [b["t"] - a["t"] for a, b in zip(pts, pts[1:])]
        return {"underlying": u, "expiry": exp, "expiries": expiries, "available": True, "interval_s": interval_s,
                "points": out, "snapshots": len(pts),
                "median_gap_s": round(statistics.median(gaps) / 1000, 1) if gaps else None,
                "last": pts[-1], "decision_use": False,
                "note": "PCR (OI) = total put OI / total call OI across the chain DhanHQ returns; PCR (volume) likewise."}

    def add(self, snap) -> None:  # noqa: ANN001
        if not snap.rows:
            return
        key = (snap.underlying, snap.expiry)
        with self.lock:
            xs = self.data.setdefault(key, [])
            s = _summ(snap)
            ps = self.pcr.setdefault(key, [])
            if not ps or s["t"] > ps[-1]["t"]:
                ps.append({"t": s["t"], "pcr_oi": s["pcr_oi"], "pcr_vol": s["pcr_vol"], "spot": s["spot"]})
                if len(ps) > PCR_KEEP:
                    del ps[: len(ps) - PCR_KEEP]
            if len(xs) >= 2 and xs[-1]["t"] - xs[-2]["t"] < SAMPLE_MS:
                xs[-1] = s                                # the newest point is still inside its minute: refresh it
            else:
                xs.append(s)
            if len(xs) > MAX_SAMPLES:
                del xs[1:len(xs) - MAX_SAMPLES + 1]      # never drop the baseline (first snapshot)

    # ---------------------------------------------------------------- views
    def view(self, u: str, expiry: str | None = None) -> dict[str, Any]:
        with self.lock:
            keys = sorted(k for k in self.data if k[0] == u)
            if not keys:
                return {"underlying": u, "available": False, "decision_use": False,
                        "note": "No option chain snapshots in this run yet."}
            exp = expiry if (u, expiry) in self.data else keys[0][1]
            xs = list(self.data[(u, exp)])
            term = [{"expiry": e, "atm_iv": self.data[(u, e)][-1]["atm_iv"], "atm": self.data[(u, e)][-1]["atm"]}
                    for _u, e in keys]
        first, last = xs[0], xs[-1]
        return {"underlying": u, "expiry": exp, "available": True, "decision_use": False,
                "samples": len(xs), "from_ms": first["t"], "to_ms": last["t"], "provenance": last["provenance"],
                "oi_change": oi_change(first, last), "unusual_volume": unusual_volume(xs),
                "pcr": pcr_series(xs), "iv": iv_view(xs, term),
                "baseline_note": "Changes are since the first option-chain snapshot of this run, not since the previous day."}


def oi_change(first: dict, last: dict) -> list[dict[str, Any]]:
    out = []
    for s, r in sorted(last["rows"].items()):
        b = first["rows"].get(s, {})
        row: dict[str, Any] = {"strike": s, "atm": s == last["atm"]}
        for side in ("ce", "pe"):
            oi, oi0 = r[f"{side}_oi"], b.get(f"{side}_oi")
            px, px0 = r[f"{side}_ltp"], b.get(f"{side}_ltp")
            d_oi = None if oi is None or oi0 is None else oi - oi0
            d_px = None if px is None or px0 is None else round(px - px0, 2)
            row.update({f"{side}_oi": oi, f"{side}_oi_chg": d_oi,
                        f"{side}_oi_chg_pct": round(d_oi / oi0 * 100, 2) if d_oi is not None and oi0 else None,
                        f"{side}_ltp_chg": d_px, f"{side}_buildup": buildup(d_px, d_oi)})
        out.append(row)
    return out


def unusual_volume(xs: list[dict]) -> dict[str, Any]:
    if len(xs) < MIN_INTERVALS + 2:
        return {"status": "INSUFFICIENT HISTORY", "flags": [],
                "note": f"Needs at least {MIN_INTERVALS + 1} one-minute volume intervals; this run has {max(0, len(xs) - 1)}."}
    flags = []
    last, prev = xs[-1], xs[-2]
    for s, r in last["rows"].items():
        for side in ("ce", "pe"):
            k = f"{side}_vol"
            incs = []
            for a, b in zip(xs, xs[1:]):
                va, vb = a["rows"].get(s, {}).get(k), b["rows"].get(s, {}).get(k)
                if va is not None and vb is not None and vb >= va:
                    incs.append(vb - va)
            cur = None if r.get(k) is None or prev["rows"].get(s, {}).get(k) is None else r[k] - prev["rows"][s][k]
            if cur is None or len(incs) < MIN_INTERVALS:
                continue
            med = statistics.median(incs[:-1]) if len(incs) > 1 else 0
            if cur > 0 and med > 0 and cur >= UNUSUAL_MULT * med:
                flags.append({"strike": s, "kind": side.upper(), "interval_volume": cur, "median_interval": med,
                              "multiple": round(cur / med, 1)})
    return {"status": "OK", "flags": sorted(flags, key=lambda f: -f["multiple"])[:12], "rule":
            f"Latest one-minute volume at least {UNUSUAL_MULT:g}× that strike's median one-minute volume today."}


def _slope(points: list[tuple[int, float]]) -> float | None:
    if len(points) < 3:
        return None
    t0 = points[0][0]
    xs = [(t - t0) / 3_600_000 for t, _ in points]
    ys = [v for _, v in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    return None if den == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def pcr_series(xs: list[dict]) -> dict[str, Any]:
    pts = [{"t": x["t"], "pcr_oi": x["pcr_oi"], "pcr_vol": x["pcr_vol"]} for x in xs]
    recent = [(x["t"], x["pcr_oi"]) for x in xs if x["pcr_oi"] is not None and x["t"] >= xs[-1]["t"] - 30 * 60_000]
    sl = _slope(recent)
    trend = None if sl is None else "RISING" if sl > 0.05 else "FALLING" if sl < -0.05 else "FLAT"
    return {"points": pts, "trend_30m": trend, "slope_per_hour": None if sl is None else round(sl, 3),
            "first": xs[0]["pcr_oi"], "last": xs[-1]["pcr_oi"]}


def iv_view(xs: list[dict], term: list[dict]) -> dict[str, Any]:
    ivs = [x["atm_iv"] for x in xs if x["atm_iv"] is not None]
    cur = ivs[-1] if ivs else None
    pct = None
    if cur is not None and len(ivs) >= 10:
        pct = round(sum(1 for v in ivs if v <= cur) / len(ivs) * 100, 1)
    rng = (min(ivs), max(ivs)) if ivs else (None, None)
    return {"points": [{"t": x["t"], "atm_iv": x["atm_iv"]} for x in xs], "current": cur,
            "session_percentile": pct, "session_rank": (round((cur - rng[0]) / (rng[1] - rng[0]) * 100, 1)
                                                        if cur is not None and rng[1] and rng[1] > rng[0] and len(ivs) >= 10 else None),
            "term_structure": term,
            "rank_252d": {"status": "INSUFFICIENT HISTORY",
                          "note": "IV rank and percentile over a year need 252 days of stored ATM IV; the session values above use today only."}}
