"""Rewordings made by scripts/augment_testset.py: the wording changes, names and numbers do not."""

import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import augment_testset as aug                                    # noqa: E402
from app.retrieval.filters import Company, parse_query           # noqa: E402


def test_company_written_as_ticker_and_as_registered_name():
    q = "What was Adobe's net profit margin in fiscal 2022?"
    assert aug._swap_name(q, ["ADBE"], long=False) == "What was ADBE's net profit margin in fiscal 2022?"
    assert aug._swap_name(q, ["ADBE"], long=True) == "What was Adobe Inc.'s net profit margin in fiscal 2022?"


def test_registered_name_already_written_out_is_not_doubled():
    q = "What share of Pfizer's assets did total Pfizer Inc. shareholders' equity represent?"
    assert aug._swap_name(q, ["PFE"], long=True) == "What share of Pfizer Inc.'s assets did total Pfizer Inc. shareholders' equity represent?"
    assert aug._swap_name("Is The Boeing Company cyclical?", ["BA"], long=True) is None


def test_no_variant_when_the_name_form_is_the_same():
    assert aug._swap_name("What was AMD's revenue in 2022?", ["AMD"], long=False) is None
    assert aug._swap_name("What was Johnson & Johnson's revenue in 2022?", ["JNJ"], long=True) is None


def test_period_forms():
    assert aug._swap_period("Revenue in fiscal 2022 and fiscal year 2021?") == "Revenue in FY2022 and FY2021?"
    assert aug._swap_period("Capex in FY2022?") == "Capex in fiscal year 2022?"
    assert aug._swap_period("Backlog at September 30, 2023?") is None


def test_typo_leaves_names_and_numbers_alone():
    q = "What was American Express's provision for credit losses in the second quarter of 2023?"
    for seed in range(30):
        out = aug._typo(q, ["AXP"], random.Random(seed))
        assert out and out != q and len(out) == len(q)
        assert "American Express's" in out and re.findall(r"\d+", out) == ["2023"]
        assert sorted(out) == sorted(q)                           # letters moved, none added or dropped


def test_rewordings_are_reproducible_and_differ_from_the_parent():
    row = {"question": "What was Best Buy's operating income as a percentage of revenue in fiscal 2023?", "companies": ["BBY"]}
    one, two = aug.rewordings(row, random.Random(7)), aug.rewordings(row, random.Random(7))
    assert one == two
    kinds = [k for k, _ in one]
    assert kinds == ["name-ticker", "name-long", "period", "wrapper", "plain", "typo"]
    assert all(text != row["question"] for _, text in one)


def test_boeing_is_found_by_its_ticker():
    # found by the rewordings: "BA" used to be ignored, so a question naming Boeing only by ticker had no company
    companies = [Company("BA", "The Boeing Company", ("Boeing",), True), Company("AMD", "Advanced Micro Devices, Inc.", ("AMD",), True)]
    assert parse_query("Which generated more free cash flow in 2022, AMD or BA?", companies).tickers == ["AMD", "BA"]
    assert parse_query("What is the EBITDA margin of a basic company?", companies).tickers == []
