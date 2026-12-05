"""More DhanHQ market segments for the recorder (display only).

Adds, on the same DhanHQ Data API market feed the recorder already uses:
  * NIFTY 50 stocks (NSE_EQ, quote mode), for the stock table and market breadth
  * key ETFs (NSE_EQ, quote mode)
  * MCX commodity futures, nearest live contract (MCX_COMM, quote mode)
  * index options for the current month's monthly expiry, ATM +/- 5 strikes, calls and puts:
    NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY (NSE_FNO) and SENSEX (BSE_FNO), full mode for OI
  * stock options for the same month, ATM +/- 5, for the stocks listed in
    <data>/option_stocks.json (edited from the app; at most MAX_OPTION_STOCKS)

Isolation: none of these contracts is added to the recorder's universe, so their
records carry no instrument_id and the app's decision pipeline skips them (the
same rule it already applies to unknown records). The app reads them separately
for display, through extra_segments.json in the session folder. Security IDs are
looked up by name in the day's instrument master. Bonds are not in the DhanHQ
market feed segments and are not attempted. No web page is scraped.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os
from datetime import date
from pathlib import Path

VERSION = "segments-1.0.0"
STRIKES_SHOWN = 5          # ATM +/- 5 strikes in the app
STRIKES_SUBSCRIBED = 7     # subscribe +/- 7 so a small move does not leave a gap
MAX_OPTION_STOCKS = 50     # keeps the whole feed well under DhanHQ's 5,000 instruments per connection
STOCK_LIST_POLL_S = 60

# NIFTY 50 constituents as of the September 2025 rebalance. Confirm against
# niftyindices.com (ind_nifty50list.csv) after each semi-annual rebalance; any
# symbol missing from the day's master is reported, never guessed.
NIFTY50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV",
    "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH",
    "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDIGO", "INFY", "ITC", "JIOFIN",
    "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH", "NESTLEIND", "NTPC", "ONGC", "POWERGRID",
    "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TMPV", "TATASTEEL", "TCS",
    "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO",
]
ETFS = ["NIFTYBEES", "BANKBEES", "JUNIORBEES", "ITBEES", "GOLDBEES", "SILVERBEES", "LIQUIDBEES", "MON100", "CPSEETF"]
# NSE currency futures, nearest live contract (NSE_CURRENCY segment); kept in Catalog.mcx with group CURRENCY
FX = ["USDINR", "EURINR", "GBPINR", "JPYINR"]
MCX = ["GOLD", "GOLDM", "SILVER", "SILVERM", "CRUDEOIL", "NATURALGAS", "COPPER", "ZINC", "ALUMINIUM"]
# option underlying -> (exchange of the options, recorder spot key)
INDEX_OPTIONS = {"NIFTY": "NSE", "BANKNIFTY": "NSE", "FINNIFTY": "NSE", "MIDCPNIFTY": "NSE", "SENSEX": "BSE"}
DEFAULT_OPTION_STOCKS = ["HDFCBANK", "RELIANCE", "SBIN", "BEL", "BSE", "KAYNES", "MAXHEALTH", "DIVISLAB",
                         "SWIGGY", "CROMPTON"]

_C = {
    "exch": ("SEM_EXM_EXCH_ID", "EXCH_ID"),
    "segment": ("SEM_SEGMENT", "SEGMENT"),
    "sid": ("SEM_SMST_SECURITY_ID", "SECURITY_ID"),
    "inst": ("SEM_INSTRUMENT_NAME", "INSTRUMENT"),
    "und": ("UNDERLYING_SYMBOL", "SM_SYMBOL_NAME"),
    "sym": ("SEM_TRADING_SYMBOL", "SYMBOL_NAME"),
    "name": ("SEM_CUSTOM_SYMBOL", "DISPLAY_NAME", "SM_SYMBOL_NAME"),
    "expiry": ("SEM_EXPIRY_DATE", "SM_EXPIRY_DATE", "EXPIRY_DATE"),
    "strike": ("SEM_STRIKE_PRICE", "STRIKE_PRICE"),
    "otype": ("SEM_OPTION_TYPE", "OPTION_TYPE"),
    "lot": ("SEM_LOT_UNITS", "LOT_SIZE"),
    "series": ("SEM_SERIES", "SERIES"),
    "flag": ("SEM_EXPIRY_FLAG", "EXPIRY_FLAG"),
}


def _g(row: dict, key: str) -> str:
    for c in _C[key]:
        v = row.get(c)
        if v not in (None, ""):
            return v.strip()
    return ""


def _head(sym: str) -> str:
    return sym.upper().split("-")[0].split(" ")[0]


def _lot(row: dict) -> int | None:
    try:
        return int(float(_g(row, "lot")))
    except ValueError:
        return None


def monthly_expiry(expiries: dict[str, str], today: date) -> str | None:
    """Pick the monthly expiry for the current month from {expiry: flag}; after it
    has passed, the next month's. A flag of M (monthly) wins; otherwise the last
    expiry of the month is taken as the monthly one."""
    live = sorted(e for e in expiries if e >= today.isoformat())
    if not live:
        return None
    month = live[0][:7]
    in_month = [e for e in live if e[:7] == month]
    flagged = [e for e in in_month if expiries[e].upper() == "M"]
    return (flagged or in_month)[-1]


class Catalog:
    """What the day's master offers: stocks/ETFs, MCX futures and monthly option contracts."""

    def __init__(self) -> None:
        self.eq: dict[str, dict] = {}                 # symbol -> contract
        self.mcx: dict[str, dict] = {}
        self.options: dict[str, list[dict]] = {}      # underlying -> monthly-expiry contracts
        self.expiry: dict[str, str] = {}
        self.missing: dict[str, list[str]] = {}


