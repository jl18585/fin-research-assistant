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


# ------------------------------------------------------------- report scope
from app.retrieval.filters import DocInfo, resolve_scope          # noqa: E402
from app.retrieval.rerank import OverlapReranker                  # noqa: E402

DOCS = ([DocInfo(f"BA_{y}_10K", "BA", y, "FY", "10-K") for y in (2020, 2021, 2022)]
        + [DocInfo("BA_2022Q3_10Q", "BA", 2022, "Q3", "10-Q")]
        + [DocInfo(f"BA_2023Q{q}_10Q", "BA", 2023, f"Q{q}", "10-Q") for q in (1, 2, 3)]
        + [DocInfo("VZ_2022_10K", "VZ", 2022, "FY", "10-K"), DocInfo("VZ_2021_10K", "VZ", 2021, "FY", "10-K")])
CO = [Company("BA", "Boeing"), Company("VZ", "Verizon")]


def _scope(question):
    return resolve_scope(parse_query(question, CO), DOCS)


def test_a_fiscal_year_means_the_annual_report_not_the_quarterly_ones():
    assert _scope("What was Boeing's revenue in FY2022?") == ["BA_2022_10K"]
    assert _scope("Has Verizon increased its debt between 2022 and the 2021 fiscal period?") == ["VZ_2022_10K", "VZ_2021_10K"]


def test_a_named_quarter_means_that_quarterly_report():
    assert _scope("What was Boeing's backlog at the end of Q3 2022?") == ["BA_2022Q3_10Q"]
    assert _scope("Boeing 10-Q filings of 2023: what changed in inventory?") == ["BA_2023Q1_10Q", "BA_2023Q2_10Q", "BA_2023Q3_10Q"]


def test_a_year_in_progress_is_its_quarterlies_plus_the_previous_annual_report():
    assert _scope("What production rate changes is Boeing forecasting for FY2023?") == [
        "BA_2023Q1_10Q", "BA_2023Q2_10Q", "BA_2023Q3_10Q", "BA_2022_10K"]


def test_period_outside_the_corpus_gives_an_empty_scope_and_no_period_gives_the_company():
    assert _scope("What were Boeing's total revenues in 2012?") == []
    assert _scope("What was Boeing's revenue in the fourth quarter of 2023?") == []
    assert len(_scope("Is Boeing's business subject to cyclicality?")) == 7
    assert _scope("What is the capital of France?") is None


def test_year_followed_by_a_comma_is_still_a_year():
    assert parse_query("As of Q2'2023, is Boeing spinning off anything?", CO).fiscal_years == [2023]
    assert parse_query("Revenue was 2,023 million", CO).fiscal_years == []
    assert parse_query("In 2022, 2021 and 2020 what did Boeing sell?", CO).fiscal_years == [2022, 2021, 2020]


def test_overlap_reranker_orders_by_shared_words():
    r = OverlapReranker()
    s = r.scores("customer concentration revenue", ["nothing relevant here", "one customer made up 16% of revenue"])
    assert s[1] > s[0]


def test_a_date_written_in_the_question_selects_the_filing_for_that_period_end():
    docs = [DocInfo("BA_2022_10K", "BA", 2022, "FY", "10-K", "2022-12-31"),
            DocInfo("BA_2023Q1_10Q", "BA", 2023, "Q1", "10-Q", "2023-03-31"),
            DocInfo("BA_2023Q2_10Q", "BA", 2023, "Q2", "10-Q", "2023-06-30"),
            DocInfo("BA_2023Q3_10Q", "BA", 2023, "Q3", "10-Q", "2023-09-30"),
            DocInfo("VZ_2023Q3_10Q", "VZ", 2023, "Q3", "10-Q", "2023-09-30")]

    def scope(question):
        return resolve_scope(parse_query(question, CO), docs)
    assert parse_query("cash at Sept. 30, 2023 and December 31st 2022", CO).period_ends == ["2023-09-30", "2022-12-31"]
    assert scope("What was Boeing's total backlog at September 30, 2023?") == ["BA_2023Q3_10Q"]
    assert scope("By how much did Boeing's cash decline between December 31, 2022 and September 30, 2023?") == [
        "BA_2022_10K", "BA_2023Q3_10Q"]
    # a date no filing ends on decides nothing: the year rule applies as before
    assert scope("What did Boeing announce on July 26, 2023?") == ["BA_2023Q1_10Q", "BA_2023Q2_10Q", "BA_2023Q3_10Q", "BA_2022_10K"]
    # no company named: a date alone does not pick filings across companies
    assert scope("What happened at September 30, 2023?") != ["BA_2023Q3_10Q", "VZ_2023Q3_10Q"]


