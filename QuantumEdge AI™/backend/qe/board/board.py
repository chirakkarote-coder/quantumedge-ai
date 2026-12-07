"""Latest quote per contract from a recorder session, and the board views built on it."""
from __future__ import annotations

import gzip
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

BOARD_VERSION = "board-1.0.0"
MAX_OPTION_STOCKS = 50
DEFAULT_OPTION_STOCKS = ["HDFCBANK", "RELIANCE", "SBIN", "BEL", "BSE", "KAYNES", "MAXHEALTH", "DIVISLAB",
                         "SWIGGY", "CROMPTON"]
INDEX_OPTION_ORDER = ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX"]
_FIELDS = ("ltp", "volume", "oi", "open", "high", "low", "close", "prev_close", "prev_oi", "bid", "ask")
_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_SYMBOL = re.compile(r"^[A-Z0-9&\-]{1,20}$")
UNAVAILABLE_NOTE = ("No segment data in this session. During market hours the app starts the DhanHQ recorder by "
                    "itself, which streams the stocks, ETFs, MCX futures and monthly options.")


BOARD_TAIL_BYTES = 48 * 1024 * 1024
# Most time one page request spends reading the recording (7 Dec 2026: a Max-speed replay of a 2.2 GB day made the
# first board read parse millions of lines while holding the lock; the ribbon and board requests queued behind it,
# used up the browser's connections, and the journal and commentary sat on "Loading"). The rest is read by the next
# requests, so the board catches up over a few polls instead of blocking.
ADVANCE_BUDGET_S = 0.4


class Board:
    """Reads observations.jsonl incrementally. In a replay it only reads records up to
    the replay clock, so the board shows what was known at that moment."""

    def __init__(self, session_dir: Path) -> None:
        self.dir = Path(session_dir)
        self.offset = 0
        self.latest: dict[str, dict[str, Any]] = {}
        self.meta: dict[str, Any] = {}
        self._meta_mtime = 0.0
        self.idx: dict[str, str] = {}          # index name -> key, from universe.json
        self.lock = threading.RLock()          # held while reading the file and while building a view
        self._reading = threading.Lock()       # one reader at a time; others skip reading
        self._gz = None                        # open .gz reader (seeking a gzip file means decompressing again)
        self._pending: bytes | None = None     # a .gz line read past the replay clock, used on the next call

    # ---------------------------------------------------------------- reading
    def _load_meta(self) -> None:
        p = self.dir / "extra_segments.json"
        try:
            m = p.stat().st_mtime
            if m != self._meta_mtime:
                self.meta = json.loads(p.read_text(encoding="utf-8"))
                self._meta_mtime = m
        except (OSError, ValueError):
            pass
        if not self.idx:
            try:
                data = json.loads((self.dir / "universe.json").read_text(encoding="utf-8"))
                items = data["instruments"] if isinstance(data, dict) else data
                self.idx = {i["underlying"]: f"{i['segment']}:{i['security_id']}" for i in items if i.get("kind") == "IDX"}
            except (OSError, ValueError, KeyError, TypeError):
                pass

    def advance(self, now_ms: int | None = None, budget_s: float | None = ADVANCE_BUDGET_S) -> None:
        """Read new records up to now_ms, for at most budget_s seconds (None: to the end). When another request
        is already reading, return at once: the views show what has been read so far."""
        if not self._reading.acquire(blocking=False):
            return
        try:
            with self.lock:
                self._advance(now_ms, budget_s)
        finally:
            self._reading.release()

    def _advance(self, now_ms: int | None, budget_s: float | None = None) -> None:
        self._load_meta()
        plain, gz = self.dir / "observations.jsonl", self.dir / "observations.jsonl.gz"
        if plain.exists():
            with open(plain, "rb") as fh:
                self._read(fh, plain, now_ms, budget_s)
        elif gz.exists():
            if self._gz is None:
                self._gz = gzip.open(gz, "rb")
                self._gz.seek(self.offset)
            self._read(self._gz, None, now_ms, budget_s)

    def _read(self, fh, plain: Path | None, now_ms: int | None, budget_s: float | None) -> None:
        deadline = None if budget_s is None else time.monotonic() + budget_s
        n = 0
        if self.offset == 0 and now_ms is None and plain is not None:
            # Opened mid-session on a large file: the board shows latest quotes only, so start near
            # the end instead of parsing the whole morning (that made the first page load take minutes).
            size = plain.stat().st_size
            if size > BOARD_TAIL_BYTES:
                # Previous close / previous OI arrive once per instrument when the recorder subscribes,
                # so they sit in the skipped part: pick just those lines up first (a substring check).
                stop = size - BOARD_TAIL_BYTES
                for line in fh:
                    if fh.tell() > stop:
                        break
                    if b'"prev_close"' in line or b'"prev_oi"' in line:
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        cur = self.latest.setdefault(f"{rec.get('segment')}:{rec.get('security_id')}", {})
                        for f in ("prev_close", "prev_oi"):
                            if rec.get(f) is not None:
                                cur[f] = rec[f]
                fh.seek(size - BOARD_TAIL_BYTES)
                fh.readline()                 # skip to the start of a whole line
                self.offset = fh.tell()
        if plain is not None:
            fh.seek(self.offset)
        while True:
            n += 1
            if deadline is not None and n % 2000 == 0 and time.monotonic() > deadline:
                break             # the next request reads on from here
            if self._pending is not None:
                line, self._pending = self._pending, None
            else:
                line = fh.readline()
            if not line or not line.endswith(b"\n"):
                break             # end of file, or a line the recorder is still writing
            try:
                rec = json.loads(line)
            except ValueError:
                self.offset += len(line)
                continue
            if now_ms is not None and int(rec.get("receive_ms") or 0) > now_ms:
                if plain is None:
                    self._pending = line      # a .gz reader cannot cheaply step back
                break
            self.offset += len(line)
            k = f"{rec.get('segment')}:{rec.get('security_id')}"
            cur = self.latest.setdefault(k, {})
            for f in _FIELDS:
                v = rec.get(f)
                if v is not None:
                    cur[f] = v
            cur["t"] = rec.get("receive_ms")

    # ---------------------------------------------------------------- helpers
    def has_segments(self) -> bool:
        return bool(self.meta.get("contracts"))

    def _quote(self, k: str | None) -> dict[str, Any]:
        return self.latest.get(k or "", {})

    def spot(self, und: str) -> float | None:
        q = self._quote(self.idx.get(und))
        if not q:
            for k, c in (self.meta.get("contracts") or {}).items():
                if c.get("kind") == "EQ" and c.get("underlying") == und:
                    q = self._quote(k)
                    break
        return q.get("ltp")

    def _contracts(self, pred) -> list[tuple[str, dict]]:  # noqa: ANN001
        return [(k, c) for k, c in (self.meta.get("contracts") or {}).items() if pred(c)]


