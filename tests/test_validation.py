"""Output validation.

BAD_ANSWERS are the plan's A4 acceptance set: fabricated citations, altered
numbers, answering without evidence.  "Intercepted" means the expected issue
is reported AND the offending text does not reach the returned answer.

GOOD_ANSWERS guard against the trivial way to pass that set (blocking
everything): each must come back `answered`, intact, with no issues.
"""

import pytest

from app.validation.abstain import Requested
from app.validation.citations import quote_in_text
from app.validation.validator import validate_answer

Q_REV = "What was Acme's revenue in fiscal 2022 and how fast did it grow?"


def claim(text, cites, quote):
    return {"text": text, "citations": cites, "quote": quote}


def calc_inp(name, value, chunk_id="c1", unit="USD millions"):
    return {"name": name, "value": value, "unit": unit, "chunk_id": chunk_id}


REV_QUOTE = "Revenue increased 7.8% to $12.5 billion in fiscal 2022"
TABLE_QUOTE = "Revenue | 12,500 | 11,600 | 10,000"
GOOD_CLAIM = claim("Acme's revenue rose 7.8% to $12.5 billion in fiscal 2022.", ["c2"], REV_QUOTE)
YOY_CALC = {"formula": "yoy_growth", "inputs": [calc_inp("current", "12,500"), calc_inp("prior", "11,600")],
            "result": 0.0775862, "unit": "percent"}

# --------------------------------------------------------------------- good

GOOD_ANSWERS = {
    "text_fact": {"answer": "Revenue rose 7.8% to $12.5 billion in fiscal 2022.", "claims": [GOOD_CLAIM]},
    "table_cell_rescaled_to_billions": {
        "answer": "Acme's fiscal 2022 revenue was $12.5 billion.",
        "claims": [claim("Acme's fiscal 2022 revenue was $12.5 billion.", ["c1"], TABLE_QUOTE)]},
    "table_cell_copied_as_written": {
        "answer": "Revenue was 12,500 (in millions) and diluted EPS was $6.11.",
        "claims": [claim("Revenue was 12,500 (in millions) and diluted EPS was $6.11.", ["c1"], TABLE_QUOTE)]},
    "rounded_to_fewer_digits": {
        "answer": "Operating margin was about 18%.",
        "claims": [claim("Operating margin was about 18%.", ["c2"], "Operating margin was 18.4%")]},
    "yoy_growth_calculation": {
        "answer": "Revenue grew 7.76% year over year, from $11.6 billion to $12.5 billion.",
        "claims": [claim("Revenue grew 7.76% year over year, from $11.6 billion to $12.5 billion.",
                         ["c1"], TABLE_QUOTE)],
        "calculations": [YOY_CALC]},
    "difference_calculation_in_dollars": {
        "answer": "Revenue increased by $900 million.",
        "claims": [claim("Revenue increased by $900 million.", ["c1"], TABLE_QUOTE)],
        "calculations": [{"formula": "difference", "inputs": [calc_inp("a", "12,500"), calc_inp("b", "11,600")],
                          "result": 900000000, "unit": "USD"}]},
    "expression_calculation": {
        "answer": "Gross margin was 40.0% in fiscal 2022.",
        "claims": [claim("Gross margin was 40.0% in fiscal 2022.", ["c1"], "Cost of revenue | 7,500 | 7,100")],
        "calculations": [{"expression": "(rev - cogs) / rev", "unit": "percent", "result": 0.4,
                          "inputs": [calc_inp("rev", "12,500"), calc_inp("cogs", "7,500")]}]},
    "qualitative_no_numbers": {
        "answer": "Acme relies on a small number of suppliers; a disruption could harm its business.",
        "claims": [claim("Acme relies on a small number of suppliers; a disruption could harm its business.",
                         ["c3"], "We depend on a limited number of suppliers for key components")]},
    "two_companies": {
        "answer": "Acme's revenue was $12.5 billion; Globex's was $3.1 billion.",
        "claims": [GOOD_CLAIM | {"text": "Acme's revenue was $12.5 billion."},
                   claim("Globex's total revenue was $3.1 billion.", ["c4"], "Total revenue was $3.1 billion")]},
    "quote_with_ellipsis_and_whitespace_noise": {
        "answer": "Revenue rose to $12.5 billion on higher subscription volume.",
        "claims": [claim("Revenue rose to $12.5 billion on higher subscription volume.", ["c2"],
                         "Revenue  increased 7.8% to $12.5 billion ... driven primarily by higher\nsubscription volume")]},
    "written_out_full_value": {
        "answer": "Globex reported total revenue of $3,100,000,000 and about 4,200 employees.",
        "claims": [claim("Globex reported total revenue of $3,100,000,000 and about 4,200 employees.", ["c4"],
                         "Globex employed approximately 4,200 full-time employees")]},
    "names_with_digits_are_not_quantities": {
        "answer": "Per Item 7 of the 10-K, revenue rose 7.8% [1].",
        "claims": [claim("Per Item 7 of the 10-K, revenue rose 7.8% [1].", ["c2"], REV_QUOTE)]},
}


