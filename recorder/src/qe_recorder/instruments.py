"""Instrument master loading and the v1 subscription universe.

The DhanHQ instrument master is a CSV published daily. Two variants exist
(compact ``SEM_*`` columns and a "detailed" file); the column names below cover
both but MUST be re-verified against the live file (spec Appendix E), since this
prototype was written without network access to it.

Universe per spec section 3.1: NIFTY and BANKNIFTY spot indices, current and next
futures, and options at ATM +/- N strikes for the nearest two expiries.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

MASTER_URL_DETAILED = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"
MASTER_URL_COMPACT = "https://images.dhan.co/api-data/api-scrip-master.csv"

# Index security ids on segment IDX_I (also used as option chain UnderlyingScrip).
UNDERLYINGS = {"NIFTY": "13", "BANKNIFTY": "25"}


@dataclass(frozen=True)
class Instrument:
    instrument_id: str       # canonical, e.g. NSE_IDX_NIFTY, NSE_FUT_NIFTY_2026-12-29, NSE_OPT_NIFTY_2026-12-09_24500_CE
    security_id: str
    segment: str             # IDX_I or NSE_FNO
    underlying: str          # NIFTY or BANKNIFTY
    kind: str                # IDX, FUT, CE, PE
    expiry: str | None = None  # YYYY-MM-DD
    strike: float | None = None
    lot_size: int | None = None
    tick_size: float | None = None
    symbol: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def index_instrument(name: str) -> Instrument:
    return Instrument(f"NSE_IDX_{name}", UNDERLYINGS[name], "IDX_I", name, "IDX", symbol=name, tick_size=0.01)


def make_id(underlying: str, kind: str, expiry: str | None, strike: float | None) -> str:
    if kind == "IDX":
        return f"NSE_IDX_{underlying}"
    if kind == "FUT":
        return f"NSE_FUT_{underlying}_{expiry}"
    return f"NSE_OPT_{underlying}_{expiry}_{strike:g}_{kind}"


# Column aliases: canonical name -> candidates found in either CSV variant.
_COLS = {
    "exch": ["SEM_EXM_EXCH_ID", "EXCH_ID"],
    "segment": ["SEM_SEGMENT", "SEGMENT"],
    "security_id": ["SEM_SMST_SECURITY_ID", "SECURITY_ID"],
    "instrument": ["SEM_INSTRUMENT_NAME", "INSTRUMENT"],
    "underlying": ["UNDERLYING_SYMBOL", "SM_SYMBOL_NAME"],
    "symbol": ["SEM_TRADING_SYMBOL", "SYMBOL_NAME", "DISPLAY_NAME", "SEM_CUSTOM_SYMBOL"],
    "expiry": ["SEM_EXPIRY_DATE", "SM_EXPIRY_DATE", "EXPIRY_DATE"],
    "strike": ["SEM_STRIKE_PRICE", "STRIKE_PRICE"],
    "option_type": ["SEM_OPTION_TYPE", "OPTION_TYPE"],
    "lot": ["SEM_LOT_UNITS", "LOT_SIZE"],
    "tick": ["SEM_TICK_SIZE", "TICK_SIZE"],
}


def _pick(row: dict, key: str) -> str:
    for c in _COLS[key]:
        v = row.get(c)
        if v not in (None, ""):
            return v.strip()
    return ""


def _underlying_of(row: dict) -> str | None:
    u = _pick(row, "underlying").upper()
    if u in UNDERLYINGS:
        return u
    # Compact file: trading symbol looks like "NIFTY-Dec2026-FUT" or "BANKNIFTY-Dec2026-52000-CE".
    sym = _pick(row, "symbol").upper()
    head = sym.split("-")[0].split(" ")[0]
    return head if head in UNDERLYINGS else None


def _tick(raw: str) -> float | None:
    if not raw:
        return None
    t = float(raw)
    # Some master files express tick size in paise (5.0 == Rs 0.05). Verify in Appendix E.
    return round(t / 100, 4) if t >= 1 else t


def parse_master(text: str) -> list[Instrument]:
    """Extract NIFTY/BANKNIFTY index futures and options from the master CSV text."""
    out: list[Instrument] = []
    for row in csv.DictReader(io.StringIO(text)):
        if _pick(row, "exch").upper() != "NSE":
            continue
        inst = _pick(row, "instrument").upper()
        if inst not in ("FUTIDX", "OPTIDX"):
            continue
        und = _underlying_of(row)
        if not und:
            continue
        expiry = _pick(row, "expiry")[:10] or None
        lot = _pick(row, "lot")
        if inst == "FUTIDX":
            kind, strike = "FUT", None
        else:
            kind = _pick(row, "option_type").upper()
            if kind not in ("CE", "PE"):
                continue
            strike = float(_pick(row, "strike"))
        out.append(Instrument(
            instrument_id=make_id(und, kind, expiry, strike),
            security_id=_pick(row, "security_id").split(".")[0],
            segment="NSE_FNO", underlying=und, kind=kind, expiry=expiry, strike=strike,
            lot_size=int(float(lot)) if lot else None, tick_size=_tick(_pick(row, "tick")),
            symbol=_pick(row, "symbol"),
        ))
    return out


class MasterError(RuntimeError):
    """The instrument master could not be downloaded, or the file is incomplete."""


MIN_MASTER_LINES = 100_000   # the full DhanHQ list has ~223,000 lines (Dec 2026); 14 Dec had 108k, 23 Dec ~8.6 MB


def master_problem(text: str, min_lines: int = 0) -> str | None:
    """Why this master CSV text cannot be used, or None when it looks complete.

    14 Dec 2026: the day's file stopped downloading half way (18 of 38 MB, cut mid-line, every NSE
    index option missing). The recorder kept re-reading it and quit with "parsed to zero contracts",
    so there was no live data and no paper trades all day."""
    if not text.strip():
        return "the file is empty"
    if not text.endswith("\n"):
        return "the file ends in the middle of a line (the download was cut off)"
    if min_lines:
        n = text.count("\n")
        if n < min_lines:
            return f"it has only {n:,} lines; the full list has over {min_lines:,} (the download was cut off)"
    unds = {i.underlying for i in parse_master(text) if i.kind in ("CE", "PE")}
    missing = sorted(set(UNDERLYINGS) - unds)
    if missing:
        return f"it has no {' or '.join(missing)} options"
    return None


def download_master(dest: Path, url: str = MASTER_URL_DETAILED, timeout: float = 60,
                    min_lines: int = MIN_MASTER_LINES) -> Path:
    """Download to ``<dest>.part`` and move it into place only when it is complete and usable, so a
    cut-off download never leaves a broken file under the day's name. Raises MasterError otherwise."""
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=True) as r:
            r.raise_for_status()
            expected = r.headers.get("content-length")
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
                    got += len(chunk)
        if expected and r.headers.get("content-encoding") in (None, "", "identity") and got != int(expected):
            raise MasterError(f"download incomplete: {got} of {expected} bytes")
        why = master_problem(tmp.read_text(encoding="utf-8", errors="replace"), min_lines)
        if why:
            raise MasterError(f"downloaded instrument master is not usable: {why}")
        tmp.replace(dest)
    except MasterError:
        tmp.unlink(missing_ok=True)
        raise
    except Exception as e:  # network errors, HTTP errors
        tmp.unlink(missing_ok=True)
        raise MasterError(f"download failed: {type(e).__name__}: {e}"[:300]) from e
    return dest