def scan_master(text: str, today: date) -> Catalog:
    """One pass over the master CSV. Options are kept for every index in
    INDEX_OPTIONS and every stock with options (so the app's stock list can change
    during the day), but only for that underlying's monthly expiry."""
    cat = Catalog()
    want_eq = set(NIFTY50) | set(ETFS)
    eq_all: dict[str, dict] = {}
    mcx_rows: dict[str, list[dict]] = {}
    opt_rows: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        exch = _g(row, "exch").upper()
        inst = _g(row, "inst").upper()
        sid = _g(row, "sid").split(".")[0]
        if not sid:
            continue
        sym = _g(row, "sym").upper()
        if exch == "NSE" and inst in ("EQUITY", "ETF") and _g(row, "series").upper() in ("EQ", "BE", ""):
            # Compact master: the ticker is SEM_TRADING_SYMBOL. Detailed master: SYMBOL_NAME is the company
            # name ("RELIANCE INDUSTRIES LTD") and the ticker is UNDERLYING_SYMBOL, so register both.
            for tk in {sym, (row.get("UNDERLYING_SYMBOL") or "").strip().upper()} - {""}:
                if tk not in eq_all or _g(row, "series").upper() == "EQ":
                    eq_all[tk] = {"seg": "NSE_EQ", "sid": sid, "group": "ETF" if tk in ETFS else "STOCK",
                                  "underlying": tk, "kind": "EQ", "symbol": tk, "lot": _lot(row)}
        elif exch == "MCX" and inst == "FUTCOM":
            und = (_g(row, "und") or _head(sym)).upper()
            exp = _g(row, "expiry")[:10]
            if und in MCX and exp and exp >= today.isoformat():
                mcx_rows.setdefault(und, []).append({"seg": "MCX_COMM", "sid": sid, "group": "MCX", "underlying": und,
                                                     "kind": "FUT", "expiry": exp, "symbol": sym, "lot": _lot(row)})
        elif exch == "NSE" and inst == "FUTCUR":
            und = (_g(row, "und") or _head(sym)).upper()
            exp = _g(row, "expiry")[:10]
            if und in FX and exp and exp >= today.isoformat():
                mcx_rows.setdefault(und, []).append({"seg": "NSE_CURRENCY", "sid": sid, "group": "CURRENCY", "underlying": und,
                                                     "kind": "FUT", "expiry": exp, "symbol": sym, "lot": _lot(row)})
        elif inst in ("OPTIDX", "OPTSTK") and exch in ("NSE", "BSE"):
            und = (_g(row, "und") or _head(sym)).upper()
            if inst == "OPTIDX" and (und not in INDEX_OPTIONS or INDEX_OPTIONS[und] != exch):
                continue
            if inst == "OPTSTK" and exch != "NSE":
                continue
            kind = _g(row, "otype").upper()
            exp = _g(row, "expiry")[:10]
            try:
                strike = float(_g(row, "strike"))
            except ValueError:
                continue
            if kind not in ("CE", "PE") or not exp or exp < today.isoformat():
                continue
            opt_rows.setdefault(und, []).append({
                "seg": "BSE_FNO" if exch == "BSE" else "NSE_FNO", "sid": sid,
                "group": "INDEX_OPTION" if inst == "OPTIDX" else "STOCK_OPTION", "underlying": und, "kind": kind,
                "expiry": exp, "strike": strike, "symbol": sym, "lot": _lot(row), "_flag": _g(row, "flag")})
    for s in want_eq:
        if s in eq_all:
            cat.eq[s] = eq_all[s]
    for und, rows in mcx_rows.items():
        cat.mcx[und] = min(rows, key=lambda r: r["expiry"])
    for und, rows in opt_rows.items():
        flags: dict[str, str] = {}
        for r in rows:
            flags[r["expiry"]] = r.pop("_flag") or flags.get(r["expiry"], "")
        exp = monthly_expiry(flags, today)
        cat.expiry[und] = exp
        cat.options[und] = sorted((r for r in rows if r["expiry"] == exp), key=lambda r: (r["strike"], r["kind"]))
        # the cash-market stock gives the spot for stock options
        if rows[0]["group"] == "STOCK_OPTION" and und in eq_all:
            cat.eq.setdefault(und, dict(eq_all[und], group="OPTION_UNDERLYING"))
    cat.missing = {
        "NIFTY 50 stocks": [s for s in NIFTY50 if s not in cat.eq],
        "ETFs": [s for s in ETFS if s not in cat.eq],
        "MCX futures": [s for s in MCX if s not in cat.mcx],
        "Currency futures": [s for s in FX if s not in cat.mcx],
        "Index options": [u for u in INDEX_OPTIONS if not cat.options.get(u)],
    }
    return cat


