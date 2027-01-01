"""`compute` tool: auditable arithmetic over sourced inputs.

Design constraints (project plan, A3):
* No arbitrary code execution.  Either a whitelisted named formula or an
  expression evaluated by a restricted AST walker.
* Every input must be bound to a chunk_id — "numbers have a source" is a
  hard constraint, enforced here and re-checked by output validation.
* Units (thousands / millions / billions) are normalised before computing,
  because scale mix-ups are the most common numeric error in filings QA.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from decimal import Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from typing import Any, Callable

from app.tools.numparse import SCALE_WORDS, parse_number


class ComputeError(ValueError):
    """Raised for any rejected computation; message is safe to show the model."""


# --------------------------------------------------------------------------- units

_SCALE_IN_UNIT = re.compile(
    r"\b(thousands?|millions?|billions?|trillions?|mn|mm|bn|tn)\b", re.IGNORECASE
)
_KIND_ALIASES = {
    "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD", "us$": "USD",
    "%": "percent", "percent": "percent", "pct": "percent",
    "share": "shares", "shares": "shares",
    "": "", "ratio": "ratio", "x": "ratio", "times": "ratio",
    "years": "years", "year": "years", "days": "days", "day": "days",
    "employees": "employees", "bps": "bps",
}


@dataclass(frozen=True)
class Unit:
    kind: str            # "USD", "percent", "shares", "ratio", "" (unknown/dimensionless)
    scale: Decimal       # multiplier to base units

    def __str__(self) -> str:
        word = {Decimal(10) ** 3: "thousands", Decimal(10) ** 6: "millions",
                Decimal(10) ** 9: "billions", Decimal(10) ** 12: "trillions"}.get(self.scale, "")
        return " ".join(p for p in (self.kind, word) if p) or "unitless"


def parse_unit(unit: str | None) -> Unit:
    """'USD millions', '$ in thousands', 'millions', '%', 'shares' -> Unit."""
    if unit is None:
        return Unit("", Decimal(1))
    text = unit.strip()
    scale = Decimal(1)
    m = _SCALE_IN_UNIT.search(text)
    if m:
        scale = SCALE_WORDS[m.group(1).lower()]
        text = (text[: m.start()] + text[m.end():]).strip()
    text = re.sub(r"\b(in|of)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"[\s,()]+", " ", text).strip().lower()
    if text in _KIND_ALIASES:
        kind = _KIND_ALIASES[text]
    elif re.fullmatch(r"[a-z][a-z /_-]{0,29}", text):
        kind = text            # unrecognised but well-formed kind (e.g. "eur", "stores")
    else:
        raise ComputeError(f"unknown unit {unit!r}")
    if kind == "percent":
        if scale != 1:
            raise ComputeError(f"percent cannot carry a scale word: {unit!r}")
        scale = Decimal("0.01")
    if kind == "bps":
        scale, kind = Decimal("0.0001"), "ratio_bps"
    return Unit(kind, scale)


# -------------------------------------------------------------------------- inputs

@dataclass(frozen=True)
class ComputeInput:
    name: str
    value: Decimal        # as written in the source, before scaling
    unit: Unit
    chunk_id: str
    raw_value: str

    @property
    def base(self) -> Decimal:
        return self.value * self.unit.scale

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": str(self.value), "unit": str(self.unit),
                "chunk_id": self.chunk_id, "base_value": str(self.base)}


_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _coerce_inputs(inputs: list[dict[str, Any]]) -> dict[str, ComputeInput]:
    if not inputs:
        raise ComputeError("at least one input is required")
    out: dict[str, ComputeInput] = {}
    for i, item in enumerate(inputs):
        if not isinstance(item, dict):
            raise ComputeError(f"input #{i} must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not _NAME_RE.match(name):
            raise ComputeError(f"input #{i} has an invalid name: {name!r}")
        if name in out:
            raise ComputeError(f"duplicate input name {name!r}")
        chunk_id = item.get("chunk_id")
        if chunk_id is None or str(chunk_id).strip() == "":
            raise ComputeError(
                f"input {name!r} has no chunk_id: every number must cite the chunk it came from"
            )
        raw = item.get("value")
        if isinstance(raw, bool) or raw is None:
            raise ComputeError(f"input {name!r} has no numeric value")
        unit = parse_unit(item.get("unit"))
        if isinstance(raw, (int, float, Decimal)):
            value = Decimal(str(raw))
            if not value.is_finite():
                raise ComputeError(f"input {name!r} is not finite")
        else:
            try:
                parsed = parse_number(str(raw))
            except ValueError as exc:
                raise ComputeError(f"input {name!r}: {exc}") from exc
            value = parsed.mantissa
            if parsed.is_percent:
                if unit.kind not in ("", "percent"):
                    raise ComputeError(f"input {name!r}: value is a percent but unit is {unit}")
                unit = Unit("percent", Decimal("0.01"))
            elif parsed.has_scale:
                if unit.scale != 1 and unit.scale != parsed.scale:      # "$50 million" with unit "USD millions" agrees
                    raise ComputeError(
                        f"input {name!r}: scale given twice (in value {raw!r} and in unit)"
                    )
                unit = Unit(unit.kind, parsed.scale)
            if parsed.has_currency and unit.kind == "":
                unit = Unit("USD", unit.scale)
        out[name] = ComputeInput(name, value, unit, str(chunk_id), str(raw))
    return out


# ------------------------------------------------------- restricted expression eval

_MAX_EXPR_LEN = 300
_MAX_NODES = 80
_MAX_EXPONENT = Decimal(10)


def _fn_avg(*xs: Decimal) -> Decimal:
    if not xs:
        raise ComputeError("avg() needs at least one argument")
    return sum(xs, Decimal(0)) / Decimal(len(xs))


_FUNCTIONS: dict[str, Callable[..., Decimal]] = {
    "abs": lambda *xs: abs(*xs),
    "min": lambda *xs: min(xs),
    "max": lambda *xs: max(xs),
    "avg": _fn_avg,
}


def _eval_node(node: ast.AST, names: dict[str, Decimal]) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, names)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ComputeError(f"only numeric literals are allowed, got {node.value!r}")
        return Decimal(str(node.value))
    if isinstance(node, ast.Name):
        if node.id not in names:
            raise ComputeError(f"unknown name {node.id!r}; available: {sorted(names)}")
        return names[node.id]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval_node(node.operand, names)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        left, right = _eval_node(node.left, names), _eval_node(node.right, names)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ComputeError("division by zero")
            return left / right
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT:
                raise ComputeError(f"exponent too large (|exp| must be <= {_MAX_EXPONENT})")
            if left < 0 and right != right.to_integral_value():
                raise ComputeError("fractional power of a negative number")
            if left == 0 and right < 0:
                raise ComputeError("division by zero")
            return left ** right
        raise ComputeError(f"operator {type(node.op).__name__} is not allowed")
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            raise ComputeError(f"only these functions are allowed: {sorted(_FUNCTIONS)}")
        if node.keywords:
            raise ComputeError("keyword arguments are not allowed")
        args = [_eval_node(a, names) for a in node.args]
        if not args:
            raise ComputeError(f"{node.func.id}() needs at least one argument")
        if node.func.id == "abs" and len(args) != 1:
            raise ComputeError("abs() takes exactly one argument")
        return _FUNCTIONS[node.func.id](*args)
    raise ComputeError(f"syntax not allowed in expressions: {type(node).__name__}")


def safe_eval(expression: str, names: dict[str, Decimal]) -> Decimal:
    """Evaluate an arithmetic expression over `names`.  + - * / ** , unary
    minus, parentheses, numeric literals and abs/min/max/avg only."""
    if not isinstance(expression, str) or not expression.strip():
        raise ComputeError("empty expression")
    if len(expression) > _MAX_EXPR_LEN:
        raise ComputeError(f"expression too long (max {_MAX_EXPR_LEN} characters)")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise ComputeError(f"invalid expression: {exc.msg}") from exc
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise ComputeError("expression too complex")
    with localcontext() as ctx:
        ctx.prec = 28
        try:
            result = _eval_node(tree, names)
        except (DivisionByZero, ZeroDivisionError) as exc:
            raise ComputeError("division by zero") from exc
        except (InvalidOperation, Overflow) as exc:
            raise ComputeError(f"arithmetic error: {type(exc).__name__}") from exc
    if not result.is_finite():
        raise ComputeError("result is not finite")
    return result


# ------------------------------------------------------------------ named formulas

@dataclass(frozen=True)
class Formula:
    name: str
    expression: str
    inputs: tuple[str, ...]
    result_kind: str                      # "percent" | "same" (same unit kind as inputs)
    same_kind: tuple[str, ...] = ()       # inputs that must share a unit kind
    params: tuple[str, ...] = ()          # unsourced, dimensionless parameters
    description: str = ""


FORMULAS: dict[str, Formula] = {
    f.name: f
    for f in (
        Formula("yoy_growth", "(current - prior) / abs(prior)", ("current", "prior"),
                "percent", ("current", "prior"),
                description="Year-over-year growth rate of a quantity."),
        Formula("share", "part / total", ("part", "total"), "percent", ("part", "total"),
                description="Part as a fraction of a total (same unit kind)."),
        Formula("gross_margin", "(revenue - cost_of_revenue) / revenue",
                ("revenue", "cost_of_revenue"), "percent", ("revenue", "cost_of_revenue"),
                description="Gross profit divided by revenue."),
        Formula("difference", "a - b", ("a", "b"), "same", ("a", "b"),
                description="a minus b, in the unit kind of the inputs."),
        Formula("cagr", "(end / begin) ** (1 / years) - 1", ("begin", "end"), "percent",
                ("begin", "end"), params=("years",),
                description="Compound annual growth rate over `years` years."),
    )
}


@dataclass
class ComputeResult:
    value: Decimal                         # base units; ratios as fractions (0.0779)
    unit: str                              # "percent" | "ratio" | "USD" | ...
    formula: str | None
    expression: str
    inputs: list[dict[str, Any]]
    params: dict[str, str] = field(default_factory=dict)

    @property
    def display(self) -> str:
        if self.unit == "percent":
            return f"{(self.value * 100).quantize(Decimal('0.01'))}%"
        q = self.value.quantize(Decimal("0.0001")) if abs(self.value) < 1000 else self.value.quantize(Decimal("0.01"))
        return f"{q.normalize():f}" + (f" {self.unit}" if self.unit not in ("", "ratio") else "")

    def as_dict(self) -> dict[str, Any]:
        return {"result": str(self.value), "display": self.display, "unit": self.unit,
                "formula": self.formula, "expression": self.expression,
                "inputs": self.inputs, "params": self.params}


def _coerce_params(params: dict[str, Any] | None, allowed: tuple[str, ...] | None) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for key, raw in (params or {}).items():
        if allowed is not None and key not in allowed:
            raise ComputeError(f"unexpected parameter {key!r}; allowed: {list(allowed)}")
        if not _NAME_RE.match(str(key)):
            raise ComputeError(f"invalid parameter name {key!r}")
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
            raise ComputeError(f"parameter {key!r} must be a number")
        try:
            value = Decimal(str(raw))
        except InvalidOperation as exc:
            raise ComputeError(f"parameter {key!r} must be a number") from exc
        if not value.is_finite():
            raise ComputeError(f"parameter {key!r} is not finite")
        out[key] = value
    return out


def compute(
    *,
    formula: str | None = None,
    expression: str | None = None,
    inputs: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
    result_unit: str | None = None,
) -> ComputeResult:
    """Run a named formula or a restricted expression.

    inputs: [{"name", "value", "unit", "chunk_id"}] — all values are converted
            to base units before computing.
    params: unsourced dimensionless constants (e.g. years for CAGR).  Kept
            separate from inputs so they are visibly *not* document facts.
    """
    if (formula is None) == (expression is None):
        raise ComputeError("give exactly one of `formula` or `expression`")
    sourced = _coerce_inputs(inputs)

    if formula is not None:
        spec = FORMULAS.get(formula)
        if spec is None:
            raise ComputeError(f"unknown formula {formula!r}; available: {sorted(FORMULAS)}")
        missing = [n for n in spec.inputs if n not in sourced]
        extra = [n for n in sourced if n not in spec.inputs]
        if missing or extra:
            raise ComputeError(
                f"formula {formula!r} needs inputs {list(spec.inputs)}"
                + (f"; missing {missing}" if missing else "")
                + (f"; unexpected {extra}" if extra else "")
            )
        consts = _coerce_params(params, spec.params)
        missing_params = [p for p in spec.params if p not in consts]
        if missing_params:
            raise ComputeError(f"formula {formula!r} needs params {missing_params}")
        kinds = {sourced[n].unit.kind for n in spec.same_kind} - {""}
        if len(kinds) > 1:
            raise ComputeError(
                f"formula {formula!r}: inputs mix unit kinds {sorted(kinds)}; "
                "they must measure the same thing"
            )
        if formula == "cagr":
            if consts["years"] <= 0:
                raise ComputeError("cagr: years must be > 0")
            if sourced["begin"].base <= 0 or sourced["end"].base < 0:
                raise ComputeError("cagr: begin must be > 0 and end >= 0")
        if formula in ("yoy_growth",) and sourced["prior"].base == 0:
            raise ComputeError("yoy_growth: prior value is zero, growth is undefined")
        expr = spec.expression
        unit = "percent" if spec.result_kind == "percent" else (next(iter(kinds), "") or "")
    else:
        consts = _coerce_params(params, None)
        clash = set(consts) & set(sourced)
        if clash:
            raise ComputeError(f"names used as both input and param: {sorted(clash)}")
        expr = expression or ""
        unit = "" if result_unit is None else (
            "percent" if parse_unit(result_unit).kind == "percent" else parse_unit(result_unit).kind
        )

    names = {n: i.base for n, i in sourced.items()} | consts
    if formula is None:
        used = {n.id for n in ast.walk(_parse_for_names(expr)) if isinstance(n, ast.Name)}
        unused = [n for n in sourced if n not in used]
        if unused:
            raise ComputeError(f"inputs not used in the expression: {unused}")
    value = safe_eval(expr, names)
    return ComputeResult(
        value=value, unit=unit, formula=formula, expression=expr,
        inputs=[i.as_dict() for i in sourced.values()],
        params={k: str(v) for k, v in consts.items()},
    )


def _parse_for_names(expression: str) -> ast.AST:
    try:
        return ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise ComputeError(f"invalid expression: {exc.msg}") from exc