def load_master(dest: Path, *, download=download_master, attempts: int = 3, waits=(5, 20), sleep=None,
                log=print, min_lines: int = MIN_MASTER_LINES) -> list[Instrument]:
    """The day's NIFTY/BANKNIFTY contracts, downloading the master when the file is missing or unusable.

    A file already there that is incomplete is renamed to ``<name>.bad`` (kept for checking) and
    downloaded again, up to ``attempts`` times. Raises MasterError when no usable file can be had."""
    import time

    sleep = sleep or time.sleep
    if dest.exists():
        text = dest.read_text(encoding="utf-8", errors="replace")
        why = master_problem(text, min_lines)
        if why is None:
            return parse_master(text)
        bad = dest.with_name(dest.name + ".bad")
        log(f"Today's instrument master {dest.name} is not usable ({why}); downloading it again.")
        dest.replace(bad)
    err: Exception | None = None
    for n in range(attempts):
        if n:
            sleep(waits[min(n - 1, len(waits) - 1)])
        try:
            log("Downloading today's instrument master ..." + (f" (try {n + 1} of {attempts})" if n else ""))
            download(dest)
            return parse_master(dest.read_text(encoding="utf-8", errors="replace"))
        except MasterError as e:
            err = e
            log(f"Instrument master: {e}")
    raise MasterError(f"Could not get a complete DhanHQ instrument master after {attempts} tries ({err}). "
                      "Without it the recorder cannot find the NIFTY/BANKNIFTY options, so there is no live data "
                      "and no paper trading. Check the internet connection, then press Start recorder.")