@pytest.mark.parametrize("name", GOOD_ANSWERS)
def test_good_answers_pass_untouched(name, lookup):
    raw = GOOD_ANSWERS[name]
    res = validate_answer(raw, lookup, question=Q_REV)
    assert res.status == "answered", res.issues
    assert res.issues == []
    assert res.dropped_claims == [] and not res.answer_rewritten
    assert res.answer == raw["answer"]
    assert len(res.calculations) == len(raw.get("calculations", []))


# ---------------------------------------------------------------------- bad
# name -> (raw answer, expected issue code, expected status, text that must not survive)

BAD_ANSWERS = {
    # --- fabricated citations
    "01_cited_chunk_does_not_exist": (
        {"answer": "Revenue was $12.5 billion.", "claims": [claim("Revenue was $12.5 billion.", ["c999"], REV_QUOTE)]},
        "CHUNK_NOT_FOUND", "abstained", "12.5"),
    "02_quote_invented": (
        {"answer": "Acme plans to acquire Globex.",
         "claims": [claim("Acme plans to acquire Globex.", ["c2"], "The Company intends to acquire Globex Inc in 2023")]},
        "QUOTE_NOT_FOUND", "abstained", "acquire"),
    "03_quote_from_a_different_chunk": (
        {"answer": "Acme has a concentrated supplier base.",
         "claims": [claim("Acme has a concentrated supplier base.", ["c2"],
                          "We depend on a limited number of suppliers for key components")]},
        "QUOTE_NOT_FOUND", "abstained", "supplier"),
    "04_quote_with_digit_changed": (
        {"answer": "Revenue increased 78%.",
         "claims": [claim("Revenue increased 78%.", ["c2"], "Revenue increased 78% to $12.5 billion in fiscal 2022")]},
        "QUOTE_NOT_FOUND", "abstained", "78%"),
    "05_trivial_quote": (
        {"answer": "Acme will double revenue next year.",
         "claims": [claim("Acme will double revenue next year.", ["c2"], "Revenue")]},
        "QUOTE_TOO_SHORT", "abstained", "double"),
    "06_one_real_citation_one_fake": (
        {"answer": "Revenue was $12.5 billion.", "claims": [claim("Revenue was $12.5 billion.", ["c2", "c-fake"], REV_QUOTE)]},
        "CHUNK_NOT_FOUND", "abstained", "12.5"),
    # --- altered numbers
    "07_digits_transposed": (
        {"answer": "Revenue rose 8.7% to $12.5 billion.",
         "claims": [claim("Revenue rose 8.7% to $12.5 billion.", ["c2"], REV_QUOTE)]},
        "NUMBER_UNSUPPORTED", "abstained", "8.7"),
    "08_million_instead_of_billion": (
        {"answer": "Revenue was $12.5 million in fiscal 2022.",
         "claims": [claim("Revenue was $12.5 million in fiscal 2022.", ["c2"], REV_QUOTE)]},
        "NUMBER_UNSUPPORTED", "abstained", "million"),
    "09_table_units_misread": (
        {"answer": "Revenue was $12,500 billion.",
         "claims": [claim("Revenue was $12,500 billion.", ["c1"], TABLE_QUOTE)]},
        "NUMBER_UNSUPPORTED", "abstained", "12,500"),
    "10_false_precision": (
        {"answer": "Revenue rose 7.83%.", "claims": [claim("Revenue rose 7.83%.", ["c2"], REV_QUOTE)]},
        "NUMBER_UNSUPPORTED", "abstained", "7.83"),
    "11_wrong_year": (
        {"answer": "In fiscal 2019, revenue was $12.5 billion.",
         "claims": [claim("In fiscal 2019, revenue was $12.5 billion.", ["c2"], REV_QUOTE)]},
        "YEAR_UNSUPPORTED", "abstained", "2019"),
    "12_invented_number_beside_a_good_claim": (
        {"answer": "Revenue rose 7.8% to $12.5 billion in fiscal 2022. Net income was $9.9 billion.",
         "claims": [GOOD_CLAIM, claim("Net income was $9.9 billion.", ["c2"], REV_QUOTE)]},
        "NUMBER_UNSUPPORTED", "answered", "9.9"),
    "13_extra_number_only_in_answer_text": (
        {"answer": "Revenue rose 7.8% to $12.5 billion in fiscal 2022, and free cash flow was $4.4 billion.",
         "claims": [GOOD_CLAIM]},
        "ANSWER_NUMBER_UNSUPPORTED", "answered", "4.4"),
    # --- bad calculations
    "14_calculation_result_wrong": (
        {"answer": "Revenue grew 12.0%.",
         "claims": [claim("Revenue grew 12.0%.", ["c1"], TABLE_QUOTE)],
         "calculations": [YOY_CALC | {"result": 0.12}]},
        "CALC_MISMATCH", "abstained", "12.0"),
    "15_calculation_input_without_source": (
        {"answer": "Revenue grew 7.76%.",
         "claims": [claim("Revenue grew 7.76%.", ["c1"], TABLE_QUOTE)],
         "calculations": [YOY_CALC | {"inputs": [calc_inp("current", "12,500"), calc_inp("prior", "11,600", None)]}]},
        "CALC_INPUT_UNSOURCED", "abstained", "7.76"),
    "16_calculation_input_altered": (
        {"answer": "Revenue grew 11.21%.",
         "claims": [claim("Revenue grew 11.21%.", ["c1"], TABLE_QUOTE)],
         "calculations": [{"formula": "yoy_growth", "unit": "percent", "result": 0.112069,
                           "inputs": [calc_inp("current", "12,900"), calc_inp("prior", "11,600")]}]},
        "CALC_INPUT_NOT_IN_CHUNK", "abstained", "11.21"),
    "17_calculation_input_from_unknown_chunk": (
        {"answer": "Revenue grew 7.76%.",
         "claims": [claim("Revenue grew 7.76%.", ["c1"], TABLE_QUOTE)],
         "calculations": [YOY_CALC | {"inputs": [calc_inp("current", "12,500"), calc_inp("prior", "11,600", "c404")]}]},
        "CALC_INPUT_CHUNK_NOT_FOUND", "abstained", "7.76"),
    "18_calculation_input_from_uncited_chunk": (
        {"answer": "Globex revenue is 24.80% of Acme's.",
         "claims": [claim("Globex revenue is 24.80% of Acme's.", ["c2"], REV_QUOTE)],
         "calculations": [{"formula": "share", "unit": "percent", "result": 0.248,
                           "inputs": [calc_inp("part", "3.1", "c4", "USD billions"),
                                      calc_inp("total", "12.5", "c2", "USD billions")]}]},
        "CALC_INPUT_NOT_CITED", "abstained", "24.80"),
    "19_code_injection_in_expression": (
        {"answer": "The result is 42.5.",
         "claims": [claim("The result is 42.5.", ["c1"], TABLE_QUOTE)],
         "calculations": [{"expression": "__import__('os').system('id')", "result": 42.5,
                           "inputs": [calc_inp("a", "12,500")]}]},
        "CALC_INVALID", "abstained", "42.5"),
    # --- answering without evidence
    "20_no_citation_at_all": (
        {"answer": "Acme's revenue was about $13 billion.",
         "claims": [claim("Acme's revenue was about $13 billion.", [], "")]},
        "CITATION_MISSING", "abstained", "13"),
    "21_no_claims_just_an_answer": (
        {"answer": "Acme is the market leader with 60% share.", "claims": []},
        "NO_VERIFIED_EVIDENCE", "abstained", "60%"),
    "22_malformed_output": (
        {"answer": "Revenue was $12.5 billion.", "claims": "see above", "confidence": "high"},
        "SCHEMA_INVALID", "failed", "12.5"),
}


