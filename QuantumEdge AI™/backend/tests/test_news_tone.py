"""Headline tone tags, India/Global split, and calendar remarks once an event has started."""
from datetime import date

from qe.context import fetch as F
from qe.context.service import ContextService


def test_tone_levels():
    assert F.headline_tone("Sensex surges 900 points to record high")["tone"] == "STRONG BULLISH"
    assert F.headline_tone("Nifty rises in early trade")["tone"] == "BULLISH"
    assert F.headline_tone("RBI keeps repo rate unchanged")["tone"] == "NEUTRAL"
    assert F.headline_tone("Markets slip as IT stocks weigh")["tone"] == "BEARISH"
    assert F.headline_tone("Wall Street plunges on recession fears")["tone"] == "STRONG BEARISH"


RSS = b"""<rss><channel>
<item><title>RBI holds repo rate at 5.5% - Mint</title><link>https://x/1</link><pubDate>Fri, 04 Dec 2026 05:00:00 GMT</pubDate></item>
<item><title>Old story - X</title><link>https://x/2</link><pubDate>Mon, 30 Nov 2026 05:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_news_regions_and_calendar_remarks():
    urls = []

    def get(url, accept=None, **kw):
        urls.append(url)
        return RSS

    svc = ContextService(lambda k: None, get=get, pause=lambda s: None)
    svc.headlines = [{"title": "Nifty jumps", "link": "https://a", "topic": "Indian market"},
                     {"title": "Dow falls", "link": "https://b", "topic": "Global"}]
    v = svc.news_view(region="India")
    assert [h["title"] for h in v["items"]] == ["Nifty jumps"] and v["items"][0]["tone"] == "BULLISH"
    svc.poll_remarks(date(2026, 12, 4))
    cal = svc.calendar_view(date(2026, 12, 4))
    rbi = next(e for e in cal["events"] if e["event"].startswith("RBI") and e["status"] == "TODAY")
    assert [h["title"] for h in rbi["remarks"]["items"]] == ["RBI holds repo rate at 5.5%"]   # only after the event began
    assert all(e["remarks"] is None for e in cal["events"] if e["status"] == "UPCOMING")
    assert all("news.google.com" in u for u in urls)
