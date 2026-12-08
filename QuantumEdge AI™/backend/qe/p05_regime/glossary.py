"""Plain-language glossary of the codes the app shows (regimes, strategies, scalping setups, terms).

Regime rules are written from classifier.label(): checks run in the order listed under
REGIME_ORDER and the first one that matches names the regime.
"""
from __future__ import annotations

from typing import Any

from ..common.enums import Regime

REGIME_TEXT: dict[int, tuple[str, str]] = {
    # code: (what it means, how the app decides)
    1: ("A strong, established uptrend.", "Direction is strongly bullish (composite score D of +50 or more) and trend strength (ADX) is moderate or strong."),
    2: ("An uptrend.", "Direction is bullish (D between about +20 and +50), or strongly bullish without a strong ADX."),
    3: ("A mild upward lean; buyers slightly ahead.", "Direction is weakly bullish (D between about +8 and +20)."),
    4: ("A fresh turn from down to up.", "A bearish regime in the last 6 evaluations, then higher highs and higher lows with positive momentum."),
    5: ("Price broke above a range and held there.", "An accepted breakout above a range with expanding participation (futures volume/OI rising)."),
    6: ("An uptrend that looks tired.", "Bullish direction but many exhaustion signs (stretched from VWAP/average, momentum fading)."),
    7: ("A strong, established downtrend.", "Direction is strongly bearish (D of −50 or less) and ADX is moderate or strong."),
    8: ("A downtrend.", "Direction is bearish (D between about −20 and −50), or strongly bearish without a strong ADX."),
    9: ("A mild downward lean; sellers slightly ahead.", "Direction is weakly bearish (D between about −8 and −20)."),
    10: ("A fresh turn from up to down.", "A bullish regime in the last 6 evaluations, then lower highs and lower lows with negative momentum."),
    11: ("Price broke below a range and held there.", "An accepted breakdown below a range with expanding participation."),
    12: ("A downtrend that looks tired.", "Bearish direction but many exhaustion signs."),
    13: ("No clear direction; price moving in a normal range.", "Direction neutral, today's range normal, volatility not low."),
    14: ("Very quiet range-bound market.", "Direction neutral and today's range is under 60% of the range expected from the open."),
    15: ("Range-bound but with big swings both ways.", "Direction neutral and today's range is over 120% of the expected range, with no accepted breakout."),
    16: ("Big moves with no direction.", "Volatility high or abnormal and direction neutral."),
    17: ("Very calm market, small moves.", "Volatility low and direction neutral."),
    18: ("Rising, but with large swings.", "Volatility high or abnormal and direction bullish."),
    19: ("Falling, but with large swings.", "Volatility high or abnormal and direction bearish."),
    20: ("Choppy / whipsaw: price keeps flipping direction, so breakouts fail and stops get hit.",
         "Whipsaw: price crossed VWAP 4 or more times recently; or choppy: Choppiness Index above 61.8, or efficiency ratio below 0.3 (price travels a lot but gets nowhere). Checked first. The strategy engine takes no new trades in this regime (STR_CHOPPY_NO_TRADE)."),
}
REGIME_ORDER = [20, 18, 19, 16, 5, 11, 6, 12, 4, 10, 1, 2, 3, 7, 8, 9, 14, 15, 17, 13]

