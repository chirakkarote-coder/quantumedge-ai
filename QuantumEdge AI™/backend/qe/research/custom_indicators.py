"""Custom indicator builder: user formulas over the index's closed candles (display only).

A formula is parsed with Python's `ast` and only a small whitelist is accepted: the
series open/high/low/close/volume, numbers, + - * / and unary minus, and the functions
below. Nothing is ever passed to eval/exec, and a custom indicator never feeds scoring,
regime, strategy or orders. Formulas are saved to <data>/user_indicators.json.
"""
from __future__ import annotations

import ast
import json
import math
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from ..p04_features import indicators as ind

MAX_INDICATORS = 20
MAX_FORMULA = 200
MAX_NODES = 80
MAX_WINDOW = 500
SERIES = ("open", "high", "low", "close", "volume")
_NAME = re.compile(r"^[\w .,:/()%+-]{1,40}$")

Num = float | None
Vec = list[Num]


def _rolling(x: Vec, n: int, fn: Callable[[list[float]], float]) -> Vec:
    out: Vec = []
    for i in range(len(x)):
        w = x[max(0, i - n + 1): i + 1]
        out.append(fn(w) if i >= n - 1 and all(v is not None for v in w) else None)  # type: ignore[arg-type]
    return out


def _std(w: list[float]) -> float:
    m = sum(w) / len(w)
    return math.sqrt(sum((v - m) ** 2 for v in w) / len(w))


def _clean(x: Vec, fn: Callable[[Sequence[float]], list]) -> Vec:
    """Run a library indicator on the non-missing tail (library functions need plain floats)."""
    start = next((i for i, v in enumerate(x) if v is not None), len(x))
    if any(v is None for v in x[start:]):
        return [None] * len(x)
    return [None] * start + list(fn([float(v) for v in x[start:]]))  # type: ignore[arg-type]


FUNCS: dict[str, tuple[str, Callable[[Vec, int], Vec]]] = {
    "sma": ("Simple moving average sma(x, n)", lambda x, n: _clean(x, lambda v: ind.sma(v, n))),
    "ema": ("Exponential moving average ema(x, n)", lambda x, n: _clean(x, lambda v: ind.ema(v, n))),
    "rsi": ("Relative strength index rsi(x, n)", lambda x, n: _clean(x, lambda v: ind.rsi(v, n))),
    "roc": ("Rate of change in % roc(x, n)", lambda x, n: _clean(x, lambda v: ind.roc(v, n))),
    "std": ("Rolling standard deviation std(x, n)", lambda x, n: _rolling(x, n, _std)),
    "highest": ("Highest value of the last n bars highest(x, n)", lambda x, n: _rolling(x, n, max)),
    "lowest": ("Lowest value of the last n bars lowest(x, n)", lambda x, n: _rolling(x, n, min)),
    "lag": ("Value n bars ago lag(x, n)", lambda x, n: [None] * min(n, len(x)) + x[: max(0, len(x) - n)]),
}


class FormulaError(ValueError):
    pass


def check(formula: str) -> ast.Expression:
    """Parse and validate a formula; raises FormulaError with a plain-language reason."""
    f = (formula or "").strip()
    if not f:
        raise FormulaError("The formula is empty.")
    if len(f) > MAX_FORMULA:
        raise FormulaError(f"The formula is longer than {MAX_FORMULA} characters.")
    try:
        tree = ast.parse(f, mode="eval")
    except SyntaxError:
        raise FormulaError("The formula is not valid. Example: (close - sma(close, 20)) / std(close, 20)") from None
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        raise FormulaError("The formula is too long.")
    for nd in nodes:
        if isinstance(nd, (ast.Expression, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd)):
            continue
        if isinstance(nd, ast.BinOp) or isinstance(nd, ast.UnaryOp):
            continue
        if isinstance(nd, ast.Constant) and isinstance(nd.value, (int, float)) and not isinstance(nd.value, bool):
            continue
        if isinstance(nd, ast.Name):
            if nd.id not in SERIES and nd.id not in FUNCS:
                raise FormulaError(f"Unknown name '{nd.id}'. Use {', '.join(SERIES)} or a listed function.")
            continue
        if isinstance(nd, ast.Call):
            if not isinstance(nd.func, ast.Name) or nd.func.id not in FUNCS:
                raise FormulaError("Only the listed functions can be called.")
            if nd.keywords or len(nd.args) != 2:
                raise FormulaError(f"{nd.func.id} takes two inputs: a series and a whole number of bars.")
            n = nd.args[1]
            if not (isinstance(n, ast.Constant) and isinstance(n.value, int) and not isinstance(n.value, bool)
                    and 1 <= n.value <= MAX_WINDOW):
                raise FormulaError(f"The bar count in {nd.func.id} must be a whole number from 1 to {MAX_WINDOW}.")
            continue
        raise FormulaError("Only numbers, + - * /, the price series and the listed functions are allowed.")
    for nd in nodes:  # a bare function name (not called) is not a value
        if isinstance(nd, ast.Name) and nd.id in FUNCS:
            parent_ok = any(isinstance(c, ast.Call) and c.func is nd for c in nodes)
            if not parent_ok:
                raise FormulaError(f"{nd.id} must be called, like {nd.id}(close, 14).")
    return tree


