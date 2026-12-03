from datetime import date

from qe_recorder.instruments import option_window, parse_master, select_universe

COMPACT = """SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_INSTRUMENT_NAME,SEM_EXPIRY_CODE,SEM_TRADING_SYMBOL,SEM_LOT_UNITS,SEM_CUSTOM_SYMBOL,SEM_EXPIRY_DATE,SEM_STRIKE_PRICE,SEM_OPTION_TYPE,SEM_TICK_SIZE,SEM_EXPIRY_FLAG,SEM_EXCH_INSTRUMENT_TYPE,SEM_SERIES,SM_SYMBOL_NAME
NSE,D,35001,FUTIDX,0,NIFTY-Dec2026-FUT,75.0,NIFTY DEC FUT,2026-12-29 14:30:00,-0.01000,XX,5.0000,M,FUTIDX,NA,
NSE,D,35002,OPTIDX,0,NIFTY-Dec2026-24500-CE,75.0,NIFTY 09 DEC 24500 CALL,2026-12-08 14:30:00,24500.00000,CE,5.0000,W,OP,NA,
NSE,D,35003,OPTIDX,0,NIFTY-Dec2026-24550-PE,75.0,NIFTY 09 DEC 24550 PUT,2026-12-08 14:30:00,24550.00000,PE,5.0000,W,OP,NA,
NSE,D,35004,OPTIDX,0,BANKNIFTY-Dec2026-52500-CE,35.0,BANKNIFTY DEC 52500 CALL,2026-12-29 14:30:00,52500.00000,CE,5.0000,M,OP,NA,
NSE,D,35005,OPTIDX,0,FINNIFTY-Dec2026-24500-CE,65.0,FINNIFTY,2026-12-29 14:30:00,24500.00000,CE,5.0000,M,OP,NA,
NSE,E,2885,EQUITY,0,RELIANCE,1.0,Reliance,,,,5.0000,NA,ES,EQ,
BSE,D,1,FUTIDX,0,SENSEX-Dec2026-FUT,10,SENSEX,2026-12-24 14:30:00,,XX,5.0,M,FUTIDX,NA,
"""


def test_parse_compact_master():
    insts = {i.security_id: i for i in parse_master(COMPACT)}
    assert set(insts) == {"35001", "35002", "35003", "35004"}
    f = insts["35001"]
    assert (f.kind, f.underlying, f.expiry, f.lot_size, f.tick_size) == ("FUT", "NIFTY", "2026-12-29", 75, 0.05)
    o = insts["35003"]
    assert (o.kind, o.strike, o.instrument_id) == ("PE", 24550.0, "NSE_OPT_NIFTY_2026-12-08_24550_PE")


def test_option_window_and_universe():
    from qe_recorder.simulate import synthetic_master

    today = date(2026, 12, 3)
    master = synthetic_master(today, {"NIFTY": 24500.0, "BANKNIFTY": 52500.0})
    opts, atm, step = option_window(master, "NIFTY", 24512.0, today, 15, 2)
    assert step == 50 and atm == 24500
    assert len({o.expiry for o in opts}) == 2 and len(opts) == 2 * 31 * 2
    bn, _, _ = option_window(master, "BANKNIFTY", 52480.0, today, 15, 1)
    assert len({o.expiry for o in bn}) == 1 and len(bn) == 31 * 2
    uni = select_universe(master, {"NIFTY": 24512.0, "BANKNIFTY": 52480.0}, today, 15, 1)
    kinds = [i.kind for i in uni]
    assert kinds.count("IDX") == 2 and kinds.count("FUT") == 4