def _chg(now: Any, prev: Any) -> tuple[float | None, float | None]:
    if now is None or prev in (None, 0):
        return None, None
    d = now - prev
    return round(d, 2), round(d / prev * 100, 2)


def option_name(und: str, expiry: str, strike: float, kind: str) -> str:
    """'NIFTY 29 DEC 26000 CALL', as on the DhanHQ web app."""
    y, m, d = expiry.split("-")
    return f"{und} {int(d):02d} {_MONTHS[int(m) - 1]} {strike:g} {'CALL' if kind == 'CE' else 'PUT'}"


def _step(strikes: list[float]) -> float:
    s = sorted(set(strikes))
    diffs = [round(b - a, 4) for a, b in zip(s, s[1:]) if b > a]
    return min(diffs) if diffs else 50.0


def options_view(b: Board, group: str) -> dict[str, Any]:
    """Monthly options, ATM +/- N, calls and puts, with the user's columns."""
    want = "INDEX_OPTION" if group == "index" else "STOCK_OPTION"
    n = int(b.meta.get("strikes_shown") or 5)
    by_und: dict[str, list[tuple[str, dict]]] = {}
    for k, c in b._contracts(lambda c: c.get("group") == want):
        by_und.setdefault(c["underlying"], []).append((k, c))
    if group == "index":
        order = [u for u in INDEX_OPTION_ORDER if u in by_und or u in (b.meta.get("option_expiry") or {})]
    else:
        order = list(b.meta.get("option_stocks") or [])
        order += [u for u in by_und if u not in order]
    blocks = []
    for und in order:
        items = by_und.get(und, [])
        spot = b.spot(und)
        expiry = (b.meta.get("option_expiry") or {}).get(und)
        block: dict[str, Any] = {"underlying": und, "spot": spot, "expiry": expiry, "rows": []}
        if not items:
            block["status"] = "NOT SUBSCRIBED YET"
        elif spot is None:
            block["status"] = "WAITING FOR SPOT"
        else:
            step = _step([c["strike"] for _, c in items])
            atm = round(spot / step) * step
            block.update(atm=atm, step=step)
            lo, hi = atm - n * step - 1e-6, atm + n * step + 1e-6
            for k, c in sorted(items, key=lambda kc: (kc[1]["kind"], kc[1]["strike"])):
                if not lo <= c["strike"] <= hi:
                    continue
                q = b._quote(k)
                chg, pct = _chg(q.get("ltp"), q.get("prev_close"))
                oic, oipct = _chg(q.get("oi"), q.get("prev_oi"))
                block["rows"].append({
                    "name": option_name(und, c["expiry"], c["strike"], c["kind"]), "underlying": und,
                    "strike": c["strike"], "kind": c["kind"], "expiry": c["expiry"], "lot": c.get("lot"),
                    "atm": abs(c["strike"] - atm) < 1e-6, "moneyness": round((c["strike"] - atm) / step),
                    "spot": spot, "ltp": q.get("ltp"), "change": chg, "change_pct": pct,
                    "oi": q.get("oi"), "oi_change": oic, "oi_change_pct": oipct, "volume": q.get("volume"),
                    "updated_ms": q.get("t"),
                })
            block["status"] = "OK" if any(r["ltp"] is not None for r in block["rows"]) else "WAITING FOR QUOTES"
        blocks.append(block)
    return {"group": group, "strikes_each_side": n, "blocks": blocks, "decision_use": False,
            "source": "DhanHQ Data API market feed (recorder)", "available": b.has_segments(),
            "note": None if b.has_segments() else UNAVAILABLE_NOTE, "version": BOARD_VERSION}


