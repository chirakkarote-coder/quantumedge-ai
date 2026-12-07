"""Free context sources approved by Manoj on 4 Dec 2026 (QEA-UI-002 free-source
register): Yahoo Finance (unofficial chart endpoint), FRED, and RSS headlines.

Every item from here is CONTEXT ONLY. It is never passed to CVMD, the regime
classifier, strategy engines, RiskService or the Supervisor (decision_use=False).
Stated delays come from the providers' own pages, read on 4 Dec 2026:
  * Yahoo (help.yahoo.com/kb/finance/SLN2310.html): S&P, Dow and Nasdaq indices
    real-time; CME and CBOT 10 min; NYMEX, COMEX and ICE US 30 min. Other
    exchanges: not stated, so the app shows the measured age instead.
  * FRED: daily series.
"""
from __future__ import annotations

YAHOO_LICENCE = ("RESTRICTED: Yahoo Finance data is for personal, informational use on this PC only. "
                 "Not for trading decisions and must not be redistributed (Yahoo help SLN2310). "
                 "Fetched through Yahoo's unofficial chart endpoint, which can change or stop without notice.")
FRED_LICENCE = ("This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank "
                "of St. Louis. Fetched through the API with your free key (FRED's terms bar scraping its pages). "
                "Personal, non-commercial use; values are not stored and never used to train a model. "
                "Terms: https://fred.stlouisfed.org/docs/api/terms_of_use.html")
RSS_LICENCE = "Headline and link only; the article belongs to its publisher. No text is copied or summarised."

# (symbol, label, group, stated delay in minutes or None if the provider does not state it)
YAHOO_SYMBOLS: list[tuple[str, str, str, int | None]] = [
    ("^GSPC", "S&P 500", "US indices", 0),
    ("^IXIC", "Nasdaq Composite", "US indices", 0),
    ("^NDX", "Nasdaq 100", "US indices", 0),
    ("^DJI", "Dow Jones", "US indices", 0),
    ("^RUT", "Russell 2000", "US indices", None),
    ("^GDAXI", "DAX", "European indices", None),
    ("^FTSE", "FTSE 100", "European indices", None),
    ("^FCHI", "CAC 40", "European indices", None),
    ("^STOXX50E", "Euro Stoxx 50", "European indices", None),
    ("^AXJO", "S&P/ASX 200", "Asian indices", None),
    ("^N225", "Nikkei 225", "Asian indices", None),
    ("^KS11", "KOSPI", "Asian indices", None),
    ("^STI", "Straits Times", "Asian indices", None),
    ("^HSI", "Hang Seng", "Asian indices", None),
    ("000001.SS", "Shanghai Composite", "Asian indices", None),
    ("^VIX", "CBOE VIX", "US indices", None),          # Yahoo labels it "Delayed Quote"; delay not stated
    ("ES=F", "S&P 500 futures", "US futures", 10),
    ("NQ=F", "Nasdaq 100 futures", "US futures", 10),
    ("YM=F", "Dow futures", "US futures", 10),
    ("INR=X", "USD/INR", "Currencies", None),
    ("EURUSD=X", "EUR/USD", "Currencies", None),
    ("JPY=X", "USD/JPY", "Currencies", None),
    ("DX-Y.NYB", "US Dollar Index", "Currencies", 30),
    ("^TNX", "US 10-year yield (CBOE TNX)", "Bonds", None),
    ("GC=F", "Gold", "Commodities", 30),
    ("SI=F", "Silver", "Commodities", 30),
    ("CL=F", "WTI crude", "Commodities", 30),
    ("BZ=F", "Brent crude", "Commodities", 30),
    ("NG=F", "Natural gas", "Commodities", 30),
    ("BTC-USD", "Bitcoin (USD)", "Crypto", None),
]

# Daily closes for the cross-asset correlation panel (same Yahoo endpoint, daily bars).
# NIFTY 50 comes from Yahoo too (^NSEI), so both sides of every pair share one source and one calendar.
CORR_BASE = ("^NSEI", "NIFTY 50")
CORR_SYMBOLS: list[tuple[str, str]] = [
    ("ES=F", "US S&P 500 futures"), ("DX-Y.NYB", "US Dollar Index"), ("^TNX", "US 10-year yield"),
    ("^VIX", "CBOE VIX"), ("BZ=F", "Brent crude"), ("GC=F", "Gold"), ("BTC-USD", "Bitcoin"), ("INR=X", "USD/INR"),
    ("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"),
]
CORR_DAYS = 60

# (series id, label, group)
FRED_SERIES: list[tuple[str, str, str]] = [
    ("DGS2", "US 2-year Treasury yield", "US yields"),
    ("DGS10", "US 10-year Treasury yield", "US yields"),
    ("DGS30", "US 30-year Treasury yield", "US yields"),
]

_GN = "https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q="
# (feed id, label, url, topic). Publisher feed addresses are VALIDATION PENDING: the
# service reports each feed's status, so a feed that has moved shows as unavailable.
RSS_FEEDS: list[tuple[str, str, str, str]] = [
    ("gn_market", "Google News: NIFTY and Sensex", _GN + "NIFTY+OR+Sensex+stock+market", "Indian market"),
    ("gn_rbi", "Google News: RBI policy", _GN + "RBI+monetary+policy", "Policy"),
    ("gn_global", "Google News: Fed and global markets", _GN + "Federal+Reserve+OR+Wall+Street", "Global"),
    ("gn_crude", "Google News: crude oil", _GN + "crude+oil+prices", "Commodities"),
    ("et_markets", "Economic Times Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms", "Indian market"),
    ("mc_markets", "Moneycontrol Market Reports", "https://www.moneycontrol.com/rss/marketreports.xml", "Indian market"),
    ("bbc_business", "BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "Global"),
    ("cnbc_top", "CNBC Top News", "https://www.cnbc.com/id/100003114/device/rss/rss.html", "Global"),
    ("cnn_money", "CNN Business", "http://rss.cnn.com/rss/money_latest.rss", "Global"),
]

INTERVALS_S = {"yahoo": 60, "fred": 6 * 3600, "rss": 300, "corr": 6 * 3600}