# ------------------------------------------------------------------ several filings (V3)
def test_scope_for_questions_that_need_several_filings():
    docs = [DocInfo(f"VZ_{y}_10K", "VZ", y, "FY", "10-K", f"{y}-12-31") for y in (2020, 2021, 2022)]
    docs += [DocInfo("VZ_2022Q3_10Q", "VZ", 2022, "Q3", "10-Q", "2022-09-30"),
             DocInfo("VZ_2023Q1_10Q", "VZ", 2023, "Q1", "10-Q", "2023-03-31"),
             DocInfo("BA_2022_10K", "BA", 2022, "FY", "10-K", "2022-12-31")]

    def scope(question, **kw):
        return resolve_scope(parse_query(question, CO), docs, **kw)
    # a year before the first annual report is a comparative column of the next two
    q = "Did Verizon's operating margin improve between 2019 and 2022?"
    assert scope(q) == ["VZ_2022_10K"]
    assert sorted(scope(q, across_filings=True)) == ["VZ_2020_10K", "VZ_2021_10K", "VZ_2022_10K"]
    # a fourth quarter is the annual report and the third-quarter 10-Q
    q = "What were Verizon's revenues in the fourth quarter of 2022?"
    assert scope(q) == ["VZ_2022_10K"]
    assert sorted(scope(q, across_filings=True)) == ["VZ_2022Q3_10Q", "VZ_2022_10K"]
    # two companies, one year: one annual report each, with or without the rules
    q = "Which had the higher 2022 revenue, Verizon or Boeing?"
    assert sorted(scope(q, across_filings=True)) == sorted(scope(q)) == ["BA_2022_10K", "VZ_2022_10K"]
    # a year nothing in the corpus covers stays empty
    assert scope("What were Verizon's revenues in 2012?", across_filings=True) == []


def test_ranked_chunks_are_taken_from_the_filings_in_turn():
    from app.retrieval.search import _in_turn
    from app.retrieval.keyword import Hit

    def hit(i, doc):
        return Hit(chunk_id=i, score=1.0 / i, doc_key=doc, ticker="X", company="X", fiscal_year=2022, fiscal_period="FY",
                   form_type="10-K", report_date=None, section="", page_start=None, page_end=None, chunk_type="text", text="", meta={})
    hits = [hit(1, "A"), hit(2, "A"), hit(3, "A"), hit(4, "B"), hit(5, "A"), hit(6, "B"), hit(7, "C")]
    assert [h.chunk_id for h in _in_turn(hits, 5)] == [1, 4, 7, 2, 6]
    assert [h.chunk_id for h in _in_turn(hits, 20)] == [1, 4, 7, 2, 6, 3, 5]


# ---- years written right after each company (found at V3 acceptance: v3-m17)

_V3_COMPANIES = [Company("AMD", "Advanced Micro Devices", ("AMD",)), Company("BBY", "Best Buy"), Company("BA", "Boeing"),
                 Company("VZ", "Verizon"), Company("PEP", "PepsiCo"), Company("MMM", "3M"), Company("ADBE", "Adobe")]
_V3_DOCS = [DocInfo("AMD_2021_10K", "AMD", 2021, "FY", "10-K"), DocInfo("AMD_2022_10K", "AMD", 2022, "FY", "10-K"),
            DocInfo("AMD_2023Q1_10Q", "AMD", 2023, "Q1", "10-Q"),
            DocInfo("BESTBUY_2022_10K", "BBY", 2022, "FY", "10-K"), DocInfo("BESTBUY_2023_10K", "BBY", 2023, "FY", "10-K"),
            DocInfo("BOEING_2022_10K", "BA", 2022, "FY", "10-K"), DocInfo("BOEING_2023Q1_10Q", "BA", 2023, "Q1", "10-Q"),
            DocInfo("PEPSICO_2022_10K", "PEP", 2022, "FY", "10-K", "2022-12-31"),
            DocInfo("PEPSICO_2022Q3_10Q", "PEP", 2022, "Q3", "10-Q", "2022-09-03")]


def test_years_after_each_company_belong_to_that_company():
    q = ("Among AMD (2022), Best Buy (fiscal 2023) and Boeing (2022), which had the fastest and which the "
         "slowest revenue growth over the prior fiscal year?")
    f = parse_query(q, _V3_COMPANIES)
    assert f.fiscal_years == [2022, 2023]
    assert f.company_years == {"AMD": [2022], "BBY": [2023], "BA": [2022]}
    assert resolve_scope(f, _V3_DOCS, across_filings=True) == ["AMD_2022_10K", "BESTBUY_2023_10K", "BOEING_2022_10K"]


def test_possessive_form_pairs_too():
    f = parse_query("Compare Best Buy's fiscal 2023 net margin with Verizon's 2022 net margin.", _V3_COMPANIES)
    assert f.company_years == {"BBY": [2023], "VZ": [2022]}


def test_years_are_shared_when_not_every_company_has_its_own():
    assert parse_query("Whose revenue grew faster in 2022 than in 2021, Verizon's or PepsiCo's?", _V3_COMPANIES).company_years == {}
    assert parse_query("Compare AMD's 2022 revenue with Boeing's. And in 2021?", _V3_COMPANIES).company_years == {}
    # the same year after each company: nothing to tell apart
    assert parse_query("Compare the gross margins of 3M (2022) and Adobe (fiscal 2022).", _V3_COMPANIES).company_years == {}
    # one company with two years is a comparison over time
    assert parse_query("Did Verizon's operating margin improve between 2019 and 2022?", _V3_COMPANIES).company_years == {}


def test_fourth_quarter_named_by_the_nine_month_date_keeps_the_annual_report():
    q = ("What was PepsiCo's net revenue for the part of fiscal 2022 after the 36 weeks ended September 3, 2022 "
         "(its fourth quarter)?")
    f = parse_query(q, _V3_COMPANIES)
    assert resolve_scope(f, _V3_DOCS, across_filings=True) == ["PEPSICO_2022Q3_10Q", "PEPSICO_2022_10K"]
    assert resolve_scope(f, _V3_DOCS) == ["PEPSICO_2022Q3_10Q"]                 # V2 behaviour unchanged
    plain = parse_query("What was PepsiCo's net revenue for the 36 weeks ended September 3, 2022?", _V3_COMPANIES)
    assert resolve_scope(plain, _V3_DOCS, across_filings=True) == ["PEPSICO_2022Q3_10Q"]
