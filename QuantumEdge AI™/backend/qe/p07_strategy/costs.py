"""Versioned cost model (spec 5.2). Rates come from configuration and are
PLACEHOLDERS until set from Dhan's and NSE's published schedules."""
from __future__ import annotations

from dataclasses import dataclass

from ..config import Config


@dataclass
class CostBreakdown:
    brokerage: float = 0.0
    stt: float = 0.0
    exchange: float = 0.0
    sebi: float = 0.0
    stamp: float = 0.0
    gst: float = 0.0
    version: str = ""

    @property
    def total(self) -> float:
        return self.brokerage + self.stt + self.exchange + self.sebi + self.stamp + self.gst

    def __add__(self, o: "CostBreakdown") -> "CostBreakdown":
        return CostBreakdown(self.brokerage + o.brokerage, self.stt + o.stt, self.exchange + o.exchange,
                             self.sebi + o.sebi, self.stamp + o.stamp, self.gst + o.gst, self.version)

    def to_dict(self) -> dict:
        return {"brokerage": round(self.brokerage, 2), "stt": round(self.stt, 2),
                "exchange": round(self.exchange, 2), "sebi": round(self.sebi, 2),
                "stamp": round(self.stamp, 2), "gst": round(self.gst, 2),
                "total": round(self.total, 2), "version": self.version}


def order_cost(cfg: Config, side: str, premium: float, qty: int) -> CostBreakdown:
    c = cfg.costs
    turnover = premium * qty
    b = CostBreakdown(version=c["version"])
    b.brokerage = c["brokerage_per_order"] if qty > 0 else 0.0
    b.exchange = turnover * c["exchange_txn_pct"] / 100
    b.sebi = turnover * c["sebi_fee_per_crore"] / 1e7
    if side == "SELL":
        b.stt = turnover * c["stt_sell_pct"] / 100
    else:
        b.stamp = turnover * c["stamp_buy_pct"] / 100
    b.gst = (b.brokerage + b.exchange + b.sebi) * c["gst_pct"] / 100
    return b


def round_trip(cfg: Config, entry_px: float, exit_px: float, qty: int) -> CostBreakdown:
    return order_cost(cfg, "BUY", entry_px, qty) + order_cost(cfg, "SELL", exit_px, qty)
