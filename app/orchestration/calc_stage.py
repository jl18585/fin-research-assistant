"""The calculation step of the fixed pipeline (V2).

The model never does arithmetic.  When a question needs it, the model's first
reply names the inputs (value as written, unit, the chunk it is written in) and
an expression; this module runs `app.tools.compute` on them and formats the
results for the model's second reply.  The same calculations, with the
program's results, are attached to the final answer, where the validator
recomputes them and checks that every input is written in the chunk it cites.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.tools.compute import ComputeError, ComputeResult, compute, parse_unit

MAX_CALCULATIONS = 12
MAX_ROUNDS = 2                            # the model may ask for calculations once more after seeing results
_POINTS = ("pp", "percentage point", "percentage points", "points")
_DURATION_UNITS = frozenset({"year", "years", "period", "periods", "quarter", "quarters", "month", "months",
                             "week", "weeks", "day", "days", "count", "number", "n"})
_PLAIN_COUNT = re.compile(r"^\d{1,3}(?:\.\d+)?$")
_HUNDRED = re.compile(r"(?<![\w.])100(?:\.0+)?(?![\w.])")
_RESCALE = re.compile(r"(?<![\w.])(?:1000|1000000|1000000000|1e3|1e6|1e9)(?:\.0+)?(?![\w.])", re.IGNORECASE)
_SCALED_UNIT = re.compile(r"thousand|million|billion", re.IGNORECASE)


@dataclass(frozen=True)
class Computed:
    id: str
    label: str
    expression: str
    inputs: list[dict[str, Any]]          # as the model gave them: name, value, unit, chunk_id
    params: dict[str, str]                # unsourced constants (a number of years)
    unit: str                             # unit of the result: "percent", "ratio", "USD", ...
    value: Decimal                        # base units; a percentage as a fraction
    display: str                          # what the model is shown and may write

    def as_schema(self) -> dict[str, Any]:
        """The shape `app.validation.schema.Calculation` accepts, with the program's result."""
        return {"expression": self.expression, "inputs": self.inputs, "params": self.params,
                "result": str(self.value), "unit": self.unit or None, "label": self.label, "display": self.display}

    def as_record(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "expression": self.expression, "inputs": self.inputs,
                "params": self.params,
                "unit": self.unit, "value": str(self.value), "display": self.display}


def _trim(x: Decimal, places: int) -> str:
    q = x.quantize(Decimal(1).scaleb(-places))
    text = f"{q:,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def display(result: ComputeResult, *, points: bool = False) -> str:
    """A result the way a filing would print it: 34.64%, 0.96, $9,068 million, 1,250 employees;
    a difference between two percentages as "-1.1 percentage points"."""
    if result.unit == "percent":
        return f"{_trim(result.value * 100, 2)} percentage points" if points else f"{_trim(result.value * 100, 2)}%"
    if result.unit in ("", "ratio"):
        return _trim(result.value, 2 if abs(result.value) >= 1 else 4)
    if result.unit == "USD":
        scales = [parse_unit(i["unit"]).scale for i in result.inputs if i["unit"].startswith("USD")]
        scale = min((s for s in scales if s > 1), default=Decimal(1))
        word = {Decimal(10) ** 3: " thousand", Decimal(10) ** 6: " million", Decimal(10) ** 9: " billion",
                Decimal(10) ** 12: " trillion"}.get(scale, "")
        amount = result.value / scale
        sign = "-" if amount < 0 else ""
        return f"{sign}${_trim(abs(amount), 2)}{word}"
    return f"{_trim(result.value, 2)} {result.unit}"