TERMS: list[dict[str, str]] = [
    {"term": "REGnn", "meaning": "Market regime code (REG01–REG20) from the rule classifier, re-evaluated on every closed 5-minute bar. Strategies are only allowed in the regimes they suit."},
    {"term": "D (composite score)", "meaning": "Evidence score from −100 (strongly bearish) to +100 (strongly bullish), from trend, momentum, participation and options evidence. Bands: |D| ≥ 50 strong, ≥ 20 normal, ≥ 8 weak, else neutral."},
    {"term": "Confidence", "meaning": "How sure the regime reading is (0–1), from agreement between evidence families, data coverage and quality. HIGH ≥ 0.80, MODERATE ≥ 0.65, WEAK ≥ 0.50. Below 0.65 no new trade is allowed (REG_CONFIDENCE)."},
    {"term": "Agreement / coverage", "meaning": "Agreement: share of evidence pointing the same way. Coverage: share of inputs that had data."},
    {"term": "Maturity", "meaning": "How far the current move has travelled against the expected range: early, developing, mature or extended."},
    {"term": "ORACLE P10 / P50 / P90", "meaning": "Forecast range: 10% chance below P10, middle estimate P50, 10% chance above P90. Uncalibrated until enough recorded days."},
    {"term": "S00–S15", "meaning": "Paper-trading strategies in the catalogue (see the table). S00 = no trade."},
    {"term": "SC01–SC10", "meaning": "Scalping setups from the scalping specification. Identification only; they never place orders."},
    {"term": "P1 / P2 / P3 / INFO", "meaning": "Alert severity: P1 urgent, P2 important (e.g. a scalping setup invalidated), P3 notice (e.g. a setup triggered), INFO for the record."},
    {"term": "ELIGIBLE FOR VALIDATION / OBSERVE / REJECTED / NO TRADE", "meaning": "Scalping permission: eligible = passes the spec's research rules and is tracked as a shadow trade; observe = watch only; rejected = score too low; no trade = setup not present."},
    {"term": "UNVALIDATED", "meaning": "Built and running, but not yet proven on enough recorded or historical days. Treat as research."},
    {"term": "REAL / SIMULATED / HISTORY / ESTIMATED / SAVED", "meaning": "Where a number comes from: live DhanHQ data, a synthetic practice day, a day rebuilt from DhanHQ history (modelled bid/ask), a modelled value, or the last saved snapshot."},
    {"term": "R:R", "meaning": "Reward-to-risk: distance to the first target divided by distance to the stop. The paper engine needs at least 1.5 (ECO_RR)."},
    {"term": "VWAP / SD", "meaning": "Volume-weighted average price for the day (weighted by futures volume) and its standard-deviation bands."},
    {"term": "POC / VAH / VAL / HVN / LVN", "meaning": "Volume profile: point of control (most traded price), value-area high/low (70% of volume), high- and low-volume nodes. Approximate here, from 1-minute futures volume."},
    {"term": "PCR", "meaning": "Put-call ratio of open interest: above 1 more puts than calls outstanding."},
]


def regimes() -> list[dict[str, Any]]:
    from ..p07_strategy.catalogue import CATALOGUE
    out = []
    for r in Regime:
        meaning, rule = REGIME_TEXT[int(r)]
        strat = [f"{s.sid} {s.name}" for s in CATALOGUE.values() if int(r) in s.eligible_regimes and s.sid != "S00" and s.enabled]
        out.append({"code": int(r), "ref": f"REG{int(r):02d}", "name": r.label, "meaning": meaning, "rule": rule,
                    "direction": "BULLISH" if int(r) in (1, 2, 3, 4, 5, 6, 18) else "BEARISH" if int(r) in (7, 8, 9, 10, 11, 12, 19) else "NEUTRAL",
                    "check_order": REGIME_ORDER.index(int(r)) + 1, "paper_strategies": strat})
    return out


def glossary() -> dict[str, Any]:
    from ..p07_strategy.catalogue import CATALOGUE
    from ..p07_strategy.scalping import STRATEGIES
    return {
        "regimes": regimes(),
        "strategies": [{"sid": s.sid, "name": s.name, "structure": s.structure.replace("_", " ").lower(), "status": s.status,
                        "regimes": [f"REG{c:02d}" for c in s.eligible_regimes], "underlyings": list(s.underlyings or ["all"])}
                       for s in CATALOGUE.values()],
        "scalping": [{"sid": sid, "name": name, "category": cat, "priority": pri, "uses": list(comps)} for sid, name, cat, pri, comps in STRATEGIES],
        "terms": TERMS,
        "note": "Regimes are checked in the order shown by 'check order'; the first rule that matches names the regime.",
    }