def _binop(op: ast.operator, a: Vec, b: Vec) -> Vec:
    out: Vec = []
    for x, y in zip(a, b):
        if x is None or y is None:
            out.append(None)
        elif isinstance(op, ast.Add):
            out.append(x + y)
        elif isinstance(op, ast.Sub):
            out.append(x - y)
        elif isinstance(op, ast.Mult):
            out.append(x * y)
        else:
            out.append(x / y if y != 0 else None)
    return out


def evaluate(formula: str, bars: dict[str, Vec]) -> Vec:
    tree = check(formula)
    n = len(bars.get("close", []))

    def ev(nd: ast.AST) -> Vec:
        if isinstance(nd, ast.Expression):
            return ev(nd.body)
        if isinstance(nd, ast.Constant):
            return [float(nd.value)] * n
        if isinstance(nd, ast.Name):
            return list(bars.get(nd.id) or [None] * n)
        if isinstance(nd, ast.UnaryOp):
            v = ev(nd.operand)
            return [(-x if isinstance(nd.op, ast.USub) else x) if x is not None else None for x in v]
        if isinstance(nd, ast.BinOp):
            return _binop(nd.op, ev(nd.left), ev(nd.right))
        if isinstance(nd, ast.Call):
            return FUNCS[nd.func.id][1](ev(nd.args[0]), int(nd.args[1].value))  # type: ignore[attr-defined]
        raise FormulaError("unsupported")

    out = ev(tree)
    return [round(v, 6) if v is not None and math.isfinite(v) else None for v in out]


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "user_indicators.json"


def load(data_dir: Path) -> list[dict[str, Any]]:
    try:
        return json.loads(_path(data_dir).read_text(encoding="utf-8")).get("indicators", [])
    except (OSError, ValueError, AttributeError):
        return []


def save(data_dir: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(items) > MAX_INDICATORS:
        raise ValueError(f"At most {MAX_INDICATORS} custom indicators.")
    clean = []
    for it in items:
        name = str(it.get("name", "")).strip()
        if not _NAME.match(name):
            raise ValueError("Each indicator needs a short name (letters, digits and basic punctuation).")
        formula = str(it.get("formula", "")).strip()
        try:
            check(formula)
        except FormulaError as e:
            raise ValueError(f"'{name}': {e}") from None
        clean.append({"id": str(it.get("id") or uuid.uuid4().hex[:8])[:16], "name": name, "formula": formula,
                      "pane": "price" if it.get("pane") == "price" else "separate"})
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"indicators": clean}, indent=1), encoding="utf-8")
    return clean


def bars_of(p: Any, u: str, tf: int = 5) -> dict[str, Any]:
    s = p.candles.get(f"NSE_IDX_{u}", tf) if p is not None else None
    closed = list(s.closed) if s else []
    return {"t": [b.start_ms for b in closed], "open": [b.open for b in closed], "high": [b.high for b in closed],
            "low": [b.low for b in closed], "close": [b.close for b in closed],
            "volume": [b.volume for b in closed]}