def run_plan(calculations: Any) -> tuple[list[Computed], list[str]]:
    """Compute what the model asked for.  Returns the results and, for every
    calculation that was rejected, a message that is safe to show the model."""
    if not isinstance(calculations, list) or not calculations:
        return [], ["no calculation was given"]
    if len(calculations) > MAX_CALCULATIONS:
        return [], [f"too many calculations ({len(calculations)}); at most {MAX_CALCULATIONS}"]
    done: list[Computed] = []
    errors: list[str] = []
    seen: set[str] = set()
    for n, calc in enumerate(calculations, start=1):
        if not isinstance(calc, dict):
            errors.append(f"calculation #{n} is not an object")
            continue
        cid = str(calc.get("id") or f"c{n}")
        if cid in seen:
            errors.append(f"calculation id {cid!r} is used twice")
            continue
        seen.add(cid)
        raw_inputs = calc.get("inputs")
        inputs = [{"name": i.get("name"), "value": i.get("value"), "unit": i.get("unit"),
                   "chunk_id": None if i.get("chunk_id") is None else str(i.get("chunk_id"))}
                  for i in raw_inputs if isinstance(i, dict)] if isinstance(raw_inputs, list) else []
        # A number of years or periods is not a figure from the filing.  Given as an input it has no
        # chunk to be found in and the validator voids the calculation (twice at V2 acceptance, on a
        # compound growth rate); it becomes an unsourced constant instead, like a literal in the expression.
        given = calc.get("params")
        params: dict[str, Any] = dict(given) if isinstance(given, dict) else {}
        constants = [i for i in inputs if str(i.get("unit") or "").strip().lower() in _DURATION_UNITS
                     and _PLAIN_COUNT.match(str(i.get("value") or "").strip())]
        for i in constants:
            params[str(i["name"])] = str(i["value"]).strip()
        inputs = [i for i in inputs if i not in constants]
        expression, formula = calc.get("expression"), calc.get("formula")
        unit = str(calc.get("unit") or "").strip()
        points = unit.lower() in _POINTS
        percents = [str(i["name"]) for i in inputs
                    if "percent" in str(i.get("unit") or "").lower() or "%" in str(i.get("value") or "")]
        if expression and _HUNDRED.search(str(expression)) and (percents or points or unit.lower() in ("percent", "%")):
            # "100 * a / b" with a percent result, or "(100 - p) / 100" with a percent input, is off by
            # a factor of 100: the program already treats 85 percent as 0.85 and prints 0.3464 as 34.64%
            errors.append(f"{cid}: do not write 100 in the expression. A percent input is already a fraction "
                          f"(85 percent enters as 0.85, so the rest is 1 - p), and a result with unit "
                          f"\"percent\" is the plain ratio a / b, which the program prints as a percentage.")
            continue
        scaled = [str(i["name"]) for i in inputs if _SCALED_UNIT.search(str(i.get("unit") or ""))]
        if expression and scaled and _RESCALE.search(str(expression)):
            # "a / (b / 1000)" with a in millions and b in thousands is off by a factor of 1,000: the program
            # has already converted both (twice among 150 FinQA development questions)
            errors.append(f"{cid}: do not multiply or divide by 1000 (or 1000000) in the expression. Every input is "
                          f"converted to plain units from its unit (149 with unit \"USD millions\" enters as "
                          f"149,000,000), so inputs written in different scales are combined directly.")
            continue
        try:
            result = compute(formula=formula if not expression else None,
                             expression=str(expression) if expression else None, inputs=inputs,
                             params=params or None,
                             result_unit=("percent" if points else unit or None) if expression else None)
        except ComputeError as exc:
            errors.append(f"{cid}: {exc}")
            continue
        except (ZeroDivisionError, ArithmeticError) as exc:
            errors.append(f"{cid}: the expression cannot be evaluated ({type(exc).__name__})")
            continue
        done.append(Computed(id=cid, label=str(calc.get("label") or cid), expression=result.expression,
                             inputs=inputs, params={k: str(v) for k, v in params.items()},
                             unit=result.unit, value=result.value,
                             display=display(result, points=points)))
    return done, errors


def results_message(computed: list[Computed], *, may_recalculate: bool = False) -> str:
    lines = ["Computed results (calculated by the program from the inputs you chose; use these numbers exactly, "
             "do not compute anything yourself):"]
    for c in computed:
        ins = ", ".join(f"{i['name']} = {i['value']} {i['unit'] or ''}".strip() + f" (chunk {i['chunk_id']})"
                        for i in c.inputs)
        lines.append(f"- {c.id}, {c.label} = {c.display}   [{c.expression}; {ins}]")
    lines.append("")
    lines.append('Now reply with the final JSON object: "status" "answered" (or "abstained" if these results do not '
                 'answer the question), the answer, and its claims. Leave "calculations" empty; the program attaches them.')
    if may_recalculate:
        lines.append('If a result is plainly not what you meant (wrong input, wrong expression), or the answer needs '
                     'one more computed figure, you may instead reply once more with "status": "calculate" and the '
                     'COMPLETE list of calculations you need; it replaces the list above. Only the excerpts shown '
                     'here are available for it.')
    return "\n".join(lines)
