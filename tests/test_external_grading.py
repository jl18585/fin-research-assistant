"""Grading of references that come from outside the project (no unit; yes/no)."""

import pytest

from eval.run_eval import loose_numeric_correct, yes_no_correct


@pytest.mark.parametrize("answer, gold, unit, expected", [
    ("The net change was $18.6 million.", 18.6, "number", True),          # the printed figure with its scale word
    ("It was 18,600,000 dollars.", 18.6, "number", True),                # written out in full
    ("about 380 thousand", 0.38, "number", True),                       # reference in millions, answer in thousands
    ("The total is 3,800.", 3.8, "number", True),
    ("about 19.2", 18.6, "number", False),
    ("It grew 14.1%.", 14.1, "number", False),                           # a percentage is not an amount
    ("14.1%", 14.1, "percent", True),
    ("a ratio of 0.141", 14.1, "percent", True),
    ("It fell by 5.2%.", -5.2, "percent", True),                         # magnitude only; direction is read by a person
    ("No figure is given.", 18.6, "number", False),
])
def test_loose_numeric(answer, gold, unit, expected):
    assert loose_numeric_correct(answer, gold, unit) is expected


def test_yes_no():
    assert yes_no_correct("Yes, it is higher.", "yes") is True
    assert yes_no_correct("No. The 2018 figure is lower.", "yes") is False
    assert yes_no_correct("The ratio is higher in 2018.", "yes") is None      # left to a person


def test_scaled_and_rounded_amount():
    assert loose_numeric_correct("The buyout cost about $0.45 million per locomotive.", "454545", "number")
    assert loose_numeric_correct("About $1.77 billion is due.", "1766.8", "number")          # reference in millions
    assert not loose_numeric_correct("The buyout cost about $0.5 million per locomotive.", "454545", "number")   # one digit
    assert not loose_numeric_correct("The buyout cost about $0.46 million per locomotive.", "454545", "number")
