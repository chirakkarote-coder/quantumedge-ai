from datetime import datetime

from qe_recorder.packets import (IST, DepthLevel, datetime_to_ltt, decode_depth20_frame, decode_frame,
                                 depth20_disconnect_code, encode_depth20, encode_disconnect, encode_full,
                                 encode_oi, encode_quote, encode_ticker, feed_disconnect_code, ltt_to_datetime)


def test_ticker_roundtrip():
    (p,) = decode_frame(encode_ticker(0, 13, 24512.35, 1764742500))
    assert (p.kind, p.segment, p.security_id, p.ltp, p.ltt) == ("ticker", "IDX_I", "13", 24512.35, 1764742500)


def test_full_roundtrip_with_depth():
    depth = [DepthLevel(75 * (i + 1), 150, 2, 3, 100.0 - i * 0.05, 100.1 + i * 0.05) for i in range(5)]
    fr = encode_full(2, 45001, 100.05, 75, 1764742500, 100.0, 12000, 5000, 6000, 80000, 90000, 70000,
                     99.0, 98.0, 101.0, 97.5, depth)
    assert len(fr) == 162
    (p,) = decode_frame(fr)
    assert p.kind == "full" and p.segment == "NSE_FNO" and p.oi == 80000 and p.volume == 12000
    assert p.bid == 100.0 and p.ask == 100.1 and len(p.depth) == 5 and p.depth[4].bid == 99.8


def test_multiple_packets_in_one_frame():
    fr = encode_quote(0, 25, 52500.5, 0, 1, 0, 0, 0, 0, 1, 2, 3, 4) + encode_oi(2, 45001, 1234) + encode_ticker(0, 13, 1.5, 2)
    kinds = [p.kind for p in decode_frame(fr)]
    assert kinds == ["quote", "oi", "ticker"]


def test_disconnect_codes():
    assert feed_disconnect_code(encode_disconnect(807)) == 807
    assert feed_disconnect_code(encode_ticker(0, 13, 1.0, 1)) is None


def test_depth20_roundtrip():
    bids = [(100.0 - i * 0.05, 75, 1) for i in range(20)]
    fr = encode_depth20("BID", 2, 45001, bids, seq=9) + encode_depth20("ASK", 2, 45001, [(100.1, 50, 2)])
    sides = decode_depth20_frame(fr)
    assert [s.side for s in sides] == ["BID", "ASK"]
    assert sides[0].levels[19] == (99.05, 75, 1) and sides[0].seq == 9
    assert sides[1].levels[0] == (100.1, 50, 2) and sides[1].levels[1] == (0.0, 0, 0)
    assert depth20_disconnect_code(fr) is None


def test_ltt_ist_wallclock():
    dt = datetime(2026, 12, 3, 10, 15, 0, tzinfo=IST)
    assert ltt_to_datetime(datetime_to_ltt(dt)) == dt
    assert ltt_to_datetime(datetime_to_ltt(dt, False), False) == dt
