"""Real-time commentary: plain-language reading of each analysis page, rebuilt on every request.

Each topic turns the numbers the page already shows into short sentences with a tone
(pos / neg / warn / neutral) and the time of the data they describe. It is an
interpretation of the current state, never a signal or an instruction, and it says so
when the data behind a line is missing or the sample is too small.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

IST = timezone(timedelta(hours=5, minutes=30))
TOPICS = ("market", "regime", "forecast", "evidence", "strategy", "options", "execution", "risk", "performance",
          "breadth", "intermarket", "learning", "scalping", "patterns", "context", "system", "pcr", "summary")
TITLES = {"market": "Market", "regime": "Regime", "forecast": "Forecast", "evidence": "Evidence", "strategy": "Strategy",
          "options": "Options", "execution": "Paper trading", "risk": "Risk", "performance": "Performance",
          "breadth": "Breadth", "intermarket": "Intermarket", "learning": "Learning", "scalping": "Scalping",
          "patterns": "Chart patterns", "context": "News & events", "system": "System & data", "pcr": "PCR", "summary": "Summary"}


def _t(ms: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, IST).strftime("%H:%M:%S")
    except (TypeError, ValueError, OSError):
        return "—"


def _f(v: Any, d: int = 1) -> str:
    try:
        return f"{float(v):,.{d}f}"
    except (TypeError, ValueError):
        return "—"


def L(label: str, text: str, tone: str = "neutral", ts: Any = None, codes: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"label": label, "text": text, "tone": tone}
    if ts:
        out["ts_ms"] = int(ts)
    if codes:
        out["codes"] = codes
    return out


Src = Callable[[str], Any]


_DQ_WORDS = {"DQ_NO_DATA": "no valid index tick has reached the engine in this session",
             "DQ_STALE": "the last index tick is older than 5 seconds", "DQ_OFF_TICK_LTP": "prices off the tick grid",
             "DQ_DUPLICATE": "duplicate ticks", "DQ_MISSING_PRICE": "ticks without a price",
             "DQ_NONPOSITIVE_LTP": "zero or negative prices", "DQ_UNKNOWN_INSTRUMENT": "an instrument missing from the universe"}


def _data_text(u: str, h: dict) -> str:
    res = h.get("result", "—")
    if res in ("PASS", "VALID"):
        return f"Market data {res}; last update {_f(max(0.0, (h.get('age_ms') or 0) / 1000), 1)} s before the shown time."
    why = "; ".join(_DQ_WORDS.get(r, r.replace("_", " ").lower()) + f" ({r})" for r in h.get("reasons") or []) or "no reason recorded"
    txt = f"Market data {res} for {u}: {why}. Ticks accepted {h.get('ticks_accepted', 0):,}, rejected {h.get('ticks_rejected', 0):,}"
    rr = h.get("reject_reasons") or {}
    if rr:
        txt += " (" + ", ".join(f"{k} {v:,}" for k, v in rr.items()) + ")"
    return txt + ". No regime or trade is evaluated for this index until its data passes."


def _regime(src: Src, u: str) -> tuple[list[dict], Any]:
    r = ((src("regime") or {}).get("regime") or {}).get(u)
    if not r:
        return [L("Regime", f"No regime evaluation for {u} yet: the classifier needs the first closed 5-minute bars.", "warn")], None
    ts = r.get("as_of_ms")
    D = r.get("composite_D") or 0
    dims = r.get("dimensions") or {}
    tone = "pos" if D > 0 else "neg" if D < 0 else "neutral"
    since = (r.get("previous") or {}).get("since_ms")
    from ..p05_regime.glossary import REGIME_TEXT
    code = r.get("regime_code")
    plain = REGIME_TEXT.get(code, ("", ""))[0] if code else ""
    out = [L("Regime", f"{u} is in REG{(code or 0):02d} {r.get('regime_name')}" + (f" ({plain.rstrip('.')})" if plain else "") + f", direction {str(dims.get('direction', '—')).replace('_', ' ').lower()}, "
                       f"composite score D {_f(D)}" + (f", in this regime since {_t(since)} IST" if since else "") + ".", tone, ts),
           L("Confidence", f"Confidence {_f(r.get('confidence'), 2)} ({r.get('confidence_band', '—')}); the evidence families agree "
                           f"{_f((r.get('agreement') or 0) * 100, 0)}% and cover {_f((r.get('coverage') or 0) * 100, 0)}% of the inputs. "
                           + ("Below the 0.65 trading gate, so no new trade can be authorised on this regime."
                              if (r.get("confidence") or 0) < 0.65 else "Above the 0.65 trading gate."),
             "pos" if (r.get("confidence") or 0) >= 0.65 else "warn", ts)]
    ro = r.get("remaining_opportunity") or {}
    if r.get("maturity"):
        out.append(L("Maturity", f"Move stage: {str(r['maturity']).replace('_', ' ').lower()}. It has travelled {_f(ro.get('travelled'))} points against an "
                                 f"expected range of {_f(ro.get('expected_range'))}, leaving about {_f(ro.get('points'))} points "
                                 f"({_f(ro.get('atr'), 2)} ATR).", "warn" if (ro.get("points") or 0) <= 0 else "neutral", ts))
    inv = r.get("invalidation") or {}
    if inv.get("level"):
        out.append(L("Invalidation", f"The reading is wrong if: {str(inv.get('rule', '')).lower()} at {_f(inv['level'])}.", "neutral", ts))
    if r.get("exhaustion_signs"):
        out.append(L("Exhaustion", "Signs of a tiring move: " + ", ".join(s.replace("_", " ").lower() for s in r["exhaustion_signs"]) + ".", "warn", ts))
    if r.get("conflicting"):
        out.append(L("Conflict", "Evidence against the direction: " + ", ".join(r["conflicting"]) + ".", "warn", ts))
    return out, ts


def _evidence(src: Src, u: str) -> tuple[list[dict], Any]:
    r = ((src("regime") or {}).get("regime") or {}).get(u)
    if not r:
        return [L("Evidence", "No evidence scores yet.", "warn")], None
    ts = r.get("as_of_ms")
    drivers = sorted(r.get("drivers") or [], key=lambda d: -abs(d.get("contribution") or 0))
    out = []
    if drivers:
        top = drivers[0]
        out.append(L("Main driver", f"{str(top['family']).title()} carries the most weight ({_f(top['contribution'])} of D {_f(r.get('composite_D'))}).",
                     "pos" if (top.get("contribution") or 0) > 0 else "neg", ts))
        rest = ", ".join(f"{str(d['family']).lower()} {_f(d['contribution'])}" for d in drivers[1:4])
        if rest:
            out.append(L("Other families", f"Then {rest}.", "neutral", ts))
    for e in (r.get("explanation") or [])[:4]:
        if not str(e).startswith("Limitations"):
            out.append(L("Why", str(e), "neutral", ts))
    if r.get("limitations"):
        out.append(L("Limits", f"{len(r['limitations'])} known limitation(s) reduce certainty: "
                               + ", ".join(x.replace("_", " ").lower() for x in r["limitations"][:4]) + ".", "warn", ts))
    return out, ts


def _forecast(src: Src, u: str) -> tuple[list[dict], Any]:
    d = src("regime") or {}
    fc = [f for f in (d.get("forecasts") or {}).get(u, []) if f.get("horizon") != "close"]
    if not fc:
        return [L("Forecast", "No ORACLE forecast yet.", "warn")], None
    f = min(fc, key=lambda x: abs((x.get("horizon_min") or 0) - 30))
    ts = f.get("vintage_ms")
    spot, p50 = f.get("spot"), f.get("p50")
    lean = "up" if p50 and spot and p50 > spot else "down" if p50 and spot and p50 < spot else "flat"
    c = f.get("calibrated") or {}
    cal = c.get("status") == "CALIBRATED_IN_SESSION"
    q = c if cal else f
    out = [L("Next ~{:.0f} min".format(f.get("horizon_min") or 30),
             f"Middle estimate {_f(p50)} vs spot {_f(spot)} (leaning {lean}). Likely range (P25–P75, about half the time) "
             f"{_f(q.get('p25'))} to {_f(q.get('p75'))}; wide range (P10–P90, about 8 in 10) {_f(q.get('p10'))} to {_f(q.get('p90'))}"
             + (f", rescaled by k {_f(c.get('k'), 2)} from today's results." if cal else
                f"; not yet rescaled ({c.get('n', 0)} of {c.get('needed', 20)} forecasts checked)."),
             "pos" if lean == "up" else "neg" if lean == "down" else "neutral", ts)]
    acc = (d.get("forecast_accuracy") or {}).get(str(int(f.get("horizon_min") or 30))) or {}
    if acc.get("n"):
        cov = acc.get("coverage_80") or 0
        verdict = ("about right" if 0.75 <= cov <= 0.85 else "too wide (over-cautious)" if cov > 0.85 else "too narrow (over-confident)")
        txt = (f"Over {acc['n']} past forecasts at this horizon the raw 80% band caught {_f(cov * 100, 0)}% of outcomes: "
               f"{verdict}. Typical miss of the middle estimate {_f(acc.get('mae_p50'))} points.")
        if acc.get("n_cal"):
            txt += (f" Calibrated bands ({acc['n_cal']} checked) caught {_f(acc['coverage_80_cal'] * 100, 0)}% (80% band) and "
                    f"{_f(acc['coverage_50_cal'] * 100, 0)}% (50% band), average width {_f(acc.get('width_80_cal'), 0)} vs raw {_f(acc.get('width_80_raw_same'), 0)} points.")
        out.append(L("Track record", txt, "pos" if 0.75 <= cov <= 0.85 else "warn", ts))
    out.append(L("Status", f"Forecasts are {str(f.get('status', 'UNCALIBRATED')).lower()}: treat them as a range, not a target.", "warn", ts))
    return out, ts


def _strategy(src: Src, u: str) -> tuple[list[dict], Any]:
    s = src("strategy") or {}
    sel = [x for x in s.get("selections") or [] if x.get("underlying") == u]
    if not sel:
        return [L("Strategy", f"No strategy selection for {u} yet.", "neutral")], None
    last = sel[-1]
    ts = last.get("ts_ms")
    dec = str(last.get("decision", "—"))
    best = last.get("best") or {}
    out = [L("Decision", f"At {_t(ts)} IST the selector decided {dec.replace('_', ' ').lower()} for {u} in {last.get('regime_name')}: "
                         f"{last.get('n_passing', 0)} of {last.get('n_candidates', 0)} candidate strategies passed the gates"
                         + (f"; best is {best.get('strategy_name') or best.get('strategy_id')}." if best else "."),
             "pos" if best else "neutral", ts)]
    codes = list(last.get("no_trade_reasons") or []) + list(last.get("failed_gates") or [])
    if codes:
        out.append(L("Why not", "Blocked by:", "warn", ts, codes=codes[:6]))
    cands = (s.get("candidates") or {}).get(u) or []
    if cands:
        names = ", ".join(sorted({c.get("strategy_name") or c.get("strategy_id") for c in cands})[:4])
        out.append(L("Candidates", f"Strategies that fit the current regime: {names}.", "neutral", ts))
    recent = sel[-10:]
    trades = sum(1 for x in recent if x.get("best"))
    out.append(L("Recent", f"In the last {len(recent)} selections, {trades} produced a proposal.", "neutral", ts))
    return out, ts


def _options(src: Src, u: str) -> tuple[list[dict], Any]:
    o = src(f"options:{u}") or {}
    ch = (o.get("chains") or [])
    if not ch:
        return [L("Options", f"No option chain for {u} yet.", "warn")], None
    c = ch[0]
    ts = src("now_ms")
    spot, pcr = c.get("spot"), c.get("pcr_oi")
    out = []
    if pcr is not None:
        read = ("puts outweigh calls: writers expect support below (often read as bullish)" if pcr > 1.2 else
                "calls outweigh puts: writers expect resistance above (often read as bearish)" if pcr < 0.8 else "balanced positioning")
        out.append(L("PCR", f"Put-call ratio by OI {_f(pcr, 2)} for the {c.get('expiry')} expiry: {read}.",
                     "pos" if pcr > 1.2 else "neg" if pcr < 0.8 else "neutral", ts))
    if c.get("max_pain") and spot:
        gap = spot - c["max_pain"]
        out.append(L("Max pain", f"Max pain {_f(c['max_pain'], 0)}, spot is {_f(abs(gap))} points {'above' if gap > 0 else 'below'} it; "
                                 "near expiry prices often drift toward it, far from expiry it matters little.", "neutral", ts))
    if c.get("atm_iv") is not None:
        out.append(L("Volatility", f"ATM IV {_f(c['atm_iv'])}%; the ATM straddle costs {_f(c.get('atm_straddle'))}, so options price a move of "
                                   f"about ±{_f(c.get('expected_move_straddle'))} points to expiry. Skew {_f(c.get('skew_2step'), 2)} "
                                   f"({'puts dearer: demand for downside protection' if (c.get('skew_2step') or 0) > 0 else 'calls dearer'}).",
                     "neutral", ts))
    if c.get("median_spread_pct") is not None:
        sp = c["median_spread_pct"]
        out.append(L("Liquidity", f"Median bid-ask spread {_f(sp, 2)}% near ATM: {'tight' if sp < 0.5 else 'acceptable' if sp < 1 else 'wide, fills cost more'}.",
                     "pos" if sp < 0.5 else "neutral" if sp < 1 else "warn", ts))
    h = src(f"options_history:{u}") or {}
    pts = (h.get("pcr") or {}).get("points") or []
    if len(pts) >= 2:
        a, b = pts[max(0, len(pts) - 31)], pts[-1]
        d = (b.get("pcr_oi") or 0) - (a.get("pcr_oi") or 0)
        out.append(L("PCR trend", f"PCR moved {'+' if d >= 0 else ''}{_f(d, 2)} since {_t(a['t'])} IST "
                                  f"({'put writing building' if d > 0.02 else 'call writing building' if d < -0.02 else 'little change'}).",
                     "pos" if d > 0.02 else "neg" if d < -0.02 else "neutral", b.get("t")))
    rows = [r for r in (h.get("oi_change") or []) if r.get("atm")] or (h.get("oi_change") or [])[:0]
    for r in rows[:1]:
        out.append(L("ATM build-up", f"At the ATM strike {_f(r['strike'], 0)}: calls show {str(r.get('ce_buildup') or '—').lower()}, "
                                     f"puts show {str(r.get('pe_buildup') or '—').lower()} since the session's first snapshot.", "neutral", ts))
    return out, ts


def _risk(src: Src, u: str) -> tuple[list[dict], Any]:
    st = src("status") or {}
    ts = st.get("now_ms")
    risk, lim = st.get("risk") or {}, st.get("risk_limits") or {}
    used = max(0.0, -(st.get("daily_pnl") or 0.0))
    daily = lim.get("daily") or 0
    out = [L("Platform", f"Risk state {((st.get('platform') or {}).get('state') or '—')}; live execution "
                         f"{'locked' if st.get('live_lock') == 'ENGAGED' else 'LOCK CHECK FAILED'}.",
             "pos" if (st.get("platform") or {}).get("state") == "NORMAL" else "neg", ts),
           L("Daily loss", f"Used ₹{_f(used, 0)} of the ₹{_f(daily, 0)} daily limit ({_f(used / daily * 100 if daily else 0, 0)}%).",
             "pos" if not daily or used / daily < 0.5 else "warn" if used / daily < 0.9 else "neg", ts),
           L("Exposure", f"{risk.get('open_positions', 0)} open position(s) of {st.get('max_positions', '—')} allowed; open risk ₹{_f(risk.get('open_risk'), 0)} "
                         f"against ₹{_f(lim.get('R_trade'), 0)} per trade.", "neutral", ts)]
    if risk.get("consecutive_losses"):
        out.append(L("Streak", f"{risk['consecutive_losses']} losing trade(s) in a row; a cooldown starts after 3.", "warn", ts))
    if (risk.get("cooldown_until_ms") or 0) > (ts or 0):
        out.append(L("Cooldown", f"New entries paused until {_t(risk['cooldown_until_ms'])} IST.", "warn", ts))
    return out, ts


def _execution(src: Src, u: str) -> tuple[list[dict], Any]:
    e = src("execution") or {}
    ts = src("now_ms")
    pnl = (e.get("pnl_series") or [{}])[-1]
    pos = [p for p in e.get("positions") or [] if p.get("status") in (None, "OPEN")]
    out = [L("P&L", f"Paper P&L today ₹{_f(pnl.get('total'), 0)} (realised ₹{_f(pnl.get('realised'), 0)}, open ₹{_f(pnl.get('unrealised'), 0)}).",
             "pos" if (pnl.get("total") or 0) > 0 else "neg" if (pnl.get("total") or 0) < 0 else "neutral", pnl.get("t") or ts),
           L("Positions", f"{len(pos)} open paper position(s); {len(e.get('orders') or [])} order(s) and {len(e.get('fills') or [])} fill(s) this session.",
             "neutral", ts)]
    if e.get("exits"):
        x = e["exits"][-1]
        out.append(L("Last exit", f"{x.get('exit_reason', 'exit').replace('_', ' ').lower()} at {_t(x.get('ts_ms'))} IST.", "neutral", x.get("ts_ms")))
    rt = e.get("realtime") or {}
    if rt:
        fl, rules = rt.get("fills") or {}, rt.get("rules") or {}
        txt = (f"Entries need option quotes at most {_f((rules.get('entry_quote_max_age_ms') or 0) / 1000, 0)} s old and exits "
               f"{_f((rules.get('exit_quote_max_age_ms') or 0) / 1000, 0)} s; stops are checked every second and P&L is marked every "
               f"{_f((rules.get('mark_every_ms') or 0) / 1000, 0)} s.")
        if fl.get("n"):
            txt += f" Across {fl['n']} fill(s) the quote was at most {_f(fl['max_quote_age_ms'] / 1000, 1)} s old."
        rc = rt.get("recheck") or {}
        if rules.get("entry_recheck_ms"):
            txt += (f" Entries are also re-checked every {_f(rules['entry_recheck_ms'] / 1000, 0)} s between 5-minute signals "
                    f"({rc.get('checks', 0)} checks, {rc.get('entered', 0)} paper entr{'y' if rc.get('entered') == 1 else 'ies'} so far; "
                    "these are unvalidated until re-tested).")
        out.append(L("Real time", txt, "pos" if rt.get("ok") else "neg", ts))
    if not e.get("orders"):
        out.append(L("Activity", "No paper orders yet: every proposal so far was stopped by a gate (see Strategy Decision).", "neutral", ts))
    return out, ts


def _performance(src: Src, u: str) -> tuple[list[dict], Any]:
    a = (src("analytics") or {}).get("analytics") or {}
    ts = src("now_ms")
    p = a.get("portfolio") or {}
    n = p.get("closed_trades") or 0
    out = []
    if not n:
        out.append(L("Trades", "No closed paper trades in this session yet, so there is nothing to measure.", "neutral", ts))
    else:
        out.append(L("Result", f"{n} closed trade(s), net ₹{_f(p.get('net_pnl'), 0)}, win rate {_f((p.get('win_rate') or 0) * 100, 0)}%, "
                               f"expectancy ₹{_f(p.get('expectancy'), 0)} per trade, worst drawdown ₹{_f(p.get('max_drawdown'), 0)}.",
                     "pos" if (p.get("net_pnl") or 0) > 0 else "neg", ts))
        if p.get("sample") != "OK":
            out.append(L("Sample", "Fewer than 30 closed trades: these numbers are not evidence of an edge yet.", "warn", ts))
    nt = a.get("no_trade") or {}
    if nt.get("count"):
        top = list((nt.get("by_reason") or {}).items())[:3]
        out.append(L("No-trade", f"{nt['count']} decisions ended in NO TRADE. Most common reasons:", "neutral", ts, codes=[k for k, _ in top]))
    return out, ts


def _breadth(src: Src, u: str) -> tuple[list[dict], Any]:
    m = src("markets") or {}
    b = m.get("breadth") or {}
    rest = m.get("rest") or {}
    if not b.get("priced"):
        why = m.get("note") or rest.get("message") or "No stock prices yet."
        return [L("Breadth", f"Breadth needs NIFTY 50 stock prices. {why}", "warn")], None
    ts = (rest.get("saved_ms") or rest.get("fetched_ms")) if rest.get("status") in ("OK", "SAVED") else src("now_ms")
    adv, dec = b.get("advances", 0), b.get("declines", 0)
    pct = b.get("pct_advancing")
    tone = "pos" if (pct or 0) >= 60 else "neg" if (pct or 0) <= 40 else "neutral"
    read = ("broad buying: most index stocks are up" if tone == "pos" else "broad selling: most index stocks are down"
            if tone == "neg" else "mixed: the index move is narrow")
    return [L("Breadth", f"{adv} advancing, {dec} declining, {b.get('unchanged', 0)} unchanged of {b.get('priced')} priced "
                         f"({_f(pct, 0)}% advancing): {read}.", tone, ts),
            L("A/D ratio", f"Advance-decline ratio {_f(b.get('ad_ratio'), 2)}"
                           + (" (above 1.5 is strong participation)" if (b.get("ad_ratio") or 0) > 1.5 else
                              " (below 0.67 is weak participation)" if (b.get("ad_ratio") or 1) < 0.67 else "") + ".", tone, ts)], ts


def _intermarket(src: Src, u: str) -> tuple[list[dict], Any]:
    i = src("intermarket") or {}
    ts = src("now_ms")
    if not i.get("n_bars"):
        return [L("Intermarket", "Not enough bars yet.", "neutral", ts)], ts
    c, rs = i.get("correlation"), i.get("relative_strength")
    a, b = (i.get("pair") or ["NIFTY", "BANKNIFTY"])[:2]
    return [L("Correlation", f"{a} and {b} 5-minute moves correlate {_f(c, 2)}: "
                             + ("moving together" if (c or 0) > 0.6 else "partly independent" if (c or 0) > 0.2 else "moving apart") + ".", "neutral", ts),
            L("Leadership", f"Relative strength {_f(rs, 2)}%: {b if (rs or 0) > 0 else a} is the stronger of the two today.", "neutral", ts)], ts


def _learning(src: Src, u: str) -> tuple[list[dict], Any]:
    lr = src("learning") or {}
    ts = src("now_ms")
    acc = lr.get("forecast_accuracy") or {}
    good = [h for h, v in acc.items() if v.get("n") and 0.75 <= (v.get("coverage_80") or 0) <= 0.85]
    out = [L("Calibration", f"ORACLE bands are about right at {len(good)} of {len(acc)} horizons"
                            + (f" ({', '.join(sorted(good, key=lambda x: (not x.isdigit(), int(x) if x.isdigit() else 0)))} min)" if good else "") + ".",
             "pos" if good else "warn", ts)]
    models = lr.get("models") or []
    if models:
        out.append(L("Models", ", ".join(f"{m.get('model')} {m.get('stage', '').lower().replace('_', ' ')}" for m in models) + ". "
                               "Nothing changes itself: every change needs human approval.", "neutral", ts))
    return out, ts


def _market(src: Src, u: str) -> tuple[list[dict], Any]:
    st = src("status") or {}
    ts = st.get("now_ms")
    mk = src("market") or {}
    out = []
    ctx = ((mk.get("features") or {}).get(u) or {}).get("ctx") or {}
    if ctx.get("close") is not None and ctx.get("vwap") is not None:
        gap = ctx["close"] - ctx["vwap"]
        out.append(L("Price", f"{u} {_f(ctx['close'])}, {_f(abs(gap))} points {'above' if gap >= 0 else 'below'} VWAP {_f(ctx['vwap'])}: "
                              f"{'buyers have the upper hand today' if gap >= 0 else 'sellers have the upper hand today'}.",
                     "pos" if gap >= 0 else "neg", ts))
    rl, _ = _regime(src, u)
    out += rl[:1]
    h = (st.get("data_health") or {}).get(u) or {}
    if h:
        out.append(L("Data", _data_text(u, h), "pos" if h.get("result") in ("VALID", "PASS") else "warn", ts))
    ck = (st.get("data_health") or {}).get("clock") or {}
    if ck.get("note"):
        out.append(L("Clock", ck["note"], "warn", ts))
    bl, _ = _breadth(src, u)
    out += bl[:1]
    sl, _ = _strategy(src, u)
    out += sl[:1]
    return out, ts


def _scalping(src: Src, u: str) -> tuple[list[dict], Any]:
    v = src(f"scalping:{u}") or {}
    if v.get("status") != "OK":
        return [L("Scalping", v.get("note") or "Waiting for closed 1-minute bars.", "neutral")], None
    ts = v.get("as_of_ms")
    out = [L(c["label"], c["text"], c.get("tone", "neutral"), ts) for c in (v.get("commentary") or [])]
    ev = [e for e in v.get("events") or [] if e["kind"] in ("TRIGGERED", "INVALIDATED") and not e.get("catch_up")][:2]
    for e in ev:
        out.append(L("Alert", e["message"], "pos" if e["kind"] == "TRIGGERED" else "warn", e["t"]))
    return out or [L("Scalping", "No reading yet.", "neutral", ts)], ts


def _patterns(src: Src, u: str) -> tuple[list[dict], Any]:
    v = src(f"patterns:{u}") or {}
    if v.get("status") != "OK":
        return [L("Chart patterns", v.get("note") or "Waiting for closed bars.", "neutral")], None
    ts = v.get("as_of_ms")
    return [L(c["label"], c["text"], c.get("tone", "neutral"), ts) for c in (v.get("commentary") or [])] + [
        L("Method", "Fixed geometric rules on 1-minute bars (not an AI model); UNVALIDATED.", "neutral", ts)], ts


def _context(src: Src, u: str) -> tuple[list[dict], Any]:
    ts = src("now_ms")
    out = []
    cal = src("calendar") or {}
    today = [e for e in cal.get("events") or [] if e.get("days_away") is not None and e["days_away"] <= 0 <= (e["days_away"] + 7)
             and (e.get("end") or e.get("date") or "") >= (cal.get("today") or "")]
    nxt = sorted([e for e in cal.get("events") or [] if (e.get("days_away") or -1) > 0], key=lambda e: e["days_away"])[:2]
    for e in today[:3]:
        r = e.get("remarks")
        rem = ((r.get("items") if isinstance(r, dict) else r) or [])[:1]
        out.append(L("Today", f"{e.get('event')} ({e.get('country')}) is under way or due today"
                              + (f". Latest: {rem[0].get('title')}" if rem and isinstance(rem[0], dict) else "") + ".", "warn", ts))
    for e in nxt:
        out.append(L("Upcoming", f"{e.get('event')} ({e.get('country')}) in {e['days_away']} day{'s' if e['days_away'] != 1 else ''}, {e.get('date')}.", "neutral", ts))
    news = src("news") or {}
    items = news.get("items") or []
    if not items:
        bad = sum(1 for f in news.get("feeds") or [] if f.get("ok") is False)
        out.append(L("News", "No headlines loaded" + (f": {bad} feeds could not be reached." if bad else "."), "warn", ts))
    for region in ("India", "Global"):
        xs = [h for h in items if h.get("region") == region][:20]
        if not xs:
            continue
        sc = sum(h.get("tone_score") or 0 for h in xs)
        bull, bear = sum(1 for h in xs if (h.get("tone_score") or 0) > 0), sum(1 for h in xs if (h.get("tone_score") or 0) < 0)
        tone = "pos" if sc > 1 else "neg" if sc < -1 else "neutral"
        out.append(L(f"{region} news", f"Of the latest {len(xs)} {region} headlines, {bull} read bullish and {bear} bearish by keyword "
                                       f"(net {sc:+d}). Top: {xs[0].get('title')}", tone, ts))
    return out or [L("News & events", "No calendar or news data yet.", "neutral", ts)], ts


def _system(src: Src, u: str) -> tuple[list[dict], Any]:
    st = src("status") or {}
    f = src("feed") or {}
    ts = st.get("now_ms") or src("now_ms")
    out = [L("Mode", f"Operating mode {st.get('operating_mode', 'PAPER')}; live execution "
                     f"{'locked' if str(st.get('live_lock', 'ENGAGED')).upper() in ('ENGAGED', 'LOCKED', 'TRUE') else str(st.get('live_lock'))}.", "neutral", ts)]
    if f.get("mode"):
        rate = f.get("per_s_10s")
        out.append(L("Feed", f"{str(f['mode']).upper()} run {str(f.get('state', '')).lower()}: {_f(rate, 0)} records a second over the last 10 s, "
                             f"{f.get('records', 0):,} in all" + (f"; last data {f['last_data_age_s']:.0f} s ago" if f.get("last_data_age_s") is not None else "") + ".",
                     "pos" if (rate or 0) > 0 else "warn", ts))
    if f.get("catching_up"):
        out.append(L("Catching up", f"Reading this morning's data: {_f(f.get('catchup_pct'), 0)}% done, {_f((f.get('catchup_behind_s') or 0) / 60, 0)} min behind.", "warn", ts))
    bf = f.get("backfill") or {}
    if f.get("mode") == "live":
        if bf.get("from_ist"):
            out.append(L("From 09:15", f"Today's data starts at {bf['from_ist'][11:16]} IST (DhanHQ 1-minute candles and earlier recordings).", "pos", ts))
        elif bf.get("dhan"):
            out.append(L("From 09:15", "The minutes before the recording started are missing: " + bf["dhan"][0], "warn", ts))
    for k, h in (st.get("data_health") or {}).items():
        if isinstance(h, dict) and h.get("result") and k != "clock":
            out.append(L(f"Data {k}", f"{h['result']}" + (f": {', '.join(h.get('reasons') or [])}" if h.get("reasons") else "") + ".",
                         "pos" if h["result"] in ("PASS", "VALID") else "warn", ts))
    for p in (st.get("problems") or [])[:3]:
        out.append(L("Problem", str(p.get("message") if isinstance(p, dict) else p), "warn", ts))
    return out, ts


def _pcr(src: Src, u: str) -> tuple[list[dict], Any]:
    v = src(f"pcr:{u}") or {}
    pts = [p for p in v.get("points") or [] if p.get("pcr_oi") is not None]
    if not pts:
        return [L("PCR", v.get("note") or "No option-chain snapshots yet.", "neutral")], None
    last = pts[-1]
    ts = last["t"]
    oi, vol = last["pcr_oi"], last.get("pcr_vol")

    def ago(mins: int) -> dict | None:
        old = [p for p in pts if p["t"] <= ts - mins * 60_000]
        return old[-1] if old else None
    hi, lo = max(pts, key=lambda p: p["pcr_oi"]), min(pts, key=lambda p: p["pcr_oi"])
    out = [L("Now", f"{u} {v.get('expiry')}: PCR (OI) {oi:.3f}, PCR (volume) {_f(vol, 3)}. "
                    + ("More put OI than call OI: writers lean to supporting the market." if oi > 1.05 else
                       "More call OI than put OI: writers lean to capping the market." if oi < 0.95 else
                       "Close to 1: puts and calls about balanced, no clear lean from option writers."),
             "pos" if oi > 1.05 else "neg" if oi < 0.95 else "neutral", ts)]
    for mins in (30, 60):
        a = ago(mins)
        if a:
            d = oi - a["pcr_oi"]
            spot_d = (last.get("spot") or 0) - (a.get("spot") or 0) if last.get("spot") and a.get("spot") else None
            read = ("rising: more put writing (support building)" if d > 0.02 else
                    "falling: more call writing or put unwinding (resistance building)" if d < -0.02 else "flat")
            out.append(L(f"Last {mins} min", f"PCR (OI) {a['pcr_oi']:.3f} → {oi:.3f} ({d:+.3f}), {read}"
                         + (f"; spot {spot_d:+.0f} points" if spot_d is not None else "") + ".",
                         "pos" if d > 0.02 else "neg" if d < -0.02 else "neutral", ts))
    out.append(L("Today's range", f"PCR (OI) ranged {lo['pcr_oi']:.3f} ({_t(lo['t'])}) to {hi['pcr_oi']:.3f} ({_t(hi['t'])}); "
                                 f"now {'unchanged all day' if hi['pcr_oi'] - lo['pcr_oi'] < 1e-6 else 'near the low' if oi - lo['pcr_oi'] < 0.25 * (hi['pcr_oi'] - lo['pcr_oi'] + 1e-9) else 'near the high' if hi['pcr_oi'] - oi < 0.25 * (hi['pcr_oi'] - lo['pcr_oi'] + 1e-9) else 'mid-range'}.", "neutral", ts))
    if vol is not None:
        out.append(L("Volume vs OI", f"PCR (volume) {vol:.3f} vs PCR (OI) {oi:.3f}: "
                     + ("today's trading is more put-heavy than the open positions." if vol > oi + 0.03 else
                        "today's trading is more call-heavy than the open positions." if vol < oi - 0.03 else "today's flow matches the positions."),
                     "neutral", ts))
    rl, _ = _regime(src, u)
    if rl:
        out.append(L("Regime", rl[0]["text"], rl[0]["tone"], rl[0].get("ts_ms")))
    out.append(L("How to read", "PCR is context, not a signal: a rising PCR with a rising index usually means puts are written under the "
                                "market (support); a falling PCR with a falling index means calls are written above (resistance). "
                                "Extreme readings can also mean crowded positioning.", "neutral", ts))
    return out, ts


ORDER = ("market", "regime", "evidence", "forecast", "scalping", "patterns", "options", "pcr", "strategy", "execution", "risk",
         "breadth", "intermarket", "context", "performance", "learning", "system")


def _summary(src: Src, u: str) -> tuple[list[dict], Any]:
    ts = src("now_ms")
    picks, pos, neg, warn, n = [], 0, 0, 0, 0
    for t in ORDER:
        try:
            lines, _ = BUILDERS[t](src, u)
        except Exception:  # noqa: BLE001
            continue
        if not lines:
            continue
        for x in lines:
            n += 1
            pos += x["tone"] == "pos"
            neg += x["tone"] == "neg"
            warn += x["tone"] == "warn"
        best = next((x for x in lines if x["tone"] in ("pos", "neg")), next((x for x in lines if x["tone"] == "warn"), lines[0]))
        text = best["text"] + (" " + ", ".join(c.replace("_", " ").lower() for c in best["codes"][:4]) + "." if best.get("codes") else "")
        if t == "system" and best["label"].startswith("Data"):
            text = f"{best['label']} {text}"
        picks.append(L(TITLES[t], text, best["tone"], best.get("ts_ms")))
    lean = ("leaning bullish" if pos > 1.5 * neg and pos >= 3 else "leaning bearish" if neg > 1.5 * pos and neg >= 3 else "mixed")
    head = L("Overall", f"Across {len(picks)} areas, {pos} readings are positive, {neg} negative and {warn} need attention: "
                        f"the picture for {u} is {lean}. This counts the tone of the commentary lines; it is not a signal.",
             "pos" if lean == "leaning bullish" else "neg" if lean == "leaning bearish" else "neutral", ts)
    return [head] + picks, ts


BUILDERS = {"market": _market, "regime": _regime, "forecast": _forecast, "evidence": _evidence, "strategy": _strategy,
            "options": _options, "execution": _execution, "risk": _risk, "performance": _performance, "breadth": _breadth,
            "intermarket": _intermarket, "learning": _learning, "scalping": _scalping, "patterns": _patterns,
            "context": _context, "system": _system, "pcr": _pcr, "summary": _summary}


def build(topic: str, u: str, src: Src) -> dict[str, Any]:
    lines, ts = BUILDERS[topic](src, u)
    now = src("now_ms")
    return {"topic": topic, "underlying": u, "as_of_ms": ts or now, "generated_ms": now, "lines": lines,
            "note": "Interpretation of the current numbers, refreshed every few seconds. Not a signal or an instruction.",
            "decision_use": False}