def strike_step(strikes: list[float]) -> float:
    s = sorted(set(strikes))
    diffs = [round(b - a, 4) for a, b in zip(s, s[1:]) if b > a]
    return min(diffs) if diffs else 50.0


def live_contracts(master: list[Instrument], underlying: str, today: date) -> list[Instrument]:
    return [i for i in master if i.underlying == underlying and i.expiry and i.expiry >= today.isoformat()]


def futures_for(master: list[Instrument], underlying: str, today: date, n_futures: int = 2) -> list[Instrument]:
    live = live_contracts(master, underlying, today)
    return sorted((i for i in live if i.kind == "FUT"), key=lambda i: i.expiry)[:n_futures]


def option_window(master: list[Instrument], underlying: str, spot: float, today: date,
                  strikes_each_side: int = 15, n_expiries: int = 2) -> tuple[list[Instrument], float, float]:
    """Options at ATM +/- N strikes for the nearest expiries. Returns (contracts, atm, strike step)."""
    opts = [i for i in live_contracts(master, underlying, today) if i.kind in ("CE", "PE")]
    expiries = sorted({i.expiry for i in opts})[:n_expiries]
    chosen: list[Instrument] = []
    step_all = strike_step([i.strike for i in opts]) if opts else 50.0
    atm_all = round(spot / step_all) * step_all
    for exp in expiries:
        ex_opts = [i for i in opts if i.expiry == exp]
        step = strike_step([i.strike for i in ex_opts])
        atm = round(spot / step) * step
        lo, hi = atm - strikes_each_side * step, atm + strikes_each_side * step
        chosen.extend(sorted((i for i in ex_opts if lo - 1e-6 <= i.strike <= hi + 1e-6),
                             key=lambda i: (i.strike, i.kind)))
    return chosen, atm_all, step_all


def select_universe(master: list[Instrument], spot: dict[str, float], today: date,
                    strikes_each_side: int = 15, n_expiries: int = 2, n_futures: int = 2) -> list[Instrument]:
    """Pick the full v1 subscription set given the current spot for each underlying."""
    chosen: list[Instrument] = []
    for und in UNDERLYINGS:
        chosen.append(index_instrument(und))
        chosen.extend(futures_for(master, und, today, n_futures))
        if und in spot:
            chosen.extend(option_window(master, und, spot[und], today, strikes_each_side, n_expiries)[0])
    return chosen


def save_universe(path: Path, instruments: list[Instrument]) -> None:
    path.write_text(json.dumps([i.to_dict() for i in instruments], indent=1))


def load_universe(path: Path) -> list[Instrument]:
    return [Instrument(**d) for d in json.loads(path.read_text())]
