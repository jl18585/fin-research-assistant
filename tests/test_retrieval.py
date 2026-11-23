import pytest

from app.retrieval.filters import Company, parse_query
from app.retrieval.fusion import rrf_fuse

COMPANIES = [
    Company("ACME", "Acme Corp", ("Acme",)),
    Company("AXP", "American Express", ("Amex",)),
    Company("AWK", "American Water Works", ("American Water",)),
    Company("ALL", "Allstate", match_ticker=False),
    Company("MMM", "3M", ("3M Company",)),
]


def test_rrf_scores_and_order():
    fused = rrf_fuse([["a", "b", "c"], ["b", "c", "d"]], k=60)
    assert [d for d, _ in fused] == ["b", "c", "a", "d"]
    assert dict(fused)["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert dict(fused)["a"] == pytest.approx(1 / 61)


def test_rrf_is_deterministic_on_ties_and_ignores_repeats():
    assert [d for d, _ in rrf_fuse([["x", "y"], ["y", "x"]])] == ["x", "y"]
    assert dict(rrf_fuse([["x", "x", "y"]]))["y"] == pytest.approx(1 / 63)


def test_rrf_weights_top_n_and_validation():
    fused = rrf_fuse([["a", "b"], ["b", "a"]], weights=[2.0, 1.0], top_n=1)
    assert [d for d, _ in fused] == ["a"]
    with pytest.raises(ValueError):
        rrf_fuse([["a"]], weights=[1.0, 1.0])
    with pytest.raises(ValueError):
        rrf_fuse([["a"]], k=0)
    assert rrf_fuse([[], []]) == []


@pytest.mark.parametrize("question,tickers,years,periods,forms", [
    ("What was Acme's revenue in fiscal 2022?", ["ACME"], [2022], [], []),
    ("Compare American Express and American Water Works capex in FY2021 and FY2022.",
     ["AXP", "AWK"], [2021, 2022], [], []),
    ("What risk factors did AXP list in its 2023 10-K?", ["AXP"], [2023], [], ["10-K"]),
    ("How did 3M's gross margin change from FY21 to FY22?", ["MMM"], [2021, 2022], [], []),
    ("Amex Q3 2023 net interest income per the 10-Q", ["AXP"], [2023], ["Q3"], ["10-Q"]),
    ("Did all of Allstate's segments grow in the third quarter of 2022?", ["ALL"], [2022], ["Q3"], ["10-Q"]),
    ("What does the annual report say about fourth quarter 2022 seasonality at Acme?",
     ["ACME"], [2022], ["Q4"], ["10-K"]),
    ("Which company spent $2,022 million on buybacks?", [], [], [], []),
    ("What is a 10-K?", [], [], [], ["10-K"]),
    ("Revenue for 2021-2023 at acme", ["ACME"], [2021, 2023], [], []),
])
def test_parse_query(question, tickers, years, periods, forms):
    f = parse_query(question, COMPANIES)
    assert (f.tickers, f.fiscal_years, f.fiscal_periods, f.form_types) == (tickers, years, periods, forms)


def test_ticker_match_is_case_sensitive_and_whole_word():
    assert parse_query("we hit our acme of performance, said AXPO", COMPANIES).tickers == ["ACME"]
    assert parse_query("axp", COMPANIES).tickers == []
