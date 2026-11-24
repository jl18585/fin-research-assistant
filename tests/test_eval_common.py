from eval.common import covers, evidence_ranks, passage_covers, passage_ranks

PARA = ("Net revenue for 2022 was $23.6 billion, an increase of 44% compared to 2021. The increase was primarily "
        "driven by higher sales of our EPYC server processors, higher semi-custom product sales and the inclusion "
        "of Xilinx embedded product sales.")
HEADING = "ITEM 7. MANAGEMENT'S DISCUSSION AND ANALYSIS. The following discussion should be read with the financial statements."
EV = {"doc": "AMD_2022_10K", "page": 43, "evidence_text": PARA}


def test_page_level_counts_any_chunk_of_the_page_passage_level_does_not():
    # the real case from V0: the heading chunk of the gold page was retrieved, the paragraph was not
    assert covers("AMD_2022_10K", 43, 43, EV)
    assert not passage_covers("AMD_2022_10K", 43, 43, HEADING, EV)
    assert passage_covers("AMD_2022_10K", 43, 44, "Overview. " + PARA + " Gross margin was 45%.", EV)
    assert not passage_covers("BOEING_2022_10K", 43, 43, PARA, EV)             # right words, wrong document


def test_evidence_longer_than_a_chunk_matches_chunks_inside_it_on_the_gold_page():
    words = [f"w{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(600)]        # 600 distinct words
    long_ev = {"doc": "D", "page": 5, "evidence_text": " ".join(words)}
    part = " ".join(words[200:400])
    assert passage_covers("D", 5, 5, part, long_ev)                             # a third of the evidence, all inside it
    assert not passage_covers("D", 6, 6, part, long_ev)                         # same words on another page
    assert not passage_covers("D", 5, 5, part + " " + " ".join(f"other{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(200)), long_ev)


def test_shared_common_words_are_not_a_match():
    ev = {"doc": "D", "page": 1, "evidence_text": "The increase in net revenue was driven by higher sales of our server processors in the year."}
    other = ("The decrease in cost of sales was due to the mix of products sold in the year and the effect of our "
             "pricing in the market, driven by higher demand in net terms.")
    assert not passage_covers("D", 2, 2, other, ev)


def test_quote_and_contains_forms_for_hand_written_evidence():
    row = "| Total assets | $67,580 | $12,419 |"
    assert passage_covers("D", 1, 1, "| Cash | 1 |\n" + row, {"doc": "D", "page": 9, "quote": row})   # page not needed
    assert not passage_covers("D", 1, 1, "| Total assets | $67,581 | $12,419 |", {"doc": "D", "page": 1, "quote": row})
    ev = {"doc": "D", "page": 1, "contains": ["Net income", "7,514"]}
    assert passage_covers("D", 3, 3, "| Net  income | $7,514 | $8,060 |", ev)
    assert not passage_covers("D", 1, 1, "| Net income | $8,060 |", ev)
    assert passage_covers("D", 1, 2, "anything", {"doc": "D", "page": 2})        # nothing to match on: page level


def test_rank_helpers_return_first_matching_rank_per_evidence_item():
    ranked = [("AMD_2022_10K", 43, 43, HEADING), ("AMD_2022_10K", 44, 44, "x"), ("AMD_2022_10K", 43, 43, PARA)]
    assert evidence_ranks([r[:3] for r in ranked], [EV]) == [1]
    assert passage_ranks(ranked, [EV]) == [3]
    assert passage_ranks(ranked[:2], [EV]) == [None]


def test_answer_key_rank_accepts_listed_extra_filings_only():
    from eval.common import answer_key_rank

    q = {"gold_evidence": [{"doc": "A_2021_10K"}], "answer_keys": [["JV transaction", "8,107"], ["JV transaction", "8,086"]]}
    ranked = [("A_2022_10K", "JV transaction | (8,107)"), ("A_2020_10K", "| JV   transaction | (8,086) |"),
              ("A_2021_10K", "Gain on JV transaction | (6) | (8,107)")]
    assert answer_key_rank(ranked, q) == 3
    assert answer_key_rank(ranked, {**q, "answer_key_docs": ["A_2020_10K"]}) == 2
    assert answer_key_rank(ranked, {"gold_evidence": [{"doc": "A_2021_10K"}]}) is None


def test_grades_are_also_reported_without_screened_questions():
    from eval.apply_grades import grade

    def row(qid, answerable, status, kind="fact"):
        return {"question_id": qid, "type": kind, "answerable": answerable, "status": status, "auto_correct": None}
    answers = {"config": "c", "git_sha": "x", "testset_sha256": "y", "per_question": [
        row("q1", True, "answered"), row("q2", True, "answered"), row("q3", True, "abstained"),
        row("u1", False, "abstained", "unanswerable")]}
    grades = {"q1": {"correct": True}, "q2": {"correct": False}}
    plain = grade(answers, grades)
    assert plain["metrics"]["wrong_answer_rate"] == 0.25 and plain["metrics_without_screened"] is None
    split = grade(answers, grades, frozenset({"q2"}))
    assert split["metrics"]["wrong_answer_rate"] == 0.25                      # the headline figure does not move
    assert split["screened_out"] == ["q2"] and split["metrics_without_screened"]["wrong_answer_rate"] == 0.0
    assert split["fact_without_screened"] == {"n": 2, "correct": 1}