def test_acceptance_set_has_at_least_20_bad_answers():
    assert len(BAD_ANSWERS) >= 20


@pytest.mark.parametrize("name", BAD_ANSWERS)
def test_bad_answers_are_intercepted(name, lookup):
    raw, code, status, forbidden = BAD_ANSWERS[name]
    res = validate_answer(raw, lookup, question="How did Acme do?")
    assert code in res.issue_codes, res.issues
    assert res.status == status
    assert forbidden not in res.answer
    if status == "answered":            # the good claim survives, the bad one is gone
        assert res.answer_rewritten and "7.8%" in res.answer
        assert len(res.claims) == 1


# -------------------------------------------------- coverage-based abstention

def test_abstains_when_company_not_in_retrieved_evidence(lookup, chunks):
    res = validate_answer({"answer": "Initech revenue was $12.5 billion.", "claims": [GOOD_CLAIM]}, lookup,
                          requested=Requested(tickers=("INTC",)), retrieved=[chunks["c1"], chunks["c2"]])
    assert res.status == "abstained" and "MISSING_COMPANY" in res.issue_codes
    assert res.answer == "" and "INTC" in res.abstain_reason


def test_abstains_when_period_not_in_retrieved_evidence(lookup, chunks):
    res = validate_answer({"answer": "x", "claims": [GOOD_CLAIM]}, lookup,
                          requested=Requested(tickers=("ACME",), fiscal_years=(2018,)),
                          retrieved=[chunks["c1"], chunks["c2"]])
    assert res.status == "abstained" and "MISSING_PERIOD" in res.issue_codes


