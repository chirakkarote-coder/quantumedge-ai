"""DhanHQ v2 Live Market Feed binary packet codec.

Layouts follow the official ``dhanhq`` Python SDK (v2.3.0, ``marketfeed.py``).
Every packet starts with an 8-byte little-endian header:

    byte 0      response code (2 ticker, 4 quote, 5 OI, 6 prev close, 7 status, 8 full, 50 disconnect)
    bytes 1-2   message length
    byte 3      exchange segment (0 IDX_I, 1 NSE_EQ, 2 NSE_FNO, ...)
    bytes 4-7   security id

One WebSocket frame can carry more than one packet, so ``decode_frame`` walks the
frame using the known size for each response code.

The encoders exist so the simulator and the tests can produce byte-exact frames.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

# Exchange segment codes used in the binary header.
SEGMENTS = {0: "IDX_I", 1: "NSE_EQ", 2: "NSE_FNO", 3: "NSE_CURRENCY", 4: "BSE_EQ", 5: "MCX_COMM", 7: "BSE_CURRENCY", 8: "BSE_FNO"}
SEGMENT_CODES = {v: k for k, v in SEGMENTS.items()}

# Subscription request codes (JSON "RequestCode").
REQ_TICKER, REQ_QUOTE, REQ_FULL, REQ_DISCONNECT = 15, 17, 21, 12

# Response codes and fixed packet sizes.
TICKER, QUOTE, OI, PREV_CLOSE, STATUS, FULL, DISCONNECT = 2, 4, 5, 6, 7, 8, 50
PACKET_SIZES = {TICKER: 16, QUOTE: 50, OI: 12, PREV_CLOSE: 16, STATUS: 8, FULL: 162, DISCONNECT: 10}

DISCONNECT_REASONS = {
    805: "Too many active WebSocket connections",
    806: "Data API subscription required",
    807: "Access token expired",
    808: "Invalid client ID",
    809: "Authentication failed",
}

_HDR = struct.Struct("<BHBI")
_TICKER = struct.Struct("<BHBIfI")
_QUOTE = struct.Struct("<BHBIfHIfIIIffff")
_OI = struct.Struct("<BHBII")
_FULL = struct.Struct("<BHBIfHIfIIIIIIffff100s")
_DEPTH = struct.Struct("<IIHHff")
_DISC = struct.Struct("<BHBIH")


def ltt_to_datetime(epoch: int, ist_wallclock: bool = True) -> datetime | None:
    """Convert the feed's last-trade-time field to an aware IST datetime.

    DhanHQ is widely reported to encode LTT as IST wall-clock seconds written as if
    they were UTC (the SDK prints it with a UTC formatter and gets IST clock time).
    ``ist_wallclock=True`` applies that reading. The DQ suite's clock-offset check
    flags a ~5h30m skew if this assumption turns out to be wrong for your account.
    """
    if not epoch:
        return None
    if ist_wallclock:
        return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=IST)
    return datetime.fromtimestamp(epoch, timezone.utc).astimezone(IST)


def datetime_to_ltt(dt: datetime, ist_wallclock: bool = True) -> int:
    if ist_wallclock:
        return int(dt.astimezone(IST).replace(tzinfo=timezone.utc).timestamp())
    return int(dt.timestamp())


@dataclass
class DepthLevel:
    bid_qty: int
    ask_qty: int
    bid_orders: int
    ask_orders: int
    bid: float
    ask: float


@dataclass
class Packet:
    kind: str  # ticker, quote, oi, prev_close, status, full, disconnect, unknown
    code: int
    segment: str
    security_id: str
    ltp: float | None = None
    ltq: int | None = None
    ltt: int | None = None  # raw epoch field as sent
    avg_price: float | None = None
    volume: int | None = None
    total_sell_qty: int | None = None
    total_buy_qty: int | None = None
    oi: int | None = None
    oi_day_high: int | None = None
    oi_day_low: int | None = None
    open: float | None = None
    close: float | None = None
    high: float | None = None
    low: float | None = None
    prev_close: float | None = None
    prev_oi: int | None = None
    depth: list[DepthLevel] = field(default_factory=list)
    disconnect_code: int | None = None

    @property
    def bid(self) -> float | None:
        return self.depth[0].bid if self.depth else None

    @property
    def ask(self) -> float | None:
        return self.depth[0].ask if self.depth else None


def _r(x: float) -> float:
    # float32 on the wire; round to paise to drop representation noise.
    return round(float(x), 2)


def _depth(blob: bytes) -> list[DepthLevel]:
    out = []
    for i in range(5):
        bq, aq, bo, ao, bp, ap = _DEPTH.unpack_from(blob, i * _DEPTH.size)
        out.append(DepthLevel(bq, aq, bo, ao, _r(bp), _r(ap)))
    return out


def decode_packet(buf: bytes, offset: int = 0) -> tuple[Packet, int]:
    """Decode one packet at ``offset``. Returns the packet and its size in bytes."""
    code, msg_len, seg, sid = _HDR.unpack_from(buf, offset)
    size = PACKET_SIZES.get(code) or msg_len or (len(buf) - offset)
    segment = SEGMENTS.get(seg, str(seg))
    sid_s = str(sid)
    if code == TICKER:
        _, _, _, _, ltp, ltt = _TICKER.unpack_from(buf, offset)
        return Packet("ticker", code, segment, sid_s, ltp=_r(ltp), ltt=ltt), size
    if code == QUOTE:
        v = _QUOTE.unpack_from(buf, offset)
        return Packet("quote", code, segment, sid_s, ltp=_r(v[4]), ltq=v[5], ltt=v[6], avg_price=_r(v[7]),
                      volume=v[8], total_sell_qty=v[9], total_buy_qty=v[10],
                      open=_r(v[11]), close=_r(v[12]), high=_r(v[13]), low=_r(v[14])), size
    if code == OI:
        v = _OI.unpack_from(buf, offset)
        return Packet("oi", code, segment, sid_s, oi=v[4]), size
    if code == PREV_CLOSE:
        _, _, _, _, pc, poi = _TICKER.unpack_from(buf, offset)
        return Packet("prev_close", code, segment, sid_s, prev_close=_r(pc), prev_oi=poi), size
    if code == STATUS:
        return Packet("status", code, segment, sid_s), size
    if code == FULL:
        v = _FULL.unpack_from(buf, offset)
        return Packet("full", code, segment, sid_s, ltp=_r(v[4]), ltq=v[5], ltt=v[6], avg_price=_r(v[7]),
                      volume=v[8], total_sell_qty=v[9], total_buy_qty=v[10], oi=v[11],
                      oi_day_high=v[12], oi_day_low=v[13], open=_r(v[14]), close=_r(v[15]),
                      high=_r(v[16]), low=_r(v[17]), depth=_depth(v[18])), size
    if code == DISCONNECT:
        v = _DISC.unpack_from(buf, offset)
        return Packet("disconnect", code, segment, sid_s, disconnect_code=v[4]), size
    return Packet("unknown", code, segment, sid_s), size


def decode_frame(frame: bytes) -> list[Packet]:
    """Decode every packet in one WebSocket binary frame."""
    packets, off = [], 0
    while off + _HDR.size <= len(frame):
        pkt, size = decode_packet(frame, off)
        packets.append(pkt)
        if size <= 0:
            break
        off += size
        if pkt.kind == "unknown":
            break
    return packets


# ---------------------------------------------------------------- encoders

def encode_ticker(seg: int, sid: int, ltp: float, ltt: int) -> bytes:
    return _TICKER.pack(TICKER, PACKET_SIZES[TICKER], seg, sid, ltp, ltt)


def encode_quote(seg: int, sid: int, ltp: float, ltq: int, ltt: int, avg: float, volume: int,
                 tsq: int, tbq: int, o: float, c: float, h: float, l: float) -> bytes:
    return _QUOTE.pack(QUOTE, PACKET_SIZES[QUOTE], seg, sid, ltp, ltq, ltt, avg, volume, tsq, tbq, o, c, h, l)


def encode_oi(seg: int, sid: int, oi: int) -> bytes:
    return _OI.pack(OI, PACKET_SIZES[OI], seg, sid, oi)


def encode_prev_close(seg: int, sid: int, prev_close: float, prev_oi: int) -> bytes:
    return _TICKER.pack(PREV_CLOSE, PACKET_SIZES[PREV_CLOSE], seg, sid, prev_close, prev_oi)


def encode_full(seg: int, sid: int, ltp: float, ltq: int, ltt: int, avg: float, volume: int, tsq: int, tbq: int,
                oi: int, oi_hi: int, oi_lo: int, o: float, c: float, h: float, l: float,
                depth: list[DepthLevel]) -> bytes:
    levels = (depth + [DepthLevel(0, 0, 0, 0, 0.0, 0.0)] * 5)[:5]
    blob = b"".join(_DEPTH.pack(d.bid_qty, d.ask_qty, d.bid_orders, d.ask_orders, d.bid, d.ask) for d in levels)
    return _FULL.pack(FULL, PACKET_SIZES[FULL], seg, sid, ltp, ltq, ltt, avg, volume, tsq, tbq,
                      oi, oi_hi, oi_lo, o, c, h, l, blob)


def encode_disconnect(code: int) -> bytes:
    return _DISC.pack(DISCONNECT, PACKET_SIZES[DISCONNECT], 0, 0, code)


# ---------------------------------------------------------------- 20-level depth feed
# Separate WebSocket (wss://depth-api-feed.dhan.co/twentydepth), request code 23.
# Header '<hBBiI' (12 bytes): length, response code (41 bid, 51 ask, 50 disconnect),
# segment, security id, sequence/row field. Body: 20 x '<dII' (price, quantity, orders).
REQ_DEPTH20 = 23
DEPTH_BID, DEPTH_ASK = 41, 51
_D20_HDR = struct.Struct("<hBBiI")
_D20_ROW = struct.Struct("<dII")
DEPTH20_SIZE = _D20_HDR.size + 20 * _D20_ROW.size


@dataclass
class DepthSide:
    side: str            # BID or ASK, or DISCONNECT
    segment: str
    security_id: str
    seq: int
    levels: list[tuple[float, int, int]]   # (price, quantity, orders)
    disconnect_code: int | None = None


def decode_depth20_frame(frame: bytes) -> list[DepthSide]:
    out, off = [], 0
    while off + _D20_HDR.size <= len(frame):
        length, code, seg, sid, seq = _D20_HDR.unpack_from(frame, off)
        if length <= 0:
            break
        segment = SEGMENTS.get(seg, str(seg))
        if code in (DEPTH_BID, DEPTH_ASK):
            rows = []
            for i in range(20):
                p = off + _D20_HDR.size + i * _D20_ROW.size
                if p + _D20_ROW.size > off + length:
                    break
                price, qty, orders = _D20_ROW.unpack_from(frame, p)
                rows.append((round(price, 2), qty, orders))
            out.append(DepthSide("BID" if code == DEPTH_BID else "ASK", segment, str(sid), seq, rows))
        elif code == DISCONNECT:
            dcode = struct.unpack_from("<H", frame, off + _D20_HDR.size)[0] if off + length >= off + 14 else None
            out.append(DepthSide("DISCONNECT", segment, str(sid), seq, [], dcode))
        off += length
    return out


def depth20_disconnect_code(frame: bytes) -> int | None:
    if len(frame) >= 3 and frame[2] == DISCONNECT:
        sides = decode_depth20_frame(frame)
        return sides[0].disconnect_code if sides else 0
    return None


def encode_depth20(side: str, seg: int, sid: int, levels: list[tuple[float, int, int]], seq: int = 0) -> bytes:
    code = DEPTH_BID if side == "BID" else DEPTH_ASK
    rows = (levels + [(0.0, 0, 0)] * 20)[:20]
    return _D20_HDR.pack(DEPTH20_SIZE, code, seg, sid, seq) + b"".join(_D20_ROW.pack(*r) for r in rows)


def feed_disconnect_code(frame: bytes) -> int | None:
    if frame and frame[0] == DISCONNECT:
        return decode_frame(frame)[0].disconnect_code
    return None
