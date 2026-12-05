"""Extra DhanHQ index subscriptions for the recorder (display only).

Adds India VIX, FINNIFTY, MIDCPNIFTY, SENSEX and NIFTY sector indices to the
recorder's market feed, using the same paid DhanHQ Data API connection. Security
IDs are looked up by name in the day's instrument master (no hard-coded IDs);
anything not found is recorded as an event and stays UNAVAILABLE in the app.

These indices never start a decision cycle: the platform only decides on the
underlyings in config (NIFTY and BANKNIFTY). Strike re-centring, depth and the
option chain also stay limited to NIFTY and BANKNIFTY.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

# name -> (exchange, accepted spellings in the instrument master, normalised: upper, no spaces/underscores/hyphens)
EXTRA_INDICES: dict[str, tuple[str, set[str]]] = {
    "INDIAVIX": ("NSE", {"INDIAVIX"}),
    "FINNIFTY": ("NSE", {"FINNIFTY", "NIFTYFINSERVICE", "NIFTYFINANCIALSERVICES"}),
    "MIDCPNIFTY": ("NSE", {"MIDCPNIFTY", "NIFTYMIDSELECT", "NIFTYMIDCAPSELECT"}),
    "SENSEX": ("BSE", {"SENSEX", "BSESENSEX", "SPBSESENSEX"}),
    "NIFTYIT": ("NSE", {"NIFTYIT"}),
    "NIFTYAUTO": ("NSE", {"NIFTYAUTO"}),
    "NIFTYFMCG": ("NSE", {"NIFTYFMCG"}),
    "NIFTYPHARMA": ("NSE", {"NIFTYPHARMA"}),
    "NIFTYMETAL": ("NSE", {"NIFTYMETAL"}),
    "NIFTYREALTY": ("NSE", {"NIFTYREALTY"}),
    "NIFTYENERGY": ("NSE", {"NIFTYENERGY"}),
    "NIFTYPSUBANK": ("NSE", {"NIFTYPSUBANK"}),
    "NIFTYPVTBANK": ("NSE", {"NIFTYPVTBANK", "NIFTYPRIVATEBANK"}),
    "NIFTYMEDIA": ("NSE", {"NIFTYMEDIA"}),
}

_SYM_COLS = ("SEM_TRADING_SYMBOL", "SM_SYMBOL_NAME", "SYMBOL_NAME", "UNDERLYING_SYMBOL", "DISPLAY_NAME", "SEM_CUSTOM_SYMBOL")
_EXCH_COLS = ("SEM_EXM_EXCH_ID", "EXCH_ID")
_SID_COLS = ("SEM_SMST_SECURITY_ID", "SECURITY_ID")
_INST_COLS = ("SEM_INSTRUMENT_NAME", "INSTRUMENT")
_SEG_COLS = ("SEM_SEGMENT", "SEGMENT")


def _norm(s: str) -> str:
    return "".join(ch for ch in s.upper() if ch.isalnum())


def _first(row: dict, cols: tuple[str, ...]) -> str:
    for c in cols:
        v = row.get(c)
        if v not in (None, ""):
            return v.strip()
    return ""


def find_extra_indices(master_csv: str) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Return ({name: (exchange, security_id)}, [names not found]) from the master CSV text.
    Only rows marked as an index (instrument INDEX or segment I) are considered."""
    found: dict[str, tuple[str, str]] = {}
    for row in csv.DictReader(io.StringIO(master_csv)):
        inst = _first(row, _INST_COLS).upper()
        seg = _first(row, _SEG_COLS).upper()
        if inst != "INDEX" and seg != "I":
            continue
        exch = _first(row, _EXCH_COLS).upper()
        sid = _first(row, _SID_COLS)
        if not sid:
            continue
        names = {_norm(row.get(c) or "") for c in _SYM_COLS} - {""}
        for name, (want_exch, spellings) in EXTRA_INDICES.items():
            if name not in found and exch == want_exch and names & spellings:
                found[name] = (exch, sid)
    missing = [n for n in EXTRA_INDICES if n not in found]
    return found, missing


def install() -> None:
    """Patch the recorder so `record` also subscribes the extra indices."""
    from qe_recorder import recorder as rec_mod
    from qe_recorder.instruments import UNDERLYINGS, Instrument

    base = rec_mod.Recorder

    class ExtendedRecorder(base):  # type: ignore[misc, valid-type]
        def _maybe_recentre(self, und: str) -> None:
            if und in UNDERLYINGS:            # only NIFTY and BANKNIFTY have option windows
                super()._maybe_recentre(und)

        async def run(self, until):  # noqa: ANN001
            master = Path(self.s.data_dir) / "master" / f"instruments_{self.today.isoformat()}.csv"
            try:
                found, missing = find_extra_indices(master.read_text(encoding="utf-8", errors="replace"))
            except OSError as e:
                found, missing = {}, list(EXTRA_INDICES)
                self.store.event("extra_indices_error", error=type(e).__name__)
            extra = [Instrument(f"{exch}_IDX_{name}", sid, "IDX_I", name, "IDX", symbol=name, tick_size=0.01)
                     for name, (exch, sid) in found.items()]
            if extra:
                await self._subscribe(extra)
            self.store.event("extra_indices", subscribed=sorted(found), missing=missing,
                             note="display only; no decisions run on these")
            await super().run(until)

    rec_mod.Recorder = ExtendedRecorder