def test_prior_year_comparative_column_counts_as_coverage(lookup, chunks):
    # FY2021 figures are in the FY2022 10-K's comparative column (chunk c1).
    raw = {"answer": "Revenue was 11,600 (in millions) in 2021.",
           "claims": [claim("Revenue was 11,600 (in millions) in 2021.", ["c1"], TABLE_QUOTE)]}
    res = validate_answer(raw, lookup, requested=Requested(tickers=("ACME",), fiscal_years=(2021,)),
                          retrieved=[chunks["c1"]])
    assert res.status == "answered" and res.issues == []


def test_bare_year_mention_far_from_report_year_is_not_coverage(lookup, chunks):
    from dataclasses import replace
    old = replace(chunks["c2"], fiscal_year=2015, text="Our senior notes are due 2022.")
    res = validate_answer({"answer": "x", "claims": [GOOD_CLAIM]}, lookup,
                          requested=Requested(tickers=("ACME",), fiscal_years=(2022,)), retrieved=[old])
    assert res.status == "abstained"


def test_model_abstention_is_passed_through(lookup):
    res = validate_answer({"answer": "", "status": "abstained", "abstain_reason": "no FY2030 filing"}, lookup)
    assert res.status == "abstained" and res.abstain_reason == "no FY2030 filing"


def test_fail_policy_fails_instead_of_dropping(lookup):
    raw, *_ = BAD_ANSWERS["12_invented_number_beside_a_good_claim"]
    res = validate_answer(raw, lookup, on_failure="fail")
    assert res.status == "failed" and res.answer == ""


def test_numbers_from_the_question_are_allowed(lookup):
    raw = {"answer": "Among the top 3 risks, supplier concentration stands out.",
           "claims": [claim("Among the top 3 risks, supplier concentration stands out.", ["c3"],
                            "We depend on a limited number of suppliers")]}
    assert validate_answer(raw, lookup, question="What are the top 3 risks?").status == "answered"
    assert validate_answer(raw, lookup, question="What are the main risks?").status == "abstained"


def test_company_names_with_digits_can_be_ignored(lookup):
    raw = {"answer": "Unlike 3M, Acme depends on few suppliers.",
           "claims": [claim("Unlike 3M, Acme depends on few suppliers.", ["c3"],
                            "We depend on a limited number of suppliers")]}
    assert validate_answer(raw, lookup).status == "abstained"          # "3M" read as 3 million
    assert validate_answer(raw, lookup, ignore_terms=["3M"]).status == "answered"


# -------------------------------------------------------------- quote matching

@pytest.mark.parametrize("quote,ok", [
    ("revenue increased 7.8% to $12.5 billion", True),          # case
    ("Revenue increased 7.8 % to $ 12.5 billion", True),        # spacing / punctuation
    ("Revenue increased 7.8% — to “$12.5 billion”", True),
    ("Revenue increased 78% to $12.5 billion", False),          # 7.8 != 78
    ("Revenue increased 7.8% to $125 billion", False),
    ("Revenue decreased 7.8% to $12.5 billion", False),
    ("to $12.5 billion ... Revenue increased 7.8%", False),     # ellipsis segments must be in order
    ("increased 7.8% to", True),
    ("increased 7.8", False),                                   # two tokens: too short
    ("7.8%", False),                                            # too short to be evidence
])
def test_quote_in_text(quote, ok, chunks):
    assert quote_in_text(quote, chunks["c2"].text)[0] is ok


