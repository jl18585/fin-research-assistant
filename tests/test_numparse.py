from decimal import Decimal as D

import pytest

from app.tools.numparse import extract_numbers, parse_number


@pytest.mark.parametrize("text,mantissa,scale,pct", [
    ("1,234", "1234", "1", False),
    ("$1,234.50", "1234.50", "1", False),
    ("(1,234)", "-1234", "1", False),           # parenthesised negative
    ("$(1,234)", "-1234", "1", False),
    ("−1,234", "-1234", "1", False),        # unicode minus
    ("12.5%", "12.5", "1", True),
    ("12.5 percent", "12.5", "1", True),
    ("$1.2 billion", "1.2", "1000000000", False),
    ("$1.2B", "1.2", "1000000000", False),
    ("350 thousand", "350", "1000", False),
    ("4.5 million", "4.5", "1000000", False),
    (".75", "0.75", "1", False),
])
def test_parse_number(text, mantissa, scale, pct):
    n = parse_number(text)
    assert n.mantissa == D(mantissa)
    assert n.scale == D(scale)
    assert n.is_percent is pct


@pytest.mark.parametrize("text", ["", "-", "—", "n/a", "abc", "12 and 13", "12 apples"])
def test_parse_number_rejects(text):
    with pytest.raises(ValueError):
        parse_number(text)


def test_extract_keeps_order_and_ignores_embedded_digits():
    found = extract_numbers("FY2022 revenue of $12.5 billion vs 11,600 in Q3; up 7.8%")
    assert [str(n.mantissa) for n in found] == ["12.5", "11600", "7.8"]


def test_decimals_and_significant_digits():
    n = parse_number("0.050")
    assert n.decimals == 3 and n.significant_digits == 2
    assert parse_number("5,000").significant_digits == 4


def test_year_range_is_not_a_negative_number():
    found = extract_numbers("between 2021-2023")
    assert [n.mantissa for n in found] == [D(2021), D(2023)]
