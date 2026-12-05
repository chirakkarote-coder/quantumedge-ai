"""HTTP fetch and parsers for the context sources. Standard library only, so the
Windows install needs no new packages. Parsers are pure functions (tested offline)."""
from __future__ import annotations

import email.utils
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) QuantumEdge-local/0.2"   # generic; no personal details
MAX_BYTES = 2_000_000


class FetchError(Exception):
    """Safe to show: never contains an API key."""


def http_get(url: str, timeout: float = 10.0, accept: str = "*/*") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(MAX_BYTES)
    except urllib.error.HTTPError as e:
        raise FetchError(f"HTTP {e.code}") from None
    except TimeoutError:
        raise FetchError("No answer (timeout)") from None
    except Exception as e:  # DNS, proxy, TLS
        raise FetchError(f"No connection ({type(e).__name__})") from None


def yahoo_url(symbol: str) -> str:
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=1d&interval=5m"


def parse_yahoo_chart(raw: bytes) -> dict[str, Any]:
    """Last price, previous close and the time of the last trade from Yahoo's chart JSON."""
    j = json.loads(raw)
    res = ((j.get("chart") or {}).get("result") or [None])[0]
    if not res:
        err = ((j.get("chart") or {}).get("error") or {}).get("description") or "no result"
        raise FetchError(f"Yahoo: {err}")
    m = res.get("meta") or {}
    price = m.get("regularMarketPrice")
    t = m.get("regularMarketTime")
    if price is None or t is None:
        raise FetchError("Yahoo: no price in response")
    prev = m.get("chartPreviousClose") or m.get("previousClose")
    closes = [c for c in (((res.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []) if c is not None]
    return {"value": float(price), "previous_close": float(prev) if prev else None,
            "change_pct": round((price / prev - 1) * 100, 2) if prev else None,
            "source_ms": int(t) * 1000, "currency": m.get("currency"),
            "exchange": m.get("fullExchangeName") or m.get("exchangeName"),
            "exchange_tz": m.get("exchangeTimezoneName"), "spark": [round(c, 4) for c in closes[-60:]]}


def fred_url(series: str, key: str) -> str:
    q = urllib.parse.urlencode({"series_id": series, "api_key": key, "file_type": "json",
                                "sort_order": "desc", "limit": 10})
    return "https://api.stlouisfed.org/fred/series/observations?" + q


def parse_fred(raw: bytes) -> dict[str, Any]:
    """Latest numeric observation (FRED marks missing days with '.')."""
    j = json.loads(raw)
    if "error_message" in j:
        raise FetchError("FRED: " + str(j["error_message"])[:120])
    obs = [o for o in j.get("observations", []) if o.get("value") not in (None, "", ".")]
    if not obs:
        raise FetchError("FRED: no observations")
    latest, prev = obs[0], (obs[1] if len(obs) > 1 else None)
    v = float(latest["value"])
    return {"value": v, "date": latest["date"], "previous": float(prev["value"]) if prev else None,
            "change_bp": round((v - float(prev["value"])) * 100, 1) if prev else None}


_TAG = re.compile(r"<[^>]+>")


def parse_rss(raw: bytes, feed_id: str, feed_label: str, topic: str, limit: int = 30) -> list[dict[str, Any]]:
    """Headline, link, publisher and time from RSS 2.0 or Atom. Descriptions are ignored."""
    root = ET.fromstring(raw)
    out = []
    items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    for it in items[:limit]:
        def txt(*names):
            for n in names:
                el = it.find(n)
                if el is not None:
                    return (el.text or el.get("href") or "").strip()
            return ""
        title = _TAG.sub("", txt("title", "{http://www.w3.org/2005/Atom}title"))
        link = txt("link", "{http://www.w3.org/2005/Atom}link")
        if not title or not link.startswith(("http://", "https://")):
            continue
        publisher = txt("source") or feed_label
        if feed_id.startswith("gn_") and " - " in title:         # Google News appends " - Publisher"
            title, publisher = title.rsplit(" - ", 1)
        when = txt("pubDate", "{http://www.w3.org/2005/Atom}updated", "{http://www.w3.org/2005/Atom}published")
        ms = None
        if when:
            try:
                ms = int(email.utils.parsedate_to_datetime(when).timestamp() * 1000)
            except (TypeError, ValueError):
                ms = None
        out.append({"title": title.strip(), "link": link, "publisher": publisher.strip(), "published_ms": ms,
                    "feed": feed_id, "feed_label": feed_label, "topic": topic})
    return out


def dedupe_headlines(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per story (normalised title), newest first."""
    seen: set[str] = set()
    out = []
    for it in sorted(items, key=lambda x: x.get("published_ms") or 0, reverse=True):
        k = re.sub(r"[^a-z0-9]+", " ", it["title"].lower()).strip()[:90]
        if k in seen:
            continue
        seen.add(k)
        out.append(it)
    return out


# ---- headline tone (keyword tagging, display only) ---------------------------------
# Not a sentiment model: a fixed, visible word list that tags the direction words a
# headline uses. It reads the headline's own wording, not the market impact (for example
# "crude oil surges" is tagged bullish although it can weigh on Indian stocks).
_BULL = {"surge": 2, "surges": 2, "soar": 2, "soars": 2, "skyrocket": 2, "record high": 2, "all-time high": 2,
         "rally": 2, "rallies": 2, "boom": 2, "jumps": 1, "jump": 1, "gains": 1, "gain": 1, "rises": 1, "rise": 1,
         "climbs": 1, "climb": 1, "up": 1, "higher": 1, "advances": 1, "rebound": 1, "rebounds": 1, "recovers": 1,
         "upgrade": 1, "beats": 1, "strong": 1, "bullish": 2, "inflows": 1, "rate cut": 1, "cuts rates": 1, "green": 1}
_BEAR = {"crash": 2, "crashes": 2, "plunge": 2, "plunges": 2, "tumble": 2, "tumbles": 2, "collapse": 2, "rout": 2,
         "selloff": 2, "sell-off": 2, "slump": 2, "slumps": 2, "bloodbath": 2, "falls": 1, "fall": 1, "drops": 1,
         "drop": 1, "declines": 1, "decline": 1, "slips": 1, "slip": 1, "down": 1, "lower": 1, "losses": 1, "loss": 1,
         "weak": 1, "downgrade": 1, "misses": 1, "bearish": 2, "outflows": 1, "rate hike": 1, "hikes rates": 1,
         "red": 1, "fears": 1, "recession": 2, "slowdown": 1}
TONES = ["STRONG BEARISH", "BEARISH", "NEUTRAL", "BULLISH", "STRONG BULLISH"]


def headline_tone(title: str) -> dict[str, Any]:
    t = " " + re.sub(r"[^a-z0-9\- ]+", " ", title.lower()) + " "
    hits: list[str] = []
    score = 0
    for words, sign in ((_BULL, 1), (_BEAR, -1)):
        for w, v in words.items():
            if f" {w} " in t:
                score += sign * v
                hits.append(("+" if sign > 0 else "−") + w)
    level = 4 if score >= 2 else 3 if score >= 1 else 0 if score <= -2 else 1 if score <= -1 else 2
    return {"tone": TONES[level], "tone_score": score, "tone_words": hits}