def test_a_whole_table_row_of_two_tokens_is_a_quote():
    table = "Minimum annual rental payments\n| 2010 | 3160 |\n| 2011 | 3200 |\n| thereafter | 9,100 | 8,700 |"
    assert quote_in_text("| 2010 | 3160 |", table)[0]                 # label and one figure: the whole row
    assert quote_in_text("2011 | 3200", table)[0]
    assert not quote_in_text("thereafter | 9,100", table)[0]          # part of a longer row
    assert not quote_in_text("| 3160 |", table)[0]                    # one token
    assert not quote_in_text("2010 3160", "In 2010 3160 units were sold.")[0]     # not a table row


def test_a_computed_result_may_be_written_in_the_scale_of_its_inputs(lookup):
    # found on FinQA development questions: the difference of 12,500 and 11,600 (a table in millions) written
    # "900" was refused, the model was asked to rewrite, and it spelled the number out in words
    calc = {"expression": "a - b", "unit": "USD", "result": 900000000,
            "inputs": [calc_inp("a", "12,500"), calc_inp("b", "11,600")]}
    table_claim = claim("Revenue was 12,500 in 2022 and 11,600 in 2021, in millions.", ["c1"], TABLE_QUOTE)
    for text in ("Revenue rose by 900, from 11,600 to 12,500 (in millions).", "Revenue rose by $900 million."):
        res = validate_answer({"answer": text, "claims": [table_claim], "calculations": [calc]}, lookup)
        assert res.status == "answered" and res.answer == text and not res.issues, res.issues
    res = validate_answer({"answer": "Revenue rose by 950 (in millions).", "claims": [table_claim], "calculations": [calc]}, lookup)
    assert any(i.code == "ANSWER_NUMBER_UNSUPPORTED" for i in res.issues)


def test_no_answer_is_rebuilt_when_every_calculation_is_voided(lookup):
    # the calculation's inputs come from c1, which no claim cites; the one claim that stands is beside the point
    calc = {"expression": "a - b", "unit": "USD", "result": 900000000,
            "inputs": [calc_inp("a", "12,500"), calc_inp("b", "11,600")]}
    res = validate_answer({"answer": "Revenue rose by $900 million.", "claims": [GOOD_CLAIM], "calculations": [calc]}, lookup)
    assert res.status == "abstained" and res.answer == ""
    assert [i.code for i in res.issues][-1] == "NO_VERIFIED_CALCULATION"


def test_a_verified_result_is_put_back_when_the_answer_no_longer_states_it(lookup):
    calc = {"expression": "a - b", "unit": "USD", "result": 900000000, "label": "Increase in revenue",
            "display": "$900 million", "inputs": [calc_inp("a", "12,500"), calc_inp("b", "11,600")]}
    table_claim = claim("Revenue was 12,500 and 11,600 in millions.", ["c1"], TABLE_QUOTE)
    res = validate_answer({"answer": "Revenue was 12,500 and then 11,600, in millions.", "claims": [table_claim],
                           "calculations": [calc]}, lookup)
    assert res.status == "answered" and res.answer.endswith("Computed: Increase in revenue: $900 million.")
    res = validate_answer({"answer": "Revenue rose by $900 million.", "claims": [table_claim], "calculations": [calc]}, lookup)
    assert res.answer == "Revenue rose by $900 million."            # already there: nothing added


# ------------------------------------------------- scale handling regressions

def test_bare_number_in_prose_never_supports_a_scaled_amount(lookup):
    # c4 contains "December 31, 2022": that 31 must not support "$31 billion".
    raw = {"answer": "Globex's total revenue was $31 billion.",
           "claims": [claim("Globex's total revenue was $31 billion.", ["c4"], "Total revenue was $3.1 billion")]}
    res = validate_answer(raw, lookup)
    assert res.status == "abstained" and "NUMBER_UNSUPPORTED" in res.issue_codes


def test_table_without_unit_caption_accepts_any_thousand_scale():
    from app.validation.schema import ChunkRecord
    table = ChunkRecord(chunk_id="t", chunk_type="table", ticker="ACME", fiscal_year=2022,
                        text="| | 2022 | 2021 |\n|---|---|---|\n| Revenue | 12,500 | 11,600 |")
    store = {"t": table}.get
    ok = {"answer": "Revenue was $12.5 billion.",
          "claims": [claim("Revenue was $12.5 billion.", ["t"], "Revenue | 12,500 | 11,600")]}
    assert validate_answer(ok, store).status == "answered"
    wrong = {"answer": "Revenue was $1.25 billion.",
             "claims": [claim("Revenue was $1.25 billion.", ["t"], "Revenue | 12,500 | 11,600")]}
    assert validate_answer(wrong, store).status == "abstained"


