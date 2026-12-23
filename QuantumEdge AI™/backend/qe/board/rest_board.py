"""Market board from the DhanHQ market-quote API, for when no live recording is followed.

Same tables as the live board (qe.board.board), filled by POST /v2/marketfeed/quote:
one request for the indices, stocks, ETFs and MCX futures, then one for the option
windows (ATM +/- 5 around the spots just fetched). Outside market hours the values
are the previous session's last prices (LAST CLOSE). Previous-day OI is not in the
quote response, so OI change stays blank here. Display only; never a decision input.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..api import dhan_credentials as dc
from ..context.dhan_quotes import IST, _latest_master, index_ids, market_open
from .board import Board, read_option_stocks

QUOTE_URL = "https://api.dhan.co/v2/marketfeed/quote"
CACHE_OPEN_S = 10     # DhanHQ market quote: 1 request/s, 1,000 instruments each
CACHE_CLOSED_S = 900
MAX_PER_REQUEST = 1000
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"   # DhanHQ's public instrument list


MIN_MASTER_LINES = 100_000   # the full list has ~223,000 lines; cut-off downloads on 14 and 23 Dec 2026 had far fewer


def _download_master(dest: Path) -> Path:
    import httpx
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with httpx.stream("GET", MASTER_URL, timeout=90, follow_redirects=True) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    # 14 Dec 2026: a download cut off half way left a file without any index options. Never keep one.
    with open(tmp, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - 1))
        ends_ok = f.read(1) == b"\n"
    data = tmp.read_bytes()
    if not ends_ok or b",OPTIDX," not in data or data.count(b"\n") < MIN_MASTER_LINES:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"the instrument list download was incomplete ({size / 1e6:.1f} MB)")
    tmp.replace(dest)
    return dest


def _tools(app_root: Path):  # noqa: ANN202
    p = str(Path(app_root) / "tools")
    if p not in sys.path:
        sys.path.insert(0, p)
    import extra_segments  # type: ignore
    return extra_segments


class RestBoard(Board):
    """A Board whose quotes come from one REST snapshot instead of the session file."""

    def __init__(self) -> None:
        super().__init__(Path("."))
        self.source = "REST"

    def advance(self, now_ms: int | None = None) -> None:  # the snapshot is fixed
        return None


class RestBoardService:
    def __init__(self, env_path: Path, data_dir: Path, app_root: Path,
                 post: Callable[..., tuple[int, bytes]] = dc._default_post, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, download: Callable[[Path], Path] = _download_master,
                 background: bool = False, first_wait_s: float = 3.0):
        self.download = download
        # background=True (the app): a page request never waits for DhanHQ. A stale snapshot is served at once
        # and refreshed in a thread. Before (11 Dec 2026) every request that needed it could wait several seconds
        # (two quote calls 1.1 s apart, a 30 MB instrument-list scan on the first call of the day), and the
        # dashboard summaries gave up after 20 s.
        self.background, self.first_wait_s = background, first_wait_s
        self._refreshing: threading.Thread | None = None
        self._dl: dict[str, Any] = {"state": None, "t": 0.0, "error": None}
        self.env_path, self.data_dir, self.app_root = env_path, data_dir, app_root
        self.post, self.clock, self.sleep = post, clock, sleep
        self.lock = threading.Lock()
        self.board: RestBoard | None = None
        self.status: dict[str, Any] = {}
        self.t = 0.0
        self._cat_key: tuple | None = None
        self._cat = None

    def _stale(self) -> bool:
        ttl = CACHE_OPEN_S if market_open() else CACHE_CLOSED_S
        return (not self.status or self.clock() - self.t >= ttl
                or (self.status.get("status") != "OK" and self.clock() - self.t >= 30))

    def _refresh(self) -> None:
        board, status = self._build()
        if board is None:
            board, status = self._saved(status)
        with self.lock:
            self.board, self.status, self.t = board, status, self.clock()

    def get(self) -> tuple[RestBoard | None, dict[str, Any]]:
        if not self.background:
            with self.lock:
                if self._stale():
                    self.board, self.status = self._build()
                    if self.board is None:
                        self.board, self.status = self._saved(self.status)
                    self.t = self.clock()
                return self.board, self.status
        with self.lock:
            stale, first = self._stale(), not self.status
            th = self._refreshing
            if stale and (th is None or not th.is_alive()):
                th = self._refreshing = threading.Thread(target=self._refresh_safe, name="rest-board", daemon=True)
                th.start()
            board, status = self.board, self.status
        if first and th is not None:
            th.join(self.first_wait_s)                  # first call: wait briefly, then answer with what there is
            with self.lock:
                board, status = self.board, self.status
            if not status:
                status = {"status": "LOADING", "message": "Fetching the DhanHQ quote snapshot; it appears within a few seconds."}
        return board, status

    def _refresh_safe(self) -> None:
        try:
            self._refresh()
        except Exception as e:  # noqa: BLE001 - a failed refresh keeps the previous snapshot
            with self.lock:
                self.t = self.clock()
                if not self.status:
                    self.status = {"status": "ERROR", "message": f"DhanHQ quote snapshot failed ({type(e).__name__})"}

    def _saved(self, failed: dict[str, Any]) -> tuple[RestBoard | None, dict[str, Any]]:
        """DhanHQ could not be asked: show the newest snapshot saved in data/csv/quotes instead."""
        from ..datalib import quotes_csv
        snap = quotes_csv.load_last(self.data_dir)
        if not snap:
            return None, failed
        b = RestBoard()
        b.idx, b.latest = snap["idx"], snap["latest"]
        unders = {c["underlying"] for c in snap["contracts"].values() if c.get("kind") in ("CE", "PE")}
        expiry: dict[str, str] = {}
        for c in snap["contracts"].values():
            if c.get("kind") in ("CE", "PE") and c.get("expiry"):
                expiry.setdefault(c["underlying"], c["expiry"])
        b.meta = {"contracts": snap["contracts"], "strikes_shown": 5,
                  "option_stocks": [s for s in read_option_stocks(self.data_dir) if s in unders],
                  "option_expiry": expiry, "missing": {}, "limits": {"per_request": MAX_PER_REQUEST}}
        when = datetime.fromtimestamp(snap["fetched_ms"] / 1000, IST).strftime("%d %b %Y %H:%M")
        return b, {**failed, "status": "SAVED", "saved_ms": snap["fetched_ms"], "saved_file": snap["file"],
                   "message": f"Showing the last saved DhanHQ snapshot ({when} IST, data/csv/quotes/{snap['file']}). "
                              f"A fresh fetch failed: {failed.get('message', '')}"}

    # ------------------------------------------------------------------ fetch
    def _fetch_master(self) -> str:
        """Download DhanHQ's public instrument list in the background (once; retried after 10 minutes)."""
        d = self._dl
        if d["state"] == "RUNNING":
            return "Downloading DhanHQ's instrument list (about 30 MB, once); breadth and the quote boards appear when it finishes."
        if d["state"] == "FAILED" and self.clock() - d["t"] < 600:
            return (f"Could not download DhanHQ's instrument list ({d['error']}). It retries every 10 minutes; "
                    "run.bat option 5 also downloads it.")
        dest = Path(self.data_dir) / "master" / f"instruments_{datetime.now(IST).date().isoformat()}.csv"

        def run() -> None:
            try:
                self.download(dest)
                d.update(state="DONE", error=None)
                self.t = 0.0                       # rebuild on the next request
            except Exception as e:  # noqa: BLE001
                d.update(state="FAILED", error=f"{type(e).__name__}: {e}"[:200], t=self.clock())

        d.update(state="RUNNING", t=self.clock())
        threading.Thread(target=run, name="master-download", daemon=True).start()
        return "Downloading DhanHQ's instrument list (about 30 MB, once); breadth and the quote boards appear when it finishes."

    def _quote(self, body: dict[str, list[int]], headers: dict[str, str]) -> tuple[dict | None, str | None]:
        try:
            code, raw = self.post(QUOTE_URL, json.dumps(body).encode(), headers, 15.0)
        except Exception as e:  # noqa: BLE001
            return None, f"Could not reach api.dhan.co ({type(e).__name__})."
        try:
            j = json.loads(raw or b"{}")
        except ValueError:
            j = {}
        if code != 200 or j.get("status") != "success":
            return None, {401: "DhanHQ rejected the token (expired?). Generate a new one on web.dhan.co.",
                          403: "DhanHQ refused market quotes. Check that the Data API subscription is active.",
                          429: "DhanHQ rate limit; retrying shortly."}.get(code, f"DhanHQ refused the request (HTTP {code}).")
        return j.get("data") or {}, None

    def _build(self) -> tuple[RestBoard | None, dict[str, Any]]:
        now = datetime.fromtimestamp(self.clock(), IST)
        base = {"source_mode": "REST", "fetched_ms": int(self.clock() * 1000), "market_open": market_open(now)}
        vals = dc.read_env(self.env_path)
        cid, tok = vals.get("DHAN_CLIENT_ID", ""), vals.get("DHAN_ACCESS_TOKEN", "")
        if not cid or not tok:
            return None, {**base, "status": "NOT CONFIGURED",
                          "message": "No DhanHQ token in .env to fetch last prices. Add it in Administration › DhanHQ."}
        master = _latest_master(self.data_dir)
        if master is None:
            return None, {**base, "status": "NO MASTER", "message": self._fetch_master()}
        X = _tools(self.app_root)
        key = (str(master), master.stat().st_mtime, now.date())
        if key != self._cat_key:
            self._cat = X.scan_master(master.read_text(encoding="utf-8", errors="replace"), now.date())
            self._cat_key = key
        cat = self._cat
        stocks = [s for s in read_option_stocks(self.data_dir) if s in cat.options]
        ids, _ = index_ids(self.data_dir, self.app_root)
        headers = {"Content-Type": "application/json", "Accept": "application/json", "client-id": cid, "access-token": tok}

        contracts: dict[str, dict] = {}
        for c in cat.eq.values():
            if c["group"] in ("STOCK", "ETF") or c["underlying"] in stocks:
                contracts[X.key(c)] = c
        for c in cat.mcx.values():
            contracts[X.key(c)] = c
        body: dict[str, list[int]] = {"IDX_I": [int(x) for x in ids.values()]}
        for c in contracts.values():
            body.setdefault(c["seg"], []).append(int(c["sid"]))
        data, err = self._quote(body, headers)
        if err:
            return None, {**base, "status": "REJECTED", "message": err}

        b = RestBoard()
        b.idx = {name: f"IDX_I:{sid}" for name, sid in ids.items()}
        self._fill(b, data)
        # option windows around the spots just fetched
        opt_body: dict[str, list[int]] = {}
        for und in list(X.INDEX_OPTIONS) + stocks:
            cs = cat.options.get(und)
            spot = b.spot(und) if und in b.idx else b._quote(f"NSE_EQ:{(cat.eq.get(und) or {}).get('sid')}").get("ltp")
            if not cs or not spot:
                continue
            win, _atm, _step = X.window(cs, spot, X.STRIKES_SHOWN)
            for c in win:
                contracts[X.key(c)] = c
                opt_body.setdefault(c["seg"], []).append(int(c["sid"]))
        if opt_body and sum(len(v) for v in opt_body.values()) <= MAX_PER_REQUEST:
            self.sleep(1.1)                       # DhanHQ allows one quote request per second
            data2, err2 = self._quote(opt_body, headers)
            if data2:
                self._fill(b, data2)
        b.meta = {"contracts": contracts, "strikes_shown": X.STRIKES_SHOWN, "option_stocks": stocks,
                  "option_expiry": cat.expiry, "missing": cat.missing,
                  "limits": {"per_request": MAX_PER_REQUEST, "per_connection": 5000, "per_message": 100}}
        try:
            from ..datalib import quotes_csv
            quotes_csv.save_snapshot(self.data_dir, b.latest, contracts, b.idx, base["fetched_ms"])
        except OSError:
            pass
        status = {**base, "status": "OK", "master": master.name,
                  "message": ("Market open: DhanHQ quote snapshot, refreshed every 10 seconds. The live feed streams faster once the recorder is running."
                              if base["market_open"] else
                              "Market closed: last prices of the previous session from the DhanHQ quote API (LAST CLOSE). OI change needs the live feed.")}
        return b, status

    @staticmethod
    def _fill(b: RestBoard, data: dict) -> None:
        t = int(time.time() * 1000)
        for seg, items in (data or {}).items():
            for sid, q in (items or {}).items():
                if not isinstance(q, dict):
                    continue
                last = q.get("last_price")
                ohlc = q.get("ohlc") or {}
                nc = q.get("net_change")
                prev = round(last - nc, 2) if last is not None and nc is not None else None
                b.latest[f"{seg}:{sid}"] = {"ltp": last, "open": ohlc.get("open"), "high": ohlc.get("high"),
                                             "low": ohlc.get("low"), "prev_close": prev, "volume": q.get("volume"),
                                             "oi": q.get("oi"), "t": t}
