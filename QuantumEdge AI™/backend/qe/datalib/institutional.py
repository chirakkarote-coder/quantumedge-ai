"""Bulk, block and large deal intelligence (QEA-MSH-001 modules H, I, J, K, L).

Implementation status: the record model, validation, de-duplication and aggregation are built and tested.
Operational status: NO APPROVED SOURCE. Every candidate source in config/source_permissions.yaml is RESTRICTED
(NSE terms bar automated collection and restrict use in virtual trading), DhanHQ does not provide deals, so
the store is empty and every endpoint reports UNAVAILABLE / RESTRICTED. Nothing here fetches anything.

Rules kept: bulk and block deals are never mixed (category is part of the key); FII/DII flows are never derived
from deals (14.1); there is no dark pool proxy (14.2); missing values are None, never zero (20.2).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import yaml

PERM_FILE = Path(__file__).resolve().parents[2] / "config" / "source_permissions.yaml"
CATEGORIES = ("BULK", "BLOCK", "LARGE")
SIDES = ("BUY", "SELL")
SOURCE_FOR = {"BULK": "NSE_BULK_BLOCK_REPORT", "BLOCK": "NSE_BULK_BLOCK_REPORT", "LARGE": "NSE_LARGE_DEALS"}


def permissions(path: Path = PERM_FILE) -> dict[str, dict]:
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    src = doc.get("sources") if isinstance(doc, dict) else None
    return src if isinstance(src, dict) else {}


def validate(rec: dict) -> tuple[dict | None, list[str]]:
    """Normalise one deal record; returns (record or None, problems). A rejected record is never repaired by guessing."""
    errs: list[str] = []
    cat = str(rec.get("deal_category") or "").upper()
    side = str(rec.get("transaction_side") or "").upper()
    if cat not in CATEGORIES:
        errs.append("invalid deal category")
    if side not in SIDES:
        errs.append("invalid transaction side")
    sym = str(rec.get("symbol") or "").strip().upper()
    if not sym:
        errs.append("missing symbol")
    if not str(rec.get("trade_date") or ""):
        errs.append("missing trade date")
    try:
        qty = int(rec["quantity"]) if rec.get("quantity") is not None else None
    except (TypeError, ValueError):
        qty = None
    if qty is None:
        errs.append("missing quantity")
    elif qty <= 0:
        errs.append("zero or negative quantity")
    try:
        px = float(rec["price"]) if rec.get("price") is not None else None
    except (TypeError, ValueError):
        px = None
    if px is None:
        errs.append("missing price")
    elif px <= 0:
        errs.append("invalid price")
    client = str(rec.get("client_name") or "").strip() or None   # missing client is kept as unknown, not rejected
    if errs:
        return None, errs
    value = round(qty * px, 2)
    if rec.get("deal_value") is not None:
        try:
            if abs(float(rec["deal_value"]) - value) > max(1.0, value * 0.001):
                return None, ["deal value does not match quantity x price"]
        except (TypeError, ValueError):
            return None, ["invalid deal value"]
    out = {"deal_category": cat, "transaction_side": side, "symbol": sym, "trade_date": str(rec["trade_date"]),
           "client_name": client, "quantity": qty, "price": px, "deal_value": value,
           "exchange": rec.get("exchange", "NSE"), "source": rec.get("source"), "published_at": rec.get("published_at"),
           "revision": int(rec.get("revision") or 0), "verification_status": rec.get("verification_status", "NOT VALIDATED")}
    out["key"] = "|".join([cat, out["trade_date"], sym, side, client or "?", str(qty), f"{px:.4f}"])
    return out, []


def dedupe(records: Iterable[dict]) -> list[dict]:
    """Same key kept once; a later revision replaces the earlier one (revised report)."""
    best: dict[str, dict] = {}
    for r in records:
        k = r["key"]
        if k not in best or r["revision"] >= best[k]["revision"]:
            best[k] = r
    return list(best.values())


def aggregate(records: Iterable[dict], date_from: str | None = None, date_to: str | None = None) -> dict[str, Any]:
    rs = [r for r in records if (not date_from or r["trade_date"] >= date_from) and (not date_to or r["trade_date"] <= date_to)]
    out: dict[str, Any] = {"record_count": len(rs)}
    for cat in CATEGORIES:
        for side in SIDES:
            sel = [r for r in rs if r["deal_category"] == cat and r["transaction_side"] == side]
            out[f"{cat.lower()}_{side.lower()}_count"] = len(sel)
            out[f"{cat.lower()}_{side.lower()}_value"] = round(sum(r["deal_value"] for r in sel), 2)
    by_sym: dict[tuple[str, str], dict] = {}
    for r in rs:
        k = (r["symbol"], r["transaction_side"])
        a = by_sym.setdefault(k, {"symbol": r["symbol"], "side": r["transaction_side"], "quantity": 0, "value": 0.0, "deals": 0})
        a["quantity"] += r["quantity"]
        a["value"] = round(a["value"] + r["deal_value"], 2)
        a["deals"] += 1
    out["by_symbol"] = sorted(by_sym.values(), key=lambda a: -a["value"])
    for side in SIDES:
        sel = [r for r in rs if r["transaction_side"] == side]
        out[f"largest_{side.lower()}"] = max(sel, key=lambda r: r["deal_value"]) if sel else None
    return out


class InstitutionalActivity:
    """Holds approved deal records. With no approved source, it is empty and says why."""

    def __init__(self, perm_file: Path = PERM_FILE) -> None:
        self.perm_file = perm_file
        self.records: list[dict] = []     # filled only from an approved source (none today)

    def source_state(self, cat: str) -> dict:
        sid = SOURCE_FOR[cat]
        p = permissions(self.perm_file).get(sid) or {}
        cls = p.get("classification", "UNAVAILABLE")
        approved = bool(p.get("approved_for_automation")) and cls in ("OFFICIAL_API", "OFFICIAL_DOWNLOAD", "OFFICIAL_RSS", "LICENSED_FEED")
        return {"source_id": sid, "source_name": p.get("name"), "classification": cls, "approved": approved,
                "note": p.get("note"),
                "data_status": "AVAILABLE" if approved else ("RESTRICTED" if cls == "RESTRICTED" else "UNAVAILABLE")}

    def deals(self, cat: str, date_from: str | None = None, date_to: str | None = None, symbol: str | None = None,
              side: str | None = None, minimum_value: float | None = None, page: int = 1, page_size: int = 100) -> dict:
        src = self.source_state(cat)
        rs = [r for r in self.records if r["deal_category"] == cat]
        if date_from:
            rs = [r for r in rs if r["trade_date"] >= date_from]
        if date_to:
            rs = [r for r in rs if r["trade_date"] <= date_to]
        if symbol:
            rs = [r for r in rs if r["symbol"] == symbol.upper()]
        if side:
            rs = [r for r in rs if r["transaction_side"] == side.upper()]
        if minimum_value is not None:
            rs = [r for r in rs if r["deal_value"] >= minimum_value]
        rs.sort(key=lambda r: -r["deal_value"])
        page = max(1, page)
        return {"category": cat, **src, "records": rs[(page - 1) * page_size: page * page_size] if src["approved"] else [],
                "total": len(rs) if src["approved"] else None, "page": page, "decision_use": False,
                "message": None if src["approved"] else f"{cat.title()} deals: {src['data_status']}. {src.get('note') or ''}".strip()}

    def summary(self) -> dict:
        srcs = {c: self.source_state(c) for c in CATEGORIES}
        perms = permissions(self.perm_file)
        fii = perms.get("NSE_FII_DII") or {}
        any_ok = any(s["approved"] for s in srcs.values())
        agg = aggregate([r for r in self.records if srcs[r["deal_category"]]["approved"]]) if any_ok else None
        return {"data_status": "AVAILABLE" if any_ok else "UNAVAILABLE", "sources": srcs, "aggregates": agg,
                "fii_dii": {"data_status": "RESTRICTED" if fii.get("classification") == "RESTRICTED" else "UNAVAILABLE",
                            "classification": fii.get("classification", "UNAVAILABLE"),
                            "rule": "FII/DII flows are never derived from bulk or block deals (QEA-MSH-001 14.1)."},
                "dark_pool_proxy": {"data_status": "NOT IMPLEMENTED",
                                    "rule": "Removed by QEA-MSH-001 14.2: NSE bulk/block deals are not dark-pool trading."},
                "publication_time": None, "retrieval_time": None, "coverage": None, "decision_use": False,
                "rule": "No values are shown without an approved source; missing data is UNAVAILABLE, never zero."}
