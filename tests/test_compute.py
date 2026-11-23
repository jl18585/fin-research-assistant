from decimal import Decimal as D

import pytest

from app.tools.compute import ComputeError, compute, parse_unit, safe_eval


def inp(name, value, unit="USD millions", chunk_id="c1"):
    return {"name": name, "value": value, "unit": unit, "chunk_id": chunk_id}


# ----------------------------------------------------------------- formulas

def test_yoy_growth():
    r = compute(formula="yoy_growth", inputs=[inp("current", "12,500"), inp("prior", "11,600")])
    assert r.unit == "percent"
    assert abs(r.value - D("0.0775862069")) < D("1e-9")
    assert r.display == "7.76%"
    assert {i["chunk_id"] for i in r.inputs} == {"c1"}


def test_yoy_growth_negative_prior_uses_abs():
    r = compute(formula="yoy_growth", inputs=[inp("current", "50"), inp("prior", "(100)")])
    assert r.value == D("1.5")          # from -100 to 50 is an improvement of 150%


def test_gross_margin_and_share():
    gm = compute(formula="gross_margin", inputs=[inp("revenue", 12500), inp("cost_of_revenue", 7500)])
    assert gm.value == D("0.4")
    sh = compute(formula="share", inputs=[inp("part", 35), inp("total", 140)])
    assert sh.value == D("0.25")


def test_difference_keeps_unit_and_scale():
    r = compute(formula="difference", inputs=[inp("a", "12,500"), inp("b", "11,600")])
    assert r.value == D("900000000") and r.unit == "USD"


def test_cagr():
    r = compute(formula="cagr", inputs=[inp("begin", 10000), inp("end", 12500)], params={"years": 2})
    assert abs(r.value - D("0.1180339887")) < D("1e-9")


def test_mixed_scales_are_normalised():
    # 1.2 billion vs 900 million: the classic thousand-fold mistake
    r = compute(formula="yoy_growth",
                inputs=[inp("current", "1.2", "USD billions"), inp("prior", "900", "USD millions")])
    assert abs(r.value - D("0.3333333333")) < D("1e-9")


def test_scale_word_inside_value():
    r = compute(formula="difference", inputs=[inp("a", "$1.2 billion", None), inp("b", "$900 million", None)])
    assert r.value == D("300000000") and r.unit == "USD"


def test_percent_inputs():
    r = compute(expression="a - b", inputs=[inp("a", "18.4%", None), inp("b", "17.9%", None)],
                result_unit="percent")
    assert r.value == D("0.005") and r.display == "0.50%"


# ------------------------------------------------------------- hard constraints

@pytest.mark.parametrize("chunk_id", [None, "", "  "])
def test_every_input_needs_a_chunk_id(chunk_id):
    with pytest.raises(ComputeError, match="chunk_id"):
        compute(formula="difference", inputs=[inp("a", 1), {"name": "b", "value": 2, "chunk_id": chunk_id}])


def test_missing_and_unexpected_inputs():
    with pytest.raises(ComputeError, match="missing"):
        compute(formula="yoy_growth", inputs=[inp("current", 1)])
    with pytest.raises(ComputeError, match="unexpected"):
        compute(formula="yoy_growth", inputs=[inp("current", 1), inp("prior", 1), inp("x", 1)])


def test_unit_kind_mismatch_rejected():
    with pytest.raises(ComputeError, match="mix unit kinds"):
        compute(formula="share", inputs=[inp("part", 5, "USD millions"), inp("total", 10, "shares")])


def test_scale_given_twice_rejected():
    with pytest.raises(ComputeError, match="scale given twice"):
        compute(formula="difference", inputs=[inp("a", "1.2 billion", "USD millions"), inp("b", 1)])


@pytest.mark.parametrize("kwargs,msg", [
    (dict(formula="yoy_growth", inputs=[inp("current", 5), inp("prior", 0)]), "zero"),
    (dict(expression="a / (b - b)", inputs=[inp("a", 5), inp("b", 2)]), "division by zero"),
    (dict(formula="cagr", inputs=[inp("begin", 10), inp("end", 12)], params={"years": 0}), "years"),
    (dict(formula="cagr", inputs=[inp("begin", 10), inp("end", 12)]), "params"),
    (dict(formula="nope", inputs=[inp("a", 1)]), "unknown formula"),
    (dict(formula="difference", expression="a-b", inputs=[inp("a", 1), inp("b", 1)]), "exactly one"),
    (dict(expression="a + 1", inputs=[inp("a", 1), inp("b", 2)]), "not used"),
    (dict(expression="a", inputs=[inp("a", "—")]), "blank cell"),
])
def test_rejections(kwargs, msg):
    with pytest.raises(ComputeError, match=msg):
        compute(**kwargs)


# ---------------------------------------------------- restricted evaluator safety

@pytest.mark.parametrize("expr", [
    "__import__('os').system('id')",
    "a.__class__",
    "a[0]",
    "(lambda: 1)()",
    "[x for x in (1,2)]",
    "a if a else 1",
    "a > 1",
    "a and 1",
    "'text'",
    "True",
    "open('/etc/passwd')",
    "eval('1')",
    "a ** 9999",
    "a; a",
    "a = 1",
    "abs(a, a)",
    "min()",
    "f'{a}'",
    "a @ a",
    "a // 2",
    "a % 2",
    "a << 2",
])
def test_expression_rejects_everything_but_arithmetic(expr):
    with pytest.raises(ComputeError):
        safe_eval(expr, {"a": D(2)})


def test_expression_complexity_limits():
    with pytest.raises(ComputeError, match="too long"):
        safe_eval("a+" * 200 + "a", {"a": D(1)})
    with pytest.raises(ComputeError, match="too complex"):
        safe_eval("+".join(["a"] * 60), {"a": D(1)})


def test_expression_arithmetic():
    names = {"a": D(10), "b": D(4)}
    assert safe_eval("(a - b) / b * 100", names) == D(150)
    assert safe_eval("avg(a, b)", names) == D(7)
    assert safe_eval("max(a, b) - min(a, b)", names) == D(6)
    assert safe_eval("-a + abs(-b)", names) == D(-6)
    assert safe_eval("a ** 2", names) == D(100)
    assert abs(safe_eval("b ** 0.5", names) - D(2)) < D("1e-20")


def test_decimal_arithmetic_is_exact():
    # 0.1 + 0.2 != 0.3 in binary floating point
    assert safe_eval("a + b", {"a": D("0.1"), "b": D("0.2")}) == D("0.3")


def test_parse_unit():
    assert parse_unit("USD millions").scale == D(10) ** 6
    assert parse_unit("$ in thousands").kind == "USD"
    assert parse_unit("%").scale == D("0.01")
    assert parse_unit(None).scale == 1
    with pytest.raises(ComputeError):
        parse_unit("percent millions")
    with pytest.raises(ComputeError):
        parse_unit("12 !!")