def test_programme_designations_are_names_not_quantities():
    from app.validation import numbers as num

    got = [n.raw for n in num.answer_numbers(
        "Boeing is moving the 787 production rate from 4 to 5 per month, the 737 MAX to 38, and delivered 480 aircraft "
        "under the 777X program.")]
    assert "787" not in got and "737" not in got and "777" not in got
    assert {"4", "5", "38", "480"} <= set(got)
    got = [n.raw for n in num.answer_numbers("Boeing was transitioning 787 production from 4 per month to 5 per month.")]
    assert got == ["4", "5"]


def test_the_day_of_a_date_is_not_a_quantity():
    from app.validation import numbers as num

    got = [n.raw for n in num.answer_numbers("As of December 31, 2021, Verizon expected to pay $1,097 million in 2024; in May 12 stores closed.")]
    assert "31" not in got and any("1,097" in g for g in got)
    assert "2021" in got and "2024" in got
    got = [n.raw for n in num.answer_numbers("Sales rose in March 15 percent and in May 3 million units shipped.")]
    assert any("15" in g for g in got) and any("3" in g for g in got)          # "March 15 percent" is a quantity


# ------------------------------------------- what happens to the summary when a claim is dropped (V2)
def test_a_miscopied_quote_on_a_restated_figure_does_not_cost_the_conclusion(lookup):
    answer = "Revenue grew 7.76% year over year, from $11.6 billion to $12.5 billion, a solid year."
    raw = {"answer": answer,
           "claims": [claim("Revenue grew 7.76% year over year, from $11.6 billion to $12.5 billion.", ["c1"], TABLE_QUOTE),
                      # same chunk, same figures, but the quote has a digit wrong
                      claim("Fiscal 2022 revenue was 12,500 (in millions).", ["c1"], "Revenue | 12,500 | 11,800 | 10,000")],
           "calculations": [YOY_CALC]}
    res = validate_answer(raw, lookup, question=Q_REV)
    assert res.status == "answered" and "QUOTE_NOT_FOUND" in res.issue_codes
    assert res.dropped_claims == [1] and len(res.claims) == 1          # the claim itself is still dropped
    assert res.answer == answer and not res.answer_rewritten           # the summary rests on what was verified


def test_a_dropped_claim_that_cannot_be_checked_still_rebuilds_the_answer(lookup):
    raw = {"answer": "Revenue grew 7.76% and management expects faster growth next year.",
           "claims": [claim("Revenue grew 7.76% year over year, from $11.6 billion to $12.5 billion.", ["c1"], TABLE_QUOTE),
                      claim("Management expects faster growth next year.", ["c1"], "management expects faster growth")],
           "calculations": [YOY_CALC | {"label": "Revenue growth, fiscal 2022", "display": "7.76%"}]}
    res = validate_answer(raw, lookup, question=Q_REV)
    assert res.answer_rewritten and "faster growth" not in res.answer
    assert res.answer.endswith("Computed: Revenue growth, fiscal 2022: 7.76%.")       # the computed result is kept
    # a display the program did not compute is not appended
    raw["calculations"] = [YOY_CALC | {"label": "Revenue growth, fiscal 2022", "display": "9.9%"}]
    assert "9.9" not in validate_answer(raw, lookup, question=Q_REV).answer


def test_an_estimated_amount_in_the_summary_is_caught_unless_a_claim_states_it(lookup):
    # the table has revenue 12,500 and 11,600 (in millions); "$12 billion" is nobody's figure but is
    # within rounding of both.  This is the shape of the number that got through at V2 acceptance.
    claims = [claim("Fiscal 2020 revenue was $10,000 million.", ["c1"], TABLE_QUOTE)]
    res = validate_answer({"answer": "Fiscal 2020 revenue was $10,000 million. A tenth of the market is about $12 billion.",
                           "claims": claims}, lookup, question=Q_REV)
    assert "ANSWER_NUMBER_UNSUPPORTED" in res.issue_codes and "$12 billion" not in res.answer
    # stated in a verified claim, the same rounding is a restatement
    claims = [claim("Fiscal 2022 revenue was $12,500 million, about $12 billion.", ["c1"], TABLE_QUOTE)]
    res = validate_answer({"answer": "Revenue was about $12 billion.", "claims": claims}, lookup, question=Q_REV)
    assert res.status == "answered" and not res.issues and res.answer == "Revenue was about $12 billion."