def _quote_rows(b: Board, groups: tuple[str, ...]) -> list[dict[str, Any]]:
    rows = []
    for k, c in b._contracts(lambda c: c.get("group") in groups):
        q = b._quote(k)
        chg, pct = _chg(q.get("ltp"), q.get("prev_close"))
        rows.append({"symbol": c["underlying"], "group": c["group"], "expiry": c.get("expiry"),
                     "contract": c.get("symbol"), "ltp": q.get("ltp"), "change": chg, "change_pct": pct,
                     "open": q.get("open"), "high": q.get("high"), "low": q.get("low"),
                     "prev_close": q.get("prev_close"), "volume": q.get("volume"), "oi": q.get("oi"),
                     "updated_ms": q.get("t")})
    return sorted(rows, key=lambda r: r["symbol"])


def breadth(rows: list[dict[str, Any]]) -> dict[str, Any]:
    priced = [r for r in rows if r["change"] is not None]
    adv = sum(1 for r in priced if r["change"] > 0)
    dec = sum(1 for r in priced if r["change"] < 0)
    unch = len(priced) - adv - dec
    return {"advances": adv, "declines": dec, "unchanged": unch, "priced": len(priced), "members": len(rows),
            "ad_ratio": round(adv / dec, 2) if dec else None,
            "pct_advancing": round(adv / len(priced) * 100, 1) if priced else None,
            "high_low_52w": {"status": "INSUFFICIENT HISTORY",
                             "note": "52-week highs and lows need a year of daily closes; the live feed has the day only."}}


def markets_view(b: Board) -> dict[str, Any]:
    stocks = _quote_rows(b, ("STOCK",))
    return {"stocks": stocks, "etfs": _quote_rows(b, ("ETF",)), "mcx": _quote_rows(b, ("MCX",)),
            "fx": _quote_rows(b, ("CURRENCY",)),
            "breadth": breadth(stocks), "missing": b.meta.get("missing") or {},
            "limits": b.meta.get("limits") or {},
            "bonds": {"status": "NO PERMITTED SOURCE",
                      "note": "Bonds are not among the DhanHQ market feed segments (indices, NSE/BSE equity and "
                              "F&O, currency, MCX), and scraping web.dhan.co is not permitted."},
            "decision_use": False, "available": b.has_segments(),
            "note": None if b.has_segments() else UNAVAILABLE_NOTE, "version": BOARD_VERSION}


# ---------------------------------------------------------------- stock list (edited in the app)
def read_option_stocks(data_dir: Path) -> list[str]:
    try:
        items = json.loads((Path(data_dir) / "option_stocks.json").read_text(encoding="utf-8")).get("stocks", [])
        return [str(s).upper() for s in items][:MAX_OPTION_STOCKS]
    except (OSError, ValueError, AttributeError):
        return list(DEFAULT_OPTION_STOCKS)


def clean_option_stocks(items: list[str]) -> list[str]:
    out: list[str] = []
    for s in items:
        s = str(s).strip().upper()
        if not s:
            continue
        if not _SYMBOL.match(s):
            raise ValueError(f"'{s}' is not an NSE symbol (letters, digits, & and - only)")
        if s not in out:
            out.append(s)
    if len(out) > MAX_OPTION_STOCKS:
        raise ValueError(f"At most {MAX_OPTION_STOCKS} stocks (DhanHQ allows 5,000 instruments per connection; "
                         f"each stock at ATM +/- 7 strikes uses about 30).")
    return out


def save_option_stocks(data_dir: Path, items: list[str]) -> list[str]:
    stocks = clean_option_stocks(items)
    p = Path(data_dir) / "option_stocks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"stocks": stocks}, indent=1), encoding="utf-8")
    return stocks