def strike_step(strikes: list[float]) -> float:
    s = sorted(set(strikes))
    diffs = [round(b - a, 4) for a, b in zip(s, s[1:]) if b > a]
    return min(diffs) if diffs else 50.0


def window(contracts: list[dict], spot: float, n: int) -> tuple[list[dict], float, float]:
    """Contracts within ATM +/- n strikes; returns (contracts, atm, step)."""
    step = strike_step([c["strike"] for c in contracts])
    atm = round(spot / step) * step
    lo, hi = atm - n * step - 1e-6, atm + n * step + 1e-6
    return [c for c in contracts if lo <= c["strike"] <= hi], atm, step


def read_option_stocks(data_dir: Path) -> list[str]:
    """The stock-option list the app edits (<data>/option_stocks.json); defaults if absent."""
    p = Path(data_dir) / "option_stocks.json"
    try:
        items = json.loads(p.read_text(encoding="utf-8")).get("stocks", [])
    except (OSError, ValueError, AttributeError):
        return list(DEFAULT_OPTION_STOCKS)
    out = []
    for s in items:
        s = str(s).strip().upper()
        if s and s not in out:
            out.append(s)
    return out[:MAX_OPTION_STOCKS]


def key(c: dict) -> str:
    return f"{c['seg']}:{c['sid']}"


