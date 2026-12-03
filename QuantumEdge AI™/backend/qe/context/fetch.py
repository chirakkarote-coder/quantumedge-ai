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
