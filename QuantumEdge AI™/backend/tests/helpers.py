from datetime import datetime

from qe.common.clock import IST
from qe.common.enums import Provenance
from qe.common.models import Instrument, Observation


def ms(h: int, m: int, s: int = 0, day=(2026, 12, 3)) -> int:
    return int(datetime(*day, h, m, s, tzinfo=IST).timestamp() * 1000)


def universe():
    return {i.instrument_id: i for i in [
        Instrument("NSE_IDX_NIFTY", "13", "IDX_I", "NIFTY", "IDX", tick_size=0.05),
        Instrument("NSE_FUT_NIFTY_2026-12-29", "1", "NSE_FNO", "NIFTY", "FUT", "2026-12-29", lot_size=75),
        Instrument("NSE_OPT_NIFTY_2026-12-09_24500_CE", "2", "NSE_FNO", "NIFTY", "CE", "2026-12-09", 24500.0, 75),
        Instrument("NSE_OPT_NIFTY_2026-12-09_24600_CE", "3", "NSE_FNO", "NIFTY", "CE", "2026-12-09", 24600.0, 75),
    ]}


def obs(iid, t, ltp=None, bid=None, ask=None, bq=750, aq=750, seq=None, prov=Provenance.REAL):
    return Observation(iid, t, t + 10, t + 12, ltp=ltp, bid=bid, ask=ask, bid_qty=bq, ask_qty=aq,
                       provenance=prov, seq=seq)