def install() -> None:
    """Patch the recorder so `record` also subscribes these segments (call after extra_indices.install)."""
    from qe_recorder import recorder as rec_mod
    from qe_recorder.packets import REQ_FULL, REQ_QUOTE

    base = rec_mod.Recorder

    class SegmentRecorder(base):  # type: ignore[misc, valid-type]
        # ---------------------------------------------------------------- state
        def _x_init(self) -> None:
            self._xcat = Catalog()
            self._xsubs: dict[str, dict] = {}       # key -> contract (everything this extension subscribed)
            self._xdetached: set[str] = set()       # keys the base recorder dropped but we still need
            self._xpending: set[str] = set()
            self._xstocks: list[str] = []
            self._xspot: dict[str, float] = {}

        def _x_write(self) -> None:
            data = {
                "version": VERSION, "trading_date": self.today.isoformat(), "decision_use": False,
                "strikes_shown": STRIKES_SHOWN, "option_stocks": self._xstocks,
                "option_expiry": self._xcat.expiry, "missing": self._xcat.missing,
                "contracts": self._xsubs,
                "limits": {"subscribed_by_segments": len(self._xsubs), "per_connection": 5000,
                           "per_message": 100, "max_option_stocks": MAX_OPTION_STOCKS},
            }
            path = Path(self.store.dir) / "extra_segments.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, path)

        # ---------------------------------------------------------------- feed hooks
        def _x_hook(self) -> None:
            obs = self.store.observation
            unsub = self.feed.unsubscribe
            sub = self.feed.subscribe

            def observation(rec: dict) -> None:
                k = f"{rec.get('segment')}:{rec.get('security_id')}"
                c = self._xsubs.get(k)
                if c is not None:
                    if k in self._xdetached and rec.get("instrument_id"):
                        rec = dict(rec, instrument_id=None)   # base dropped it: keep it out of the pipeline
                    if c["kind"] == "EQ" and rec.get("ltp") and c["underlying"] in self._xstocks:
                        self._xspot[c["underlying"]] = rec["ltp"]
                        self._x_check(c["underlying"])
                obs(rec)

            async def unsubscribe(keys):  # noqa: ANN001
                keep = [x for x in keys if f"{x[0]}:{x[1]}" not in self._xsubs]
                self._xdetached |= {f"{x[0]}:{x[1]}" for x in keys} - {f"{x[0]}:{x[1]}" for x in keep}
                if keep:
                    await unsub(keep)

            async def subscribe(items):  # noqa: ANN001
                self._xdetached -= {f"{x[0]}:{x[1]}" for x in items}
                await sub(items)

            self.store.observation = observation
            self.feed.unsubscribe = unsubscribe
            self.feed.subscribe = subscribe

        async def _x_subscribe(self, contracts: list[dict], mode: int) -> None:
            new = [c for c in contracts if key(c) not in self._xsubs]
            if not new:
                return
            for c in new:   # if the base recorder also tracks one, its records keep the base id
                self._xsubs[key(c)] = c
            await self.feed.subscribe([(c["seg"], c["sid"], mode) for c in new])
            self._x_write()

        # ---------------------------------------------------------------- option windows
        def _maybe_recentre(self, und: str) -> None:
            super()._maybe_recentre(und)
            if und in INDEX_OPTIONS and und in self.spot:
                self._xspot[und] = self.spot[und]
                self._x_check(und)

        def _x_check(self, und: str) -> None:
            contracts = self._xcat.options.get(und)
            spot = self._xspot.get(und)
            if not contracts or not spot or und in self._xpending:
                return
            shown, _, _ = window(contracts, spot, STRIKES_SHOWN)
            if all(key(c) in self._xsubs for c in shown):
                return
            self._xpending.add(und)
            asyncio.get_running_loop().create_task(self._x_add_window(und, spot))

        async def _x_add_window(self, und: str, spot: float) -> None:
            try:
                buf, atm, step = window(self._xcat.options[und], spot, STRIKES_SUBSCRIBED)
                before = len(self._xsubs)
                await self._x_subscribe(buf, REQ_FULL)
                self.store.event("segments_window", underlying=und, spot=spot, atm=atm, step=step,
                                 expiry=self._xcat.expiry.get(und), added=len(self._xsubs) - before)
            finally:
                self._xpending.discard(und)

        async def _x_apply_stocks(self, stocks: list[str]) -> None:
            self._xstocks = [s for s in stocks if s in self._xcat.options]
            unknown = [s for s in stocks if s not in self._xcat.options]
            und = [self._xcat.eq[s] for s in self._xstocks if s in self._xcat.eq]
            await self._x_subscribe(und, REQ_QUOTE)
            self._x_write()
            self.store.event("segments_option_stocks", stocks=self._xstocks, not_in_fno=unknown)

        async def _x_watch_stocks(self, stop: asyncio.Event) -> None:
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), STOCK_LIST_POLL_S)
                except asyncio.TimeoutError:
                    pass
                if stop.is_set():
                    return
                stocks = read_option_stocks(Path(self.s.data_dir))
                if stocks != self._xstocks:
                    await self._x_apply_stocks(stocks)
                    for s in self._xstocks:
                        self._x_check(s)

        # ---------------------------------------------------------------- run
        async def run(self, until):  # noqa: ANN001
            self._x_init()
            master = Path(self.s.data_dir) / "master" / f"instruments_{self.today.isoformat()}.csv"
            try:
                self._xcat = scan_master(master.read_text(encoding="utf-8", errors="replace"), self.today)
            except OSError as e:
                self.store.event("segments_error", error=type(e).__name__)
            self._x_hook()
            fixed = [c for c in self._xcat.eq.values() if c["group"] in ("STOCK", "ETF")]
            await self._x_subscribe(fixed + list(self._xcat.mcx.values()), REQ_QUOTE)
            await self._x_apply_stocks(read_option_stocks(Path(self.s.data_dir)))
            self.store.event("segments", stocks_etfs=len(fixed), mcx=sorted(self._xcat.mcx),
                             option_expiry=self._xcat.expiry, missing=self._xcat.missing,
                             note="display only; not in the universe, so no decisions use them")
            stop = asyncio.Event()
            watcher = asyncio.create_task(self._x_watch_stocks(stop))
            try:
                await super().run(until)
            finally:
                stop.set()
                await asyncio.gather(watcher, return_exceptions=True)
                self._x_write()

    rec_mod.Recorder = SegmentRecorder
