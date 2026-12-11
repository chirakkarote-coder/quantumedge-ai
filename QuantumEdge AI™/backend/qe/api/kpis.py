"""Summary-ribbon KPI contract (Master UI Specification v2.0, sections 2, 3.2 and 15).

One authoritative definition per KPI, computed on the backend from the engines' current state; the
frontend only renders. Every KPI carries its unit, timestamp, provenance and a definition. A KPI
with no permitted data source, or one not computed yet, is returned as UNAVAILABLE / NOT COMPUTED
with the reason: never a fabricated or substituted value, and missing data is never shown as zero.

Ribbons: "global" (Level 1, always visible), one per main tab (Level 2) and one per subtab (Level 3,
matched by subtab name; a subtab without its own list shows its tab's list in another order).
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable

STALE_MS = 15_000          # live data older than this is flagged stale

PROV = ("REAL", "DERIVED", "ESTIMATED", "PROXY", "STATIC", "UNAVAILABLE", "NOT COMPUTED")


def _k(key: str, label: str, value: Any = None, *, unit: str = "", status: str = "REAL", tone: str = "",
       sub: str | None = None, ts: int | None = None, spark: list[float] | None = None, hint: str = "",
       meter: float | None = None, raw: Any = None, drill: str | None = None) -> dict[str, Any]:
    return {"key": key, "label": label, "value": value, "unit": unit, "status": status, "tone": tone, "sub": sub,
            "ts_ms": ts, "spark": spark, "hint": hint, "meter": meter, "raw": raw, "drill": drill}


def _na(key: str, label: str, why: str, status: str = "UNAVAILABLE", drill: str | None = None) -> dict[str, Any]:
    return _k(key, label, None, status=status, tone="muted", sub=status.title(), hint=why, drill=drill)


def _f(x: Any, nd: int = 1) -> str:
    if x is None:
        return "—"
    return f"{x:,.{nd}f}"


def _big(x: float | None) -> str:
    if x is None:
        return "—"
    a = abs(x)
    for d, sfx in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= d:
            return f"{x / d:+.1f}{sfx}"
    return f"{x:+.1f}" if a < 100 else f"{x:+.0f}"


def _tone(x: float | None, eps: float = 0.0) -> str:
    if x is None:
        return "muted"
    return "pos" if x > eps else "neg" if x < -eps else ""


class KpiContext:
    """Lazily computes the KPIs a ribbon asks for, from one platform snapshot."""

    def __init__(self, p: Any, info: dict, u: str, breadth: Callable[[], dict] | None = None,
                 backtest: Callable[[], dict | None] | None = None, context: Callable[[], dict] | None = None,
                 last_chain: Callable[[str], dict | None] | None = None,
                 news: Callable[[], dict] | None = None,
                 iv_rank: Callable[[str, float | None], dict] | None = None,
                 last_index: Callable[[str], dict | None] | None = None) -> None:
        self.p, self.info, self.u = p, info or {}, u
        self._last_index = last_index
        self._last_chain, self._news, self._iv_rank = last_chain, news, iv_rank
        self.now = getattr(p, "now_ms", 0) or 0
        self._breadth, self._backtest, self._context = breadth, backtest, context
        self.live = self.info.get("mode") == "live"

    # ------------------------------------------------------------------ helpers
    def stale(self, ts: int | None) -> bool:
        return bool(self.live and ts and self.now - ts > STALE_MS)

    def feat(self, u: str | None = None) -> dict:
        return ((self.p.latest_features.get(u or self.u) or {}).get("ctx")) or {}

    def closes(self, iid: str, n: int = 60) -> list[float]:
        s = self.p.candles.get(iid, 1)
        if s is None:
            return []
        return [c.close for c in list(s.closed)[-n:] if c.close is not None]

    def day_open(self, iid: str) -> float | None:
        s = self.p.candles.get(iid, 1)
        if s is None:
            return None
        bar = s.closed[0] if s.closed else s.current
        return bar.open if bar is not None else None

    def regime(self, u: str | None = None) -> dict:
        return self.p.latest_regime.get(u or self.u) or {}

    def intel(self, u: str | None = None) -> dict:
        st = self.p.intel.u.get(u or self.u)
        return (st.last if st else None) or {}

    def live_stalled_s(self) -> float | None:
        """Seconds of real time since the newest record, when live mode has had no data for over 30 s (else None).
        11 Dec 2026: the recorder could not connect, the engine clock stood still, and the tiles read LIVE, 0.0 s."""
        lw = self.info.get("last_received_wall")
        if not self.live or not lw or self.info.get("state") not in ("RUNNING", "WAITING"):
            return None
        gap = time.time() - lw
        if gap <= 30:
            return None
        try:
            from ..datalib import market_hours as mh
            if mh.status().get("state") != "OPEN":     # no ticks expected outside the session
                return None
        except Exception:  # noqa: BLE001
            return None
        return gap

    # ------------------------------------------------------------------ KPIs
    def get(self, key: str) -> dict[str, Any]:
        m = re.match(r"^px:(\w+)$", key)
        if m:
            return self.price(m.group(1))
        fn = getattr(self, "k_" + key, None)
        if fn is None:
            return _na(key, key, "Unknown KPI", "NOT COMPUTED")
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - one bad KPI must not break a ribbon
            return _na(key, key, f"Could not compute: {type(e).__name__}", "NOT COMPUTED")

    def price(self, u: str) -> dict[str, Any]:
        iid = f"NSE_IDX_{u}"
        o = self.p.cvmd.latest.get(iid)
        if o is None or o.ltp is None:
            row = next((r for r in _extra(self.p) if r["name"] == u), None)
            if row and row.get("ltp") is not None:
                return _k(f"px:{u}", _LABEL.get(u, u), _f(row["ltp"], 2), status=row.get("provenance", "REAL"),
                          sub=(f"{row['change_pct']:+.2f}% today" if row.get("change_pct") is not None else None),
                          tone=_tone(row.get("change_pct")), ts=row.get("receive_ms"),
                          hint="DhanHQ index quote; change from this session's first tick. Display only.")
            lv = None
            if self._last_index is not None:
                try:
                    lv = self._last_index(u)
                except Exception:  # noqa: BLE001
                    lv = None
            if lv and lv.get("value") is not None:
                # 10 Dec 2026 (Manoj): when the running session has no tick for this index, show the newest REAL
                # value on disk with its time and source, never NO DATA. Marked LAST AVAILABLE, not live.
                from datetime import datetime, timedelta, timezone
                when = datetime.fromtimestamp(lv["ms"] / 1000, timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %H:%M")
                pct = lv.get("change_pct")
                return _k(f"px:{u}", _LABEL.get(u, u), _f(lv["value"], 2), status="LAST AVAILABLE",
                          sub=(f"{pct:+.2f}% · " if pct is not None else "") + f"as of {when} IST",
                          tone=_tone(pct), ts=lv["ms"], raw=lv["value"],
                          hint=f"Not in the running session. Last real value from {lv['source']}. Display only.")
            return _na(f"px:{u}", _LABEL.get(u, u), "Not in this session's DhanHQ feed and no saved value on disk")
        first = self.day_open(iid)
        chg = (o.ltp - first) if first else None
        pct = (chg / first * 100) if first else None
        return _k(f"px:{u}", _LABEL.get(u, u), _f(o.ltp, 2), status=o.provenance.value,
                  sub=(f"{chg:+,.1f} ({pct:+.2f}%)" if chg is not None else None), tone=_tone(chg),
                  ts=o.receive_ms, spark=self.closes(iid), raw=o.ltp,
                  hint="DhanHQ index last traded price. Change is from the day's first 1-minute open.",
                  drill="market:Indian Markets")

    def k_vix(self) -> dict[str, Any]:
        r = self.price("INDIAVIX")
        r.update(key="vix", label="India VIX")
        if r["status"] != "UNAVAILABLE":
            r["tone"] = "neg" if r["tone"] == "pos" else "pos" if r["tone"] == "neg" else r["tone"]   # rising VIX = risk-off
        return r

    def k_trend(self) -> dict[str, Any]:
        r = self.regime()
        d = (r.get("dimensions") or {}).get("direction")
        if not d:
            return _na("trend", "Trend", "No regime evaluation yet (first closed 5-minute bar)")
        return _k("trend", "Trend", d.replace("_", " ").title(), status="DERIVED",
                  tone="pos" if "BULL" in d else "neg" if "BEAR" in d else "", ts=r.get("as_of_ms"),
                  sub=f"D {_f(r.get('composite_D'), 1)}", hint="Direction dimension of the rule regime classifier.",
                  drill="ai:Regime Engine")

    def k_vwap(self) -> dict[str, Any]:
        c = self.feat()
        if c.get("vwap") is None or c.get("close") is None:
            return _na("vwap", "vs VWAP", "VWAP needs futures volume for the session")
        d = c["close"] - c["vwap"]
        return _k("vwap", "vs VWAP", f"{d:+,.1f}", unit="pts", status="PROXY", tone=_tone(d),
                  sub=f"VWAP {_f(c['vwap'], 1)}", hint="Index minus VWAP; VWAP uses futures volume (index has none).")

    def k_regime(self) -> dict[str, Any]:
        r = self.regime()
        if not r.get("regime_code"):
            return _na("regime", "Market regime", "No regime evaluation yet", drill="ai:Regime Engine")
        name = r.get("regime_name", "")
        return _k("regime", "Market regime", name, status="DERIVED", sub=f"REG{r['regime_code']:02d} · {r.get('status', '')}",
                  tone="pos" if r["regime_code"] in (1, 2, 3, 4, 5, 6, 18) else "neg" if r["regime_code"] in (7, 8, 9, 10, 11, 12, 19) else "",
                  ts=r.get("as_of_ms"), hint="Rule classifier rule-1.0.0 (controls the trade gates).", drill="ai:Regime Engine")

    def k_regime_score(self) -> dict[str, Any]:
        r = self.regime()
        if r.get("composite_D") is None:
            return _na("regime_score", "Regime score D", "No regime evaluation yet")
        D = r["composite_D"]
        return _k("regime_score", "Regime score D", f"{D:+.1f}", status="DERIVED", tone=_tone(D, 10),
                  meter=(D + 100) / 200, ts=r.get("as_of_ms"), sub="−100…+100, not a probability",
                  hint="Composite directional evidence of the rule classifier.")

    def k_confidence(self) -> dict[str, Any]:
        r = self.regime()
        if r.get("confidence") is None:
            return _na("confidence", "AI confidence", "No regime evaluation yet")
        c = r["confidence"]
        return _k("confidence", "AI confidence", f"{c:.2f}", status="DERIVED", meter=c, sub=r.get("confidence_band"),
                  tone="pos" if c >= 0.65 else "warn" if c >= 0.4 else "neg", ts=r.get("as_of_ms"),
                  hint="Regime confidence (agreement × coverage × quality). A score, NOT a calibrated probability; 0.65 gates trades.")

    def k_transition(self) -> dict[str, Any]:
        i = self.intel()
        if not i:
            return _na("transition", "Transition", "Early-transition engine has not run yet", drill="ai:Early Transition Intelligence (advisory)")
        t = i.get("transition_score")
        stage = i.get("transition_stage", "NONE")
        return _k("transition", "Transition", "No transition" if stage == "NONE" else stage.title(), status="DERIVED",
                  sub=f"score {_f(t, 0)} · advisory", tone="warn" if stage not in ("NONE", "FAILED TRANSITION") else "",
                  ts=i.get("ts_ms"), hint="Regime spec v1.0 transition stage (advisory, not validated).",
                  drill="ai:Early Transition Intelligence (advisory)")

    def _lvl(self, name: str, label: str) -> dict[str, Any]:
        i = self.intel()
        v = i.get(f"{name}_score")
        if v is None:
            return _na(name, label, "Not enough past readings yet (needs 20)" if i else "Engine has not run yet")
        return _k(name, label, f"{v:+.0f}", status="DERIVED", tone=_tone(v, 20), meter=(v + 100) / 200, ts=i.get("ts_ms"),
                  sub=f"coverage {(i.get('levels') or {}).get(name, {}).get('coverage', 0):.0%}",
                  hint="Advisory evidence level (−100…+100). Unavailable inputs are re-weighted away.",
                  drill="ai:Early Transition Intelligence (advisory)")

    def k_micro(self) -> dict[str, Any]:
        return self._lvl("micro", "Micro")

    def k_trading(self) -> dict[str, Any]:
        return self._lvl("trading", "Trading")

    def k_macro(self) -> dict[str, Any]:
        return self._lvl("macro", "Macro")

    def k_coverage(self) -> dict[str, Any]:
        i = self.intel()
        if not i:
            return _na("coverage", "Evidence coverage", "Engine has not run yet")
        c = i.get("evidence_coverage") or 0
        return _k("coverage", "Evidence coverage", f"{c:.0%}", status="DERIVED", meter=c,
                  tone="pos" if c >= 0.7 else "warn" if c >= 0.5 else "neg", ts=i.get("ts_ms"),
                  hint="Share of the spec's evidence weight that has data (delta, breadth, sector, FII are unavailable).")

    def vol_vs_history(self) -> dict[str, Any] | None:
        """Today's mean 1-minute true range (as % of price) so far, ranked against the same minutes of the last
        20 trading days in the DhanHQ 1-minute history. Real data on both sides; used while the regime
        classifier's ATR percentile is still warming up (it needs 14 five-minute bars, i.e. until ~10:25)."""
        hist_fn = getattr(getattr(self.p, "ofv", None), "history", None)
        s = self.p.candles.get(f"NSE_IDX_{self.u}", 1) if getattr(self.p, "candles", None) is not None else None
        if hist_fn is None or s is None:
            return None
        closed = [c for c in list(s.closed) if None not in (c.high, c.low, c.close)]
        if len(closed) < 10:
            return None
        o0 = closed[0].start_ms - ((closed[0].start_ms // 60_000 - 555 + 330) % 1440) * 60_000   # 09:15 IST that day
        bars = {int((c.start_ms - o0) // 60_000): (c.high, c.low, c.close) for c in closed}
        ks = sorted(k for k in bars if 1 <= k < 375 and (k - 1) in bars)

        def tr(h: float, lo: float, pc: float, c: float) -> float:
            return max(h - lo, abs(h - pc), abs(lo - pc)) / c * 100
        if len(ks) < 9:
            return None
        today = sum(tr(bars[k][0], bars[k][1], bars[k - 1][2], bars[k][2]) for k in ks) / len(ks)
        try:
            sd = getattr(self.p, "session_date", None)
            days = [d for d in (hist_fn(self.u) or []) if sd is None or d.day < sd][-20:]
        except Exception:  # noqa: BLE001
            return None
        past = []
        for d in days:
            v = [tr(d.h[k], d.lo[k], d.c[k - 1], d.c[k]) for k in ks
                 if k < len(d.c) and None not in (d.h[k], d.lo[k], d.c[k - 1], d.c[k]) and d.c[k]]
            if len(v) >= len(ks) / 2:
                past.append(sum(v) / len(v))
        M = len(ks) + 1
        if len(past) < 10:
            return None
        pct = 100 * sum(1 for x in past if x <= today) / len(past)
        vb = (getattr(getattr(self.p, "cfg", None), "regime", None) or {}).get("atr_pct_percentile") or {"high": 80, "low": 20, "abnormal": 95}
        state = "ABNORMAL" if pct > vb["abnormal"] else "HIGH" if pct >= vb["high"] else "LOW" if pct <= vb["low"] else "NORMAL"
        return {"state": state, "percentile": round(pct), "days": len(past), "minutes": M, "today_pct": today}

    def k_vol_state(self) -> dict[str, Any]:
        r = self.regime()
        v = (r.get("dimensions") or {}).get("volatility")
        if not v or v == "UNKNOWN":
            fb = self.vol_vs_history()
            if fb:
                return _k("vol_state", "Volatility state", fb["state"].title(), status="DERIVED", ts=r.get("as_of_ms"),
                          tone="warn" if fb["state"] in ("HIGH", "ABNORMAL") else "", sub=f"{fb['percentile']}th pct vs {fb['days']} days",
                          meter=fb["percentile"] / 100,
                          hint=(f"Today's average 1-minute range over the first {fb['minutes']} minutes is at the "
                                f"{fb['percentile']}th percentile of the same minutes on the last {fb['days']} trading days "
                                "(DhanHQ 1-minute history). Shown while the regime classifier's ATR percentile warms up "
                                "(it needs 14 five-minute bars, about 10:25 IST)."))
            if not v:
                return _na("vol_state", "Volatility state", "No regime evaluation yet")
            return _k("vol_state", "Volatility state", "Warming up", status="DERIVED", tone="muted", ts=r.get("as_of_ms"),
                      sub="needs 14 five-minute bars",
                      hint="The regime classifier's ATR percentile needs 14 five-minute bars (about 10:25 IST), and fewer than "
                           "10 history days or 10 one-minute bars are available for the history comparison.")
        return _k("vol_state", "Volatility state", v.replace("_", " ").title(), status="DERIVED", ts=r.get("as_of_ms"),
                  tone="warn" if "HIGH" in v or "EXPAND" in v else "", hint="Volatility dimension of the regime classifier.")

    def k_liquidity(self) -> dict[str, Any]:
        c = self.feat()
        s = c.get("liquidity_state")
        if not s or str(s).upper() in ("UNKNOWN", "UNAVAILABLE"):
            ch = self.chain()
            m = (ch or {}).get("median_spread_pct")
            if m is None:
                return self._no_chain("liquidity", "Liquidity")
            return self._ck("liquidity", "Liquidity", f"{m:.2f}", unit="% spread", status="DERIVED",
                            tone="pos" if m < 1 else "warn" if m < 3 else "neg", sub="median bid–ask spread",
                            hint="Median bid–ask spread of the chain's contracts.")
        return _k("liquidity", "Liquidity", str(s).title(), status="DERIVED",
                  tone="pos" if s in ("GOOD", "NORMAL") else "warn", hint="Bid–ask spread and depth of tradeable contracts.")

    def k_oracle(self) -> dict[str, Any]:
        fl = self.p.oracle.latest(self.u)
        if not fl:
            return _na("oracle", "ORACLE 30 m", "No forecast yet", drill="ai:Forecast Center")
        f = min(fl, key=lambda v: abs((v.horizon_min or 0) - 30))
        d = f.p50 - f.spot
        return _k("oracle", f"ORACLE {int(f.horizon_min)} m", f"{d:+,.1f}", unit="pts", status="ESTIMATED", tone=_tone(d, 2),
                  sub=f"P50 {_f(f.p50, 0)} · forecast", ts=f.vintage_ms,
                  hint="Median forecast minus spot. A forecast, not an actual; uncalibrated until validated.",
                  drill="ai:Forecast Center")

    def k_forecast_error(self) -> dict[str, Any]:
        s = self.p.oracle.tracker.summary()
        h = s.get("30") or s.get("30.0") or (next(iter(s.values())) if s else None)
        if not h or not h.get("n"):
            return _na("forecast_error", "Forecast error", "No forecast has reached its horizon yet")
        return _k("forecast_error", "Forecast error", _f(h["mae_p50"], 1), unit="pts", status="DERIVED",
                  sub=f"MAE P50 · n {h['n']} · 80% cover {h['coverage_80']:.0%}",
                  tone="pos" if 0.75 <= h["coverage_80"] <= 0.85 else "warn",
                  hint="Mean absolute error of the P50 against what happened, today's forecasts.")

    # ---- options: this session's chain, else the last real chain found (stamped), never a made-up one ----
    def chain(self) -> dict | None:
        if "_chain" not in self.__dict__:
            v = None
            exps = sorted(e for (uu, e) in self.p.cvmd.chains if uu == self.u)
            if exps:
                from . import views
                v = views.options_analytics(self.p.cvmd.chains[(self.u, exps[0])], self.now)
            elif self._last_chain:
                try:
                    v = self._last_chain(self.u)
                except Exception:  # noqa: BLE001
                    v = None
            self._chain = v
        return self._chain

    def _ck(self, key: str, label: str, value: Any, **kw: Any) -> dict[str, Any]:
        v = self.chain() or {}
        if v.get("last_available"):
            kw["sub"] = (kw.get("sub") + " · " if kw.get("sub") else "") + f"last available {v.get('as_of', '')}"
            kw["hint"] = (kw.get("hint", "") + f" Source: {v.get('source')}.").strip()
            kw.setdefault("ts", v.get("as_of_ms"))
        else:
            kw.setdefault("ts", v.get("captured_ms"))
        k = _k(key, label, value, **kw)
        k["as_of_ms"] = v.get("as_of_ms") or v.get("captured_ms")
        k["last_available"] = bool(v.get("last_available"))
        return k

    def _no_chain(self, key: str, label: str, drill: str | None = None) -> dict[str, Any]:
        return _na(key, label, "No option chain in this session, none saved from earlier sessions, and no DhanHQ "
                   "token to fetch one", drill=drill)

    def k_pcr(self) -> dict[str, Any]:
        c = self.chain()
        if not c or c.get("pcr_oi") is None:
            return self._no_chain("pcr", "PCR (OI)", "options:PCR Analytics")
        v = c["pcr_oi"]
        return self._ck("pcr", "PCR (OI)", f"{v:.2f}", status="REAL", tone="pos" if v > 1.1 else "neg" if v < 0.8 else "",
                        sub="put OI ÷ call OI", hint="Put/call open-interest ratio of the nearest expiry.",
                        drill="options:PCR Analytics")

    def k_max_pain(self) -> dict[str, Any]:
        c = self.chain()
        if not c or c.get("max_pain") is None:
            return self._no_chain("max_pain", "Max pain", "options:Max Pain")
        d = (c.get("spot") or 0) - c["max_pain"] if c.get("spot") else None
        return self._ck("max_pain", "Max pain", _f(c["max_pain"], 0), status="DERIVED",
                        sub=(f"spot {d:+,.0f} pts away" if d is not None else None), drill="options:Max Pain",
                        hint="Strike where option writers' total payout at expiry is lowest (from chain OI).")

    def k_atm_iv(self) -> dict[str, Any]:
        c = self.chain()
        if not c or c.get("atm_iv") is None:
            return self._no_chain("atm_iv", "ATM IV", "options:IV Analytics")
        return self._ck("atm_iv", "ATM IV", f"{c['atm_iv']:.1f}", unit="%", status="REAL", sub=f"strike {_f(c.get('atm'), 0)}",
                        hint="Average of ATM call and put implied volatility.", drill="options:IV Analytics")

    def k_expected_move(self) -> dict[str, Any]:
        c = self.chain()
        s = (c or {}).get("atm_straddle")
        if s is None:
            return self._no_chain("expected_move", "Expected move")
        pct = s / c["spot"] * 100 if c.get("spot") else None
        return self._ck("expected_move", "Expected move", f"±{_f(s, 0)}", unit="pts", status="DERIVED",
                        sub=(f"±{pct:.2f}% to expiry" if pct else None),
                        hint="ATM straddle: the market-implied move to expiry (rough, not a probability band).")

    def _ivr(self) -> dict:
        c = self.chain()
        if not self._iv_rank:
            return {"status": "NOT COMPUTED", "why": "IV history store not connected", "days": 0, "min_days": 20}
        return self._iv_rank(self.u, (c or {}).get("atm_iv"))

    def k_iv_rank(self) -> dict[str, Any]:
        r = self._ivr()
        if r.get("status") != "DERIVED" or r.get("iv_rank") is None:
            k = _na("iv_rank", "IV rank", f"NOT COMPUTED — {r.get('why', 'historical IV series required')}. India VIX is "
                    "never substituted.", "NOT COMPUTED", drill="options:IV Analytics")
            k["sub"] = f"{r.get('days', 0)}/{r.get('min_days', 20)} days of IV"
            return k
        v = r["iv_rank"]
        word = "cheap" if v < 20 else "normal" if v < 50 else "expensive" if v < 80 else "very expensive"
        return self._ck("iv_rank", "IV rank", f"{v:.0f}", status="DERIVED", meter=v / 100,
                        tone="pos" if v < 20 else "" if v < 50 else "warn" if v < 80 else "neg",
                        sub=f"{word} · {r['lookback']}", drill="options:IV Analytics",
                        hint=f"100 × (current − min) / (max − min) of daily ATM IV, {r['lookback']} ({r['first']} to "
                             f"{r['last']}); min {r['min']:.1f}, max {r['max']:.1f}. {r['method']}. NOT VALIDATED.")

    def k_iv_pctile(self) -> dict[str, Any]:
        r = self._ivr()
        if r.get("status") != "DERIVED":
            k = _na("iv_pctile", "IV percentile", f"NOT COMPUTED — {r.get('why', '')}", "NOT COMPUTED", drill="options:IV Analytics")
            k["sub"] = f"{r.get('days', 0)}/{r.get('min_days', 20)} days of IV"
            return k
        v = r["iv_percentile"]
        return self._ck("iv_pctile", "IV percentile", f"{v:.0f}", status="DERIVED", meter=v / 100, sub=r["lookback"],
                        hint=f"Share of stored days with ATM IV below today's. {r['method']}. NOT VALIDATED.")

    def k_pop(self) -> dict[str, Any]:
        return _na("pop", "Probability of success", "NOT COMPUTED — VALIDATION PENDING. Needs a model of target-before-stop "
                   "outcomes, calibrated out of sample; strategy score and confidence are never used instead.", "NOT COMPUTED")

    def _expo(self, key: str, label: str) -> dict[str, Any]:
        c = self.chain()
        ex = (c or {}).get("exposures") or {}
        e = ex.get(key)
        if not e:
            return _na(key, label, "Needs a chain with Greeks and open interest", drill="options:Greeks Dashboard")
        k = self._ck(key, label, _big(e["gross"]).lstrip("+"), status="ESTIMATED", raw=e["gross"], drill="options:Greeks Dashboard",
                     sub=f"net {_big(e['net'])} if dealers short calls",
                     hint=f"{e['formula']}. Inputs: OI and {e['greek_source']}; multiplier {ex.get('multiplier')}; "
                          f"coverage {e.get('coverage')}. {ex.get('assumption')} Source: {ex.get('source')}. {ex.get('note')}")
        k["method"] = {"formula": e["formula"], "greek_source": e["greek_source"], "multiplier": ex.get("multiplier"),
                       "assumption": ex.get("assumption"), "source": ex.get("source"), "coverage": e.get("coverage"),
                       "call": e["call"], "put": e["put"], "net": e["net"], "gross": e["gross"]}
        return k

    def k_gex(self) -> dict[str, Any]:
        return self._expo("gex", "OI-derived gross gamma exp.")

    def k_dex(self) -> dict[str, Any]:
        return self._expo("dex", "OI-derived gross delta exp.")

    def k_vex(self) -> dict[str, Any]:
        return self._expo("vex", "OI-derived gross vanna exp.")

    def k_oi_conc(self) -> dict[str, Any]:
        c = self.chain()
        rows = [r for r in (c or {}).get("rows", []) if r.get("ce_oi") or r.get("pe_oi")]
        if not rows:
            return self._no_chain("oi_conc", "OI walls", "options:OI Analytics")
        ce = max(rows, key=lambda r: r.get("ce_oi") or 0)
        pe = max(rows, key=lambda r: r.get("pe_oi") or 0)
        return self._ck("oi_conc", "OI walls", f"{_f(pe['strike'], 0)} / {_f(ce['strike'], 0)}", status="REAL",
                        sub="max put OI / max call OI", drill="options:OI Analytics",
                        hint="Strikes with the largest put and call open interest (support / resistance zones).")

    def k_breadth(self) -> dict[str, Any]:
        b = (self._breadth() if self._breadth else {}) or {}
        if not b.get("priced"):
            return _na("breadth", "Breadth (NIFTY 50)", "Needs NIFTY 50 stock prices (DhanHQ token or a recording with stocks)",
                       drill="market:Market Breadth")
        adv, dec = b["advances"], b["declines"]
        return _k("breadth", "Breadth (NIFTY 50)", f"{adv} / {dec}", status="REAL", meter=adv / max(adv + dec, 1),
                  sub=f"advance / decline · {b.get('pct_advancing', 0):.0f}% up", tone="pos" if adv > dec else "neg" if dec > adv else "",
                  hint="NIFTY 50 constituents up vs down against previous close.", drill="market:Market Breadth")

    def k_global(self) -> dict[str, Any]:
        cx = (self._context() if self._context else {}) or {}
        row = next((r for r in cx.get("rows", []) if r.get("symbol") in ("ES=F", "^GSPC") and r.get("value") is not None), None)
        if row is None:
            return _na("global", "Global context", "Global feeds not fetched yet (Yahoo, display only)", drill="market:Global Markets")
        pct = row.get("change_pct")
        return _k("global", "Global (S&P fut)", _f(row["value"], 0), status="REAL", tone=_tone(pct),
                  sub=(f"{pct:+.2f}% · {row.get('stated_delay', '')}" if pct is not None else None),
                  hint="Context only (third-party, delayed); never a decision input.", drill="market:Global Markets")

    def _book(self) -> dict:
        return self.p.risk.book.to_dict()

    def k_paper_pnl(self) -> dict[str, Any]:
        b = self._book()
        unreal = self.p.pnl_series[-1]["unrealised"] if getattr(self.p, "pnl_series", None) else 0.0
        tot = (b.get("realised_today") or 0) + (unreal or 0)
        sp = [x.get("realised", 0) + x.get("unrealised", 0) for x in (self.p.pnl_series or [])[-60:]] if getattr(self.p, "pnl_series", None) else None
        return _k("paper_pnl", "Paper P&L today", f"₹{tot:+,.0f}", status="DERIVED", tone=_tone(tot),
                  sub=f"realised ₹{b.get('realised_today', 0):+,.0f}", spark=sp, drill="trading:Execution Overview",
                  hint="Paper trades only: realised plus marked-to-market open positions, after costs.")

    def k_open_pos(self) -> dict[str, Any]:
        n = sum(1 for t in self.p.trades.values() if t.status in ("OPEN", "EXITING", "ORDERED"))
        mx = self.p.cfg.risk["max_concurrent_positions"]
        return _k("open_pos", "Open positions", str(n), status="DERIVED", sub=f"of {mx} allowed", meter=n / max(mx, 1),
                  drill="trading:Open Positions", hint="Paper positions ordered, open or exiting.")

    def k_exposure(self) -> dict[str, Any]:
        b = self._book()
        prem = sum(o.get("premium_at_risk", 0) for o in (b.get("open") or {}).values()) if isinstance(b.get("open"), dict) else None
        if prem is None:
            prem = sum(o.premium_at_risk for o in self.p.risk.book.open.values())
        lim = self.p.risk.limits.get("premium_at_risk")
        return _k("exposure", "Premium at risk", f"₹{prem:,.0f}", status="DERIVED", meter=(prem / lim) if lim else None,
                  sub=(f"cap ₹{lim:,.0f}" if lim else None), hint="Premium paid on open paper positions.")

    def k_risk_util(self) -> dict[str, Any]:
        b = self.p.risk.book
        lim = self.p.risk.limits["daily"]
        used = max(0.0, -b.realised_today) + sum(o.risk_rupees for o in b.open.values())
        u = used / lim if lim else None
        return _k("risk_util", "Risk utilisation", f"{u:.0%}" if u is not None else "—", status="DERIVED", meter=u,
                  tone="pos" if (u or 0) < 0.5 else "warn" if (u or 0) < 0.8 else "neg",
                  sub=f"₹{used:,.0f} of ₹{lim:,.0f} daily", hint="Losses today plus open risk, against the daily loss limit.",
                  drill="risk:Risk Limits")

    def k_risk(self) -> dict[str, Any]:
        st = self.p.state.state.value
        ok, why = self.p.state.new_entries_allowed(self.u)
        ok2, why2 = self.p.risk.precheck(self.u, self.now)
        allowed = ok and ok2
        return _k("risk", "Risk permission", "Entries allowed" if allowed else "Entries blocked", status="DERIVED",
                  tone="pos" if allowed else "neg", sub=(st if allowed else (why or why2)), drill="risk:Risk Engine",
                  hint="Platform state and risk pre-check for new paper entries on this index.")

    def k_eligibility(self) -> dict[str, Any]:
        sel = next((s for s in reversed(self.p.selections) if s.get("underlying") == self.u), None)
        if sel is None:
            return _na("eligibility", "Strategy eligibility", "No strategy decision yet", drill="strategy:AI Strategy Selector")
        d = sel["decision"]
        return _k("eligibility", "Strategy eligibility", d.replace("_", " ").title(), status="DERIVED",
                  tone="pos" if d == "SELECTED" else "warn" if d.startswith("WAIT") else "",
                  sub=f"{sel.get('n_passing', 0)} of {sel.get('n_candidates', 0)} passed", ts=sel.get("ts_ms"),
                  hint="Last 5-minute strategy decision. NO TRADE is a valid decision.", drill="strategy:AI Strategy Selector")

    def _stats(self) -> dict:
        return self.p.analytics()["portfolio"]

    def k_trades(self) -> dict[str, Any]:
        s = self._stats()
        return _k("trades", "Closed trades", str(s["closed_trades"]), status="DERIVED",
                  sub="sample OK" if s["sample"] == "OK" else "under 30: inconclusive", tone="" if s["sample"] == "OK" else "warn",
                  hint="Closed paper trades in this session.", drill="learning:Trading Journal")

    def k_win_rate(self) -> dict[str, Any]:
        s = self._stats()
        if s["win_rate"] is None:
            return _na("win_rate", "Win rate", "No closed trades yet", "NOT COMPUTED")
        return _k("win_rate", "Win rate", f"{s['win_rate']:.0%}", status="DERIVED", meter=s["win_rate"],
                  sub=f"n {s['closed_trades']}", hint="Share of closed paper trades with net P&L above zero.")

    def k_expectancy(self) -> dict[str, Any]:
        s = self._stats()
        if s["expectancy"] is None:
            return _na("expectancy", "Expectancy", "No closed trades yet", "NOT COMPUTED")
        return _k("expectancy", "Expectancy", f"₹{s['expectancy']:+,.0f}", status="DERIVED", tone=_tone(s["expectancy"]),
                  sub="per trade, after costs", hint="Average net P&L per closed paper trade.")

    def k_drawdown(self) -> dict[str, Any]:
        s = self._stats()
        if not s["closed_trades"]:
            return _na("drawdown", "Max drawdown", "No closed trades yet", "NOT COMPUTED")
        return _k("drawdown", "Max drawdown", f"₹{s['max_drawdown']:,.0f}", status="DERIVED",
                  tone="neg" if s["max_drawdown"] < 0 else "", hint="Largest fall of cumulative closed P&L from its peak.")

    def k_pf(self) -> dict[str, Any]:
        s = self._stats()
        if s["profit_factor"] is None:
            return _na("pf", "Profit factor", "Needs at least one losing trade", "NOT COMPUTED")
        return _k("pf", "Profit factor", f"{s['profit_factor']:.2f}", status="DERIVED", tone="pos" if s["profit_factor"] > 1 else "neg",
                  hint="Gross wins ÷ gross losses of closed paper trades.")

    def k_exec_quality(self) -> dict[str, Any]:
        rt = self.p.realtime_check()
        f = rt["fills"]
        if not f["n"]:
            return _na("exec_quality", "Execution quality", "No paper fills yet", "NOT COMPUTED", drill="trading:Execution Analytics")
        return _k("exec_quality", "Fill quote age", f"{f['median_quote_age_ms'] / 1000:.1f}", unit="s", status="DERIVED",
                  tone="pos" if rt["ok"] else "warn", sub=f"median · max {f['max_quote_age_ms'] / 1000:.1f} s · n {f['n']}",
                  hint="Age of the quote each paper fill used: evidence fills are real-time.", drill="trading:Execution Analytics")

    def k_margin(self) -> dict[str, Any]:
        b = self.p.risk.book
        prem = sum(o.premium_at_risk for o in b.open.values())
        cap = b.capital if hasattr(b, "capital") else self._book().get("capital")
        u = prem / cap if cap else None
        return _k("margin", "Capital used", f"{u:.0%}" if u is not None else "—", status="DERIVED", meter=u,
                  tone="pos" if (u or 0) < 0.3 else "warn" if (u or 0) < 0.6 else "neg",
                  sub=f"₹{prem:,.0f} premium (paper)", drill="risk:Portfolio Dashboard",
                  hint="Paper trades buy options only, so there is no exchange margin: this is premium paid on open "
                       "positions as a share of paper capital.")

    def k_sentiment(self) -> dict[str, Any]:
        items = ((self._news() if self._news else {}) or {}).get("items") or []
        sc = [i.get("tone_score") or 0 for i in items[:40]]
        if not sc:
            return _na("sentiment", "News tone", "No headlines fetched yet (RSS, context only)", drill="market:News Intelligence")
        bull, bear = sum(1 for x in sc if x > 0), sum(1 for x in sc if x < 0)
        net = (bull - bear) / len(sc)
        word = "Bullish" if net > 0.15 else "Bearish" if net < -0.15 else "Neutral"
        return _k("sentiment", "News tone", word, status="DERIVED", tone=_tone(net, 0.15), meter=(net + 1) / 2,
                  sub=f"{bull} up · {bear} down of {len(sc)}", drill="market:News Intelligence",
                  hint="Keyword tone of the latest headlines (fixed word list, not a model). Context only.")

    def k_capital(self) -> dict[str, Any]:
        b = self._book()
        return _k("capital", "Paper capital", f"₹{b['capital']:,.0f}", status="STATIC", hint="Configured paper capital. Change it in Administration › Application Configuration.")

    # ---- backtesting (last finished job) ---------------------------------------------
    def _bt(self) -> dict | None:
        return self._backtest() if self._backtest else None

    def _btk(self, key: str, label: str, f: Callable[[dict], tuple[str, str]]) -> dict[str, Any]:
        j = self._bt()
        if not j or j.get("_none"):
            return _na(key, label, (j or {}).get("_none") or "No finished backtest yet", "NOT COMPUTED", drill="strategy:Backtesting")
        s = ((j.get("summary") or {}).get("analytics") or {}).get("portfolio") or {}
        if not s.get("closed_trades"):
            st = self._study(j)
            if st is None:
                return _na(key, label, f"Backtest {j['id']} ({j.get('total', '?')} days): the engine took no trade and the "
                           "strategy study found no testable trade either", "NOT COMPUTED", drill="strategy:Backtesting")
            if key == "bt_dd":
                return _na(key, label, "The engine took no trade in the backtest; drawdown needs a trade sequence "
                           "(the strategy-study totals are per strategy)", "NOT COMPUTED", drill="strategy:Backtesting")
            v, tone = f(st)
            return _k(key, label, v, status="ESTIMATED", tone=tone,
                      sub=f"strategy study · {st['days']} days · engine 0 trades", drill="strategy:Backtesting",
                      hint=f"The engine took no trade in backtest {j['id']}, so this pools the strategy study: every enabled "
                           f"strategy's possible trades in its own regimes on {self.u} (research only, before the engine's "
                           "other gates; ESTIMATED where spreads were modelled). Not evidence of an edge under 30 trades.")
        v, tone = f(s)
        return _k(key, label, v, status="DERIVED", tone=tone, sub=f"{'auto ' if j.get('auto') else ''}backtest {j['id']} · {j.get('total', '?')} days", drill="strategy:Backtesting",
                  hint="Last finished backtest (ESTIMATED where spreads were modelled).")

    def _study(self, j: dict) -> dict[str, Any] | None:
        """Pool of the strategy study (each strategy in its eligible regimes) for this underlying."""
        ss = ((j.get("summary") or {}).get("strategy_study") or {})
        n = wins = 0
        tot = gain = loss = 0.0
        for st in ss.get("strategies") or []:
            if not st.get("testable") or st.get("variant"):
                continue
            for un in st.get("units") or []:
                if un.get("underlying") != self.u:
                    continue
                e = un.get("eligible") or {}
                k = int(e.get("n") or 0)
                if not k:
                    continue
                n += k
                wins += round(k * (e.get("win_pct") or 0) / 100)
                t = float(e.get("total") or 0)
                tot += t
                pf = e.get("profit_factor")
                # profit factor = gains / losses; rebuild both from total and PF where possible
                if pf is None:
                    gain += max(t, 0.0)
                elif pf > 0 and pf != 1:
                    lo = t / (pf - 1)
                    gain += pf * lo
                    loss += lo
                elif pf == 0:
                    loss += -t
        if not n:
            return None
        return {"closed_trades": n, "sample": "OK" if n >= 30 else "INSUFFICIENT_SAMPLE", "win_rate": wins / n,
                "profit_factor": (gain / loss) if loss > 0 else None, "expectancy": tot / n, "max_drawdown": 0.0,
                "days": len(ss.get("days") or [])}

    def k_bt_n(self) -> dict[str, Any]:
        return self._btk("bt_n", "Sample size", lambda s: (str(s["closed_trades"]), "" if s["sample"] == "OK" else "warn"))

    def k_bt_win(self) -> dict[str, Any]:
        return self._btk("bt_win", "Win rate", lambda s: (f"{s['win_rate']:.0%}", ""))

    def k_bt_pf(self) -> dict[str, Any]:
        return self._btk("bt_pf", "Profit factor", lambda s: (_f(s["profit_factor"], 2), _tone((s["profit_factor"] or 1) - 1)))

    def k_bt_exp(self) -> dict[str, Any]:
        return self._btk("bt_exp", "Expectancy", lambda s: (f"₹{s['expectancy']:+,.0f}", _tone(s["expectancy"])))

    def k_bt_dd(self) -> dict[str, Any]:
        return self._btk("bt_dd", "Max drawdown", lambda s: (f"₹{s['max_drawdown']:,.0f}", "neg" if s["max_drawdown"] < 0 else ""))

    def k_bt_sharpe(self) -> dict[str, Any]:
        return _na("bt_sharpe", "Sharpe / Sortino / CAGR", "Not computed: backtests cover days, not a return series "
                   "long enough to annualise honestly", "NOT COMPUTED")

    # ---- data quality ------------------------------------------------------------------
    def k_data(self) -> dict[str, Any]:
        if not self.now:
            return _na("data", "Data quality", "No session running")
        h = self.p.cvmd.health(self.now)
        res = [h.get(u, {}).get("result") for u in self.p.underlyings]
        ok = all(r == "PASS" for r in res)
        mode = self.info.get("mode")
        src = {"live": "live DhanHQ", "replay": "past day", "simulate": "SYNTHETIC"}.get(mode, "—")
        bad = [u for u in self.p.underlyings if h.get(u, {}).get("result") != "PASS"]
        if bad:
            src = ", ".join(f"{_LABEL.get(u, u)}: {'no data' if 'DQ_NO_DATA' in (h.get(u, {}).get('reasons') or []) else 'check'}"
                            for u in bad) + f" · {src}"
        return _k("data", "Data quality", "Valid" if ok else "Degraded", status="DERIVED",
                  tone="pos" if ok and mode != "simulate" else "warn", sub=src, drill="system:Data Governance",
                  hint="DQ-04 gate on each index feed (freshness and validity).")

    def k_feed(self) -> dict[str, Any]:
        h = self.p.cvmd.health(self.now) if self.now else {}
        ages = [h.get(u, {}).get("age_ms") for u in self.p.underlyings if h.get(u, {}).get("age_ms") is not None]
        if not ages:
            return _na("feed", "Feed age", "No data yet")
        a = max(0.0, max(ages) / 1000)
        stalled = self.live_stalled_s()
        if stalled is not None:
            return _k("feed", "Feed age", f"{stalled:.0f}", unit="s", status="DERIVED", tone="neg", sub="no new data",
                      hint=(f"Live mode, but no new market data for {stalled:.0f} s of real time . Check the recorder in Administration › DhanHQ Administration."))
        return _k("feed", "Feed age", f"{a:.1f}", unit="s", status="DERIVED", tone="pos" if a < 5 else "warn" if a < 15 else "neg",
                  sub="live" if self.live else "session clock", hint="Age of the oldest index quote at the engine clock.")

    def k_provenance(self) -> dict[str, Any]:
        seen = sorted(getattr(self.p, "provenance_seen", []) or [])
        bad = [s for s in seen if s not in ("REAL", "DERIVED")]
        return _k("provenance", "Provenance seen", ", ".join(seen) or "—", status="DERIVED",
                  tone="warn" if bad else "pos", hint="Data labels seen in this session (REAL, ESTIMATED, SYNTHETIC...).")

    def k_gaps(self) -> dict[str, Any]:
        n = len(self.p.cvmd.gaps)
        return _k("gaps", "Feed gaps", str(n), status="DERIVED", tone="pos" if n == 0 else "warn",
                  hint="Gaps detected in the index feed this session.", drill="system:Data Governance")

    def k_system(self) -> dict[str, Any]:
        st = self.p.state.state.value
        lock = self.p.lock.engaged
        return _k("system", "System", st.replace("_", " ").title(), status="DERIVED", tone="pos" if st == "NORMAL" and lock else "neg",
                  sub="live lock ENGAGED" if lock else "LOCK CHECK FAILED", hint="Platform operating state and live-execution lock.",
                  drill="system:System Health")

    def k_mode(self) -> dict[str, Any]:
        mode = self.info.get("mode")
        day = self.info.get("replay_day")
        v = {"live": "Live", "replay": f"Past day {day or ''}".strip(), "simulate": "SYNTHETIC"}.get(mode, "None")
        stalled = self.live_stalled_s()
        if stalled is not None:
            return _k("mode", "Data source", "Live · stalled", status="REAL", tone="neg",
                      sub=f"no data for {stalled / 60:.0f} min" if stalled >= 90 else f"no data for {stalled:.0f} s",
                      hint="Live mode, but nothing new is arriving from the DhanHQ recorder. " + self.info.get("label", ""))
        return _k("mode", "Data source", v, status="SYNTHETIC" if mode == "simulate" else "REAL",
                  tone="pos" if mode == "live" else "warn" if mode == "simulate" else "", sub=self.info.get("day_source"),
                  hint=self.info.get("label", ""))


_LABEL = {"NIFTY": "NIFTY 50", "BANKNIFTY": "BANK NIFTY", "FINNIFTY": "FIN NIFTY", "MIDCPNIFTY": "MIDCAP NIFTY",
          "SENSEX": "SENSEX", "INDIAVIX": "India VIX"}


def _extra(p: Any) -> list[dict]:
    from . import views
    try:
        return views.extra_indices(p)["rows"]
    except Exception:  # noqa: BLE001
        return []


# ---------------------------------------------------------------------- ribbons
GLOBAL = ["px:NIFTY", "px:BANKNIFTY", "px:FINNIFTY", "px:MIDCPNIFTY", "vix", "regime", "regime_score", "confidence",
          "transition", "pcr", "max_pain", "iv_rank", "pop", "risk", "paper_pnl", "margin", "sentiment", "breadth", "data", "system"]

TAB = {
    "dashboard": ["trend", "breadth", "vol_state", "liquidity", "regime", "transition", "oracle", "confidence", "risk", "paper_pnl"],
    "market": ["trend", "vwap", "breadth", "vix", "liquidity", "global", "regime", "vol_state"],
    "ai": ["confidence", "oracle", "regime", "transition", "regime_score", "eligibility", "risk", "forecast_error", "coverage"],
    "options": ["pcr", "max_pain", "atm_iv", "iv_rank", "iv_pctile", "expected_move", "oi_conc", "liquidity"],
    "strategy": ["eligibility", "regime", "confidence", "risk", "trades", "win_rate", "expectancy", "pf"],
    "trading": ["paper_pnl", "open_pos", "exposure", "risk_util", "eligibility", "win_rate", "exec_quality", "risk"],
    "risk": ["capital", "paper_pnl", "risk_util", "exposure", "open_pos", "drawdown", "risk", "system"],
    "signals": ["trend", "regime_score", "confidence", "vwap", "micro", "trading", "macro", "coverage"],
    "charts": ["px:NIFTY", "px:BANKNIFTY", "trend", "vwap", "oracle", "regime"],
    "events": ["vix", "global", "vol_state", "expected_move", "regime", "risk"],
    "alerts": ["risk", "system", "data", "feed", "open_pos", "paper_pnl"],
    "learning": ["trades", "win_rate", "paper_pnl", "expectancy", "drawdown", "pf", "exec_quality", "data"],
    "research": ["bt_n", "bt_win", "bt_pf", "bt_exp", "bt_dd", "bt_sharpe", "mode"],
    "admin": ["mode", "data", "feed", "system", "provenance"],
    "system": ["data", "feed", "gaps", "provenance", "system", "mode"],
}

SUB: list[tuple[str, list[str]]] = [
    (r"Option Chain|Index Options|Stock Options", ["pcr", "max_pain", "oi_conc", "atm_iv", "expected_move", "liquidity"]),
    (r"^OI Analytics|Volume Analytics", ["oi_conc", "pcr", "max_pain", "px:{u}", "trend", "liquidity"]),
    (r"Greeks|IV Analytics", ["atm_iv", "iv_rank", "expected_move", "vol_state", "gex", "vix"]),
    (r"PCR", ["pcr", "oi_conc", "max_pain", "trend", "regime"]),
    (r"Max Pain", ["max_pain", "oi_conc", "pcr", "px:{u}", "expected_move"]),
    (r"Liquidity", ["liquidity", "atm_iv", "expected_move", "data", "feed"]),
    (r"Regime Engine|Regime Gauge|Explainable|Signal Fusion", ["regime", "regime_score", "confidence", "transition", "micro", "trading", "macro", "vol_state", "coverage"]),
    (r"Early Transition", ["transition", "micro", "trading", "macro", "coverage", "regime"]),
    (r"Forecast|ORACLE", ["oracle", "forecast_error", "confidence", "regime", "vol_state", "expected_move"]),
    (r"Ensemble|Champion", ["oracle", "forecast_error", "confidence", "coverage"]),
    (r"Scalping", ["px:{u}", "vwap", "trend", "eligibility", "open_pos", "paper_pnl", "risk"]),
    (r"Backtest|Strategy Research|Quant Research|Signal Validation", ["bt_n", "bt_win", "bt_pf", "bt_exp", "bt_dd", "bt_sharpe"]),
    (r"Strategy", ["eligibility", "regime", "confidence", "risk", "expected_move", "liquidity"]),
    (r"Position|Exit|Entry|Order|Execution|Fills|Reconciliation", ["open_pos", "paper_pnl", "exposure", "risk_util", "exec_quality", "risk"]),
    (r"Portfolio|Risk|Safety|Supervisory", ["capital", "paper_pnl", "risk_util", "exposure", "drawdown", "risk", "system"]),
    (r"Breadth|Indian Markets|Snapshot|Stocks", ["px:{u}", "breadth", "trend", "vwap", "vix", "liquidity"]),
    (r"Global|Intermarket|Economic|News|Sentiment|Event", ["global", "vix", "px:NIFTY", "px:BANKNIFTY", "regime", "vol_state"]),
    (r"Journal|Performance|Mistake|Behaviour|Learning|Trade Review|Trade Research", ["trades", "win_rate", "expectancy", "pf", "drawdown", "paper_pnl"]),
    (r"Health|Governance|Logs|Audit|Security|Release|Data Library|DhanHQ|Broker|API|Context|Replay", ["mode", "data", "feed", "gaps", "provenance", "system"]),
    (r"Chart|Indicator|Overlay|Pattern", ["px:{u}", "trend", "vwap", "regime_score", "oracle", "vol_state"]),
]


# Dashboard panels (Executive Overview, V2 layout): the same KPI definitions, grouped per panel.
PANEL = {
    "command": ["regime_score", "regime", "confidence", "transition", "eligibility", "oracle", "pop", "risk"],
    "intel": ["trend", "breadth", "sentiment", "liquidity", "vol_state", "vix", "global", "transition"],
    "options": ["pcr", "max_pain", "atm_iv", "iv_rank", "iv_pctile", "expected_move", "oi_conc", "liquidity"],
    "advanced": ["gex", "dex", "vex"],
    "health": ["trend", "regime", "breadth", "sentiment", "vol_state", "liquidity"],
    "risk": ["risk", "risk_util", "exposure", "margin", "paper_pnl", "open_pos", "capital", "data"],
}


def ribbon_keys(scope: str, u: str) -> list[str]:
    if scope == "global":
        keys = GLOBAL
    elif scope.startswith("panel:"):
        keys = PANEL.get(scope[6:], [])
    elif scope.startswith("tab:"):
        keys = TAB.get(scope[4:], [])
    elif scope.startswith("sub:"):
        name = scope[4:]
        keys = next((ks for rx, ks in SUB if re.search(rx, name, re.I)), [])
    else:
        keys = []
    return [k.replace("{u}", u) for k in keys]


def ribbon(p: Any, info: dict, scope: str, u: str, **sources: Any) -> dict[str, Any]:
    ctx = KpiContext(p, info, u, **sources)
    keys = ribbon_keys(scope, u)
    items = [ctx.get(k) for k in keys]
    for it in items:
        it["stale"] = ctx.stale(it.get("ts_ms"))
    return {"scope": scope, "underlying": u, "now_ms": ctx.now, "generated_ms": int(time.time() * 1000),
            "items": items, "decision_use": False,
            "note": "Values come from the engines; UNAVAILABLE and NOT COMPUTED are shown as such, never as zero."}


# Global ribbon split into NIFTY | BANK NIFTY columns (10 Dec 2026, Manoj): the per-index KPIs once per index,
# side by side like the rest of the app, and the account / market-wide KPIs (India VIX first) once, shared.
SPLIT_INDICES = ("NIFTY", "BANKNIFTY")
SPLIT_PER = ["px:{u}", "regime", "regime_score", "confidence", "transition", "pcr", "max_pain", "iv_rank", "pop", "risk"]
SPLIT_SHARED = ["vix", "paper_pnl", "margin", "sentiment", "breadth", "data", "system", "px:FINNIFTY", "px:MIDCPNIFTY"]


def ribbon_split(p: Any, info: dict, **sources: Any) -> dict[str, Any]:
    per: dict[str, list[dict[str, Any]]] = {}
    ctx = None
    for u in SPLIT_INDICES:
        ctx = KpiContext(p, info, u, **sources)
        items = [ctx.get(k.replace("{u}", u)) for k in SPLIT_PER]
        for it in items:
            it["stale"] = ctx.stale(it.get("ts_ms"))
        per[u] = items
    assert ctx is not None
    shared = [ctx.get(k) for k in SPLIT_SHARED]
    for it in shared:
        it["stale"] = ctx.stale(it.get("ts_ms"))
    return {"scope": "global_split", "indices": list(SPLIT_INDICES), "per": per, "shared": shared, "now_ms": ctx.now,
            "generated_ms": int(time.time() * 1000), "decision_use": False,
            "note": "Values come from the engines; UNAVAILABLE and NOT COMPUTED are shown as such, never as zero."}


# Implementation and validation status per metric (Master UI Spec v2.1 sections 18 and 24), kept separately.
# Validation is stated from evidence held in this repository, never upgraded by the UI. "Real DhanHQ" needs
# reviewed evidence from a live or recorded DhanHQ day, which this list does not yet claim for any option metric.
VERIFICATION: list[dict[str, str]] = [
    {"metric": "Index price, VWAP, EMA, RSI, MACD, ADX, ATR, Supertrend", "tier": "Primary", "status": "REAL / DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH RECORDED DATA",
     "evidence": "Unit tests; replay of recorded DhanHQ sessions; Manoj's PC shows live values (5 Dec)"},
    {"metric": "Regime score D, regime, confidence", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH RECORDED DATA",
     "evidence": "Regime engine tests and recorded-day replays; classification accuracy not yet measured"},
    {"metric": "Transition intensity (early-transition engine)", "tier": "Primary", "status": "DERIVED · advisory",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "NOT VALIDATED",
     "evidence": "Intensity, not a calibrated probability; precision/recall not measured"},
    {"metric": "ORACLE forecasts (1M/5M/15M/30M, market open)", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH RECORDED DATA",
     "evidence": "ORACLE validation page: coverage, MAE, calibration on completed forecasts"},
    {"metric": "Strategy score and selection", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH SIMULATED DATA",
     "evidence": "Strategy tests and backtests on modelled spreads; real paper outcomes still too few"},
    {"metric": "Option chain (LTP, bid/ask, OI, volume, IV, Greeks)", "tier": "Primary", "status": "REAL",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH SIMULATED DATA",
     "evidence": "Parser tests on DhanHQ response format; real-response reconciliation pending"},
    {"metric": "PCR (OI), max pain, ATM IV, expected move, OI walls", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH SIMULATED DATA",
     "evidence": "Unit tests; needs comparison against DhanHQ / NSE values for a real day"},
    {"metric": "Last available option chain (stamped)", "tier": "Primary", "status": "REAL (time-stamped)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "tests/test_last_chain.py; not yet seen on Manoj's PC"},
    {"metric": "IV rank / IV percentile", "tier": "Primary", "status": "NOT COMPUTED until 20 days stored",
     "implementation": "PARTIALLY IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Daily ATM IV store (data/iv_history); lookback disclosed; India VIX never substituted"},
    {"metric": "Probability of success (POP)", "tier": "Primary", "status": "NOT COMPUTED — VALIDATION PENDING",
     "implementation": "NOT IMPLEMENTED", "validation": "NOT APPLICABLE",
     "evidence": "Needs a calibrated target-before-stop model; no score is shown in its place"},
    {"metric": "OI-derived gross gamma exposure", "tier": "Advanced analytics", "status": "ESTIMATED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Formula, inputs and assumption shown on the tile; not dealer positioning; never a trade input"},
    {"metric": "OI-derived gross delta exposure", "tier": "Advanced analytics", "status": "ESTIMATED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY", "evidence": "As above"},
    {"metric": "OI-derived gross vanna exposure", "tier": "Advanced analytics", "status": "ESTIMATED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Vanna computed by the app (Black-Scholes, r = 0) from DhanHQ IV; not dealer positioning"},
    {"metric": "Market breadth (NIFTY 50)", "tier": "Primary", "status": "REAL",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "NOT VALIDATED",
     "evidence": "Needs NIFTY 50 stock quotes; shows 0/0 when DhanHQ returns none (seen 5 Dec)"},
    {"metric": "Global markets strip (east to west) and detail", "tier": "Context", "status": "REAL (third party, delayed)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "NOT VALIDATED",
     "evidence": "Yahoo Finance and FRED (approved 4 Dec); new symbols ASX 200, KOSPI, STI, US 10Y, Bitcoin not yet seen on Manoj's PC"},
    {"metric": "Market clocks (open, pre-open, lunch, closed, countdown)", "tier": "Context", "status": "DERIVED (regular hours)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Regular hours per exchange incl. GIFT Nifty and CME overnight sessions; IANA time-zone database (tzdata 2026.6, approved 5 Dec); NSE tile from the session engine; foreign holidays not loaded (schedules PENDING VERIFICATION)"},
    {"metric": "NSE market status per segment (QEA-MSH-001 B/C/D)", "tier": "Context", "status": "DERIVED (calendar + schedule)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "2026 holidays VERIFIED from NSE/CD/71962; every session schedule PENDING VERIFICATION (no circular read by a person yet); F&O 15:30-15:45 from 7 Dec shows UNKNOWN until verified"},
    {"metric": "Session events (pre-open, open, close, holiday)", "tier": "Context", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Once per day and segment, restart-safe, audit only (no authority); not yet seen running on Manoj's PC"},
    {"metric": "Bulk, block and large deals (QEA-MSH-001 H/I/J)", "tier": "Context", "status": "RESTRICTED",
     "implementation": "VERIFIED IMPLEMENTED (model, validation, aggregation)", "validation": "NOT APPLICABLE (no approved source)",
     "evidence": "NSE pages are RESTRICTED for automated use and virtual trading; DhanHQ has no deals. Source register in config/source_permissions.yaml"},
    {"metric": "Dark pool proxy", "tier": "Context", "status": "NOT IMPLEMENTED",
     "implementation": "NOT IMPLEMENTED", "validation": "NOT APPLICABLE",
     "evidence": "Removed by QEA-MSH-001 14.2"},
    {"metric": "Economic event radar with countdowns", "tier": "Context", "status": "REAL (official schedules)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "economic_calendar.yaml (sources checked 4 Dec) plus the expiry of the real option chain in use"},
    {"metric": "Cross-asset correlation (NIFTY vs global)", "tier": "Context", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "60-day Pearson of daily returns from Yahoo daily closes; co-movement, not cause"},
    {"metric": "Institutional flow (FII/DII, participant OI)", "tier": "Context", "status": "UNAVAILABLE",
     "implementation": "NOT IMPLEMENTED", "validation": "NOT APPLICABLE",
     "evidence": "No permitted source (NSE terms bar automated collection; not in DhanHQ)"},
    {"metric": "Sector heatmap, MCX and USDINR futures", "tier": "Context", "status": "REAL",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "DhanHQ sector indices, MCX_COMM and NSE_CURRENCY nearest futures; currency segment not yet seen on Manoj's PC"},
    {"metric": "ORACLE open-to-close clouds", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH SIMULATED DATA",
     "evidence": "Same vintages as the ORACLE fan; coverage per horizon on the Forecast accuracy table"},
    {"metric": "Early transition engine warm start", "tier": "Advisory", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "UNIT TESTED ONLY",
     "evidence": "Past-only histories from REAL sessions saved to data/regime_intel; index-only replays cannot score (no futures/chain)"},
    {"metric": "News tone", "tier": "Context", "status": "DERIVED (keyword list)",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "NOT VALIDATED",
     "evidence": "Fixed word list, not a model; context only"},
    {"metric": "Paper P&L, risk utilisation, capital used", "tier": "Primary", "status": "DERIVED",
     "implementation": "VERIFIED IMPLEMENTED", "validation": "VALIDATED WITH SIMULATED DATA",
     "evidence": "Risk engine tests; paper fills on simulated and recorded days"},
]


def verification(info: dict) -> dict[str, Any]:
    mode = (info or {}).get("mode")
    return {"rows": VERIFICATION, "session_source": {"live": "LIVE PROVIDER DATA", "replay": "RECORDED DATA",
                                                     "simulate": "SIMULATED DATA"}.get(mode, "DATA UNAVAILABLE"),
            "note": "Implementation and validation are separate. No metric is marked as validated with real DhanHQ "
                    "data until reviewed evidence from a real day exists."}
