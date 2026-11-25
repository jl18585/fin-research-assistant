"""Model client retry behaviour and the pipeline's parsing helpers (no network, no database)."""

import json

import pytest

from app.llm.client import AnthropicClient, LLMError, LLMResponse
from app.orchestration.fixed_pipeline import _chunk_id, _normalise, format_chunk, parse_model_json
from app.retrieval.embedder import BGE_QUERY_PREFIX, HashingEmbedder
from app.retrieval.keyword import Hit
from app.validation.abstain import Requested, check_coverage
from app.validation.schema import ChunkRecord


def _ok(text="hello", thinking=True):
    blocks = ([{"type": "thinking", "thinking": "", "signature": "x"}] if thinking else []) + [
        {"type": "text", "text": text}]
    body = {"model": "claude-haiku-5-5", "content": blocks, "stop_reason": "end_turn",
            "usage": {"input_tokens": 1200, "output_tokens": 300}}
    return 200, {}, json.dumps(body).encode()


class _Transport:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, url, headers, body, timeout):
        self.requests.append((url, headers, json.loads(body)))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _client(replies, **kw):
    t = _Transport(replies)
    sleeps = []
    return AnthropicClient(api_key="test-key", transport=t, sleep=sleeps.append, **kw), t, sleeps


def test_reads_text_blocks_not_the_first_block_and_prices_the_call():
    c, t, _ = _client([_ok("the answer")])
    r = c.complete("sys", "user")
    assert r.text == "the answer" and r.tokens_in == 1200 and r.tokens_out == 300
    assert r.cost_usd == pytest.approx((1200 * 0.10 + 300 * 0.50) / 1e6)
    _, headers, body = t.requests[0]
    assert headers["x-api-key"] == "test-key" and headers["anthropic-version"] == "2023-06-01"
    assert body["model"] == "claude-haiku-5-5" and body["system"] == "sys"
    # Haiku 5.5 rejects non-default sampling parameters: none may be sent
    assert not {"temperature", "top_p", "top_k"} & set(body)


def test_retries_rate_limit_server_error_and_timeout_then_succeeds():
    c, t, sleeps = _client([(429, {"retry-after": "3"}, b""), (503, {}, b""), TimeoutError("slow"), _ok()])
    r = c.complete("s", "u")
    assert r.attempts == 4 and len(t.requests) == 4
    assert sleeps[0] == 3.0 and len(sleeps) == 3


def test_gives_up_after_max_attempts_with_the_failure_kind():
    c, _, _ = _client([(529, {}, b"")] * 3, max_attempts=3)
    with pytest.raises(LLMError) as e:
        c.complete("s", "u")
    assert e.value.kind == "rate_limit" and e.value.attempts == 3


def test_client_errors_are_not_retried():
    c, t, sleeps = _client([(400, {}, b'{"error":{"message":"temperature must be 1"}}'), _ok()])
    with pytest.raises(LLMError) as e:
        c.complete("s", "u")
    assert e.value.kind == "client" and "temperature" in str(e.value)
    assert len(t.requests) == 1 and sleeps == []


def test_malformed_success_body_is_an_error_not_an_empty_answer():
    c, _, _ = _client([(200, {}, b'{"content": "oops"}')])
    with pytest.raises(LLMError) as e:
        c.complete("s", "u")
    assert e.value.kind == "bad_response"


def test_missing_key_is_reported(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError):
        AnthropicClient()


def test_unknown_model_has_no_price():
    assert LLMResponse("x", "some-other-model", 10, 10, 1).cost_usd is None


@pytest.mark.parametrize("text", [
    '{"status": "answered", "answer": "a"}',
    '```json\n{"status": "answered", "answer": "a"}\n```',
    'Here is the result:\n{"status": "answered", "answer": "a"}\nHope this helps.',
    'note {not json} then {"status": "answered", "answer": "a"}',
])
def test_parse_model_json_tolerates_wrapping(text):
    assert parse_model_json(text) == {"status": "answered", "answer": "a"}


def test_parse_model_json_handles_braces_inside_strings_and_rejects_garbage():
    assert parse_model_json('x {"answer": "set {a} and \\"b\\"", "status": "answered"} y')["answer"] == 'set {a} and "b"'
    assert parse_model_json("no json here") is None
    assert parse_model_json("[1, 2, 3]") is None
    assert parse_model_json('{"status": "answered"') is None


def test_normalise_coerces_ids_and_nulls_only():
    out = _normalise({"status": "answered", "answer": None, "calculations": None,
                      "claims": [{"text": "t", "citations": 12, "quote": None}]})
    assert out["claims"][0]["citations"] == ["12"] and out["claims"][0]["quote"] == ""
    assert out["answer"] == "" and out["calculations"] == []


def test_chunk_format_carries_unit_and_marks_inherited_units():
    h = Hit(7, 0.5, "BA_2022_10K", "BA", 'The "Boeing" Company', 2022, "FY", "10-K", "2022-12-31",
            "Item 8. Financial Statements", 78, 78, "table", "| a | 1 |",
            {"unit": "millions", "unit_source": "section_default"})
    s = format_chunk(h)
    assert s.startswith('<chunk id="7" ') and 'unit="millions"' in s and 'unit_inherited="yes"' in s
    assert "company=\"The 'Boeing' Company\"" in s and 'pages="78"' in s


def test_hashing_embedder_is_deterministic_and_normalised():
    e = HashingEmbedder()
    a, b = e.embed_query("total revenues 2022"), e.embed_passages(["total revenues 2022"])[0]
    assert a == b and len(a) == 384 and abs(sum(x * x for x in a) - 1) < 1e-9
    assert BGE_QUERY_PREFIX.endswith(": ")


def _chunk(fy, text):
    return ChunkRecord(chunk_id="c", text=text, ticker="BA", company="Boeing", fiscal_year=fy)


def test_coverage_accepts_next_year_outlook_but_not_further_ahead():
    outlook = _chunk(2022, "We expect to increase 737 production rates in 2023.")
    assert check_coverage(Requested(("BA",), (2023,)), [outlook]).ok
    assert not check_coverage(Requested(("BA",), (2024,)), [_chunk(2022, "deliveries through 2024")]).ok
    assert not check_coverage(Requested(("BA",), (2023,)), [_chunk(2022, "Revenue was $66,608 in 2022.")]).ok


def test_key_is_cleaned_of_pasted_whitespace_and_quotes():
    t = _Transport([_ok()])
    c = AnthropicClient(api_key='  "sk-ant-test"\n', transport=t, sleep=lambda s: None)
    c.complete("s", "u")
    assert t.requests[0][1]["x-api-key"] == "sk-ant-test"


@pytest.mark.parametrize("written,expected", [
    (35, "35"), ("35", "35"), ("chunk 35", "35"), ("chunk-800", "800"), ("Chunk_12", "12"), ("[7]", "7"),
    ("#7", "7"), ("id=42", "42"), (' "9" ', "9"),
    ('<chunk id="282"', "282"),
    ('<chunk id="949" company="The Boeing Company" ticker="BA" fiscal_year="2022" pages="78" type="table">', "949"),
    ('<chunk company="X" fiscal_year="2022">', '<chunk company="X" fiscal_year="2022">'),     # no id: not guessed from the year
    # not a wrapped number: left alone, so the lookup fails instead of guessing
    ("35 and 36", "35 and 36"), ("AMD_2022_10K p56", "AMD_2022_10K p56"), ("chunk", "chunk"), ("3.5", "3.5"),
])
def test_chunk_id_forms_seen_in_real_model_output(written, expected):
    assert _chunk_id(written) == expected


def test_prompt_versions_are_frozen_text_and_v02_lists_valid_ids():
    from app.orchestration.fixed_pipeline import PROMPTS, build_user_message
    assert set(PROMPTS) == {"v0.1", "v0.2", "v0.3", "v0.4", "v0.5"} and PROMPTS["v0.1"] != PROMPTS["v0.2"]
    assert '"citations": ["812"]' in PROMPTS["v0.2"] and "plain yes or no" in PROMPTS["v0.2"]
    h = Hit(7, 0.5, "D", "T", "Co", 2022, "FY", "10-K", None, "", 1, 1, "text", "body", {})
    assert "Valid chunk ids" not in build_user_message("q?", [h], "v0.1")
    assert build_user_message("q?", [h, h], "v0.2").endswith("Valid chunk ids: 7, 7")


def test_embedding_cache_round_trip(tmp_path):
    from app.retrieval.vector import EmbeddingCache
    path = tmp_path / "sub" / "vectors.npz"
    c = EmbeddingCache(path)
    assert c.get("m", "hello") is None
    c.put("m", "hello", [0.5, -0.25, 1.0])
    c.save()
    again = EmbeddingCache(path)
    assert again.get("m", "hello") == [0.5, -0.25, 1.0]
    assert again.get("other-model", "hello") is None and again.get("m", "hello ") is None
    assert (again.hits, again.misses) == (1, 2)


def test_coverage_accepts_a_later_year_when_the_question_names_the_report_year_too():
    from app.validation.abstain import Requested, check_coverage
    from app.validation.schema import ChunkRecord

    table = ChunkRecord(chunk_id="t", chunk_type="table", ticker="VZ", fiscal_year=2021,
                        text="Expected benefit payments\n| 2023 | 1,300 | 900 |\n| 2024 | 1,097 | 862 |")
    # "as of FY2021, how much did it expect to pay in 2024?": the FY2021 table is the evidence
    assert check_coverage(Requested(("VZ",), (2021, 2024)), [table]).ok
    # the same table is no evidence for a question that only asks about 2024
    assert check_coverage(Requested(("VZ",), (2024,)), [table]).missing_periods == [("VZ", 2024)]
    # and an anchor year does not make an unmentioned year covered
    assert check_coverage(Requested(("VZ",), (2021, 2027)), [table]).missing_periods == [("VZ", 2027)]


def test_query_expander_parses_caches_and_survives_bad_replies():
    from app.llm.client import LLMError, ScriptedClient
    from app.retrieval.expand import QueryExpander, parse_queries

    assert parse_queries('Here you go: {"queries": ["a  b", "", 7, "c", "d", "e"]}') == ["a b", "c", "d"]
    assert parse_queries("no json") == [] and parse_queries('{"queries": "x"}') == [] and parse_queries("{broken") == []
    llm = ScriptedClient(['{"queries": ["retention attrition", "selected statistics table", "Retention was X%."]}',
                          "not json", LLMError("server", "boom")])
    x = QueryExpander(llm)
    assert x("Did it keep its customers?") == ["retention attrition", "selected statistics table", "Retention was X%."]
    assert x("Did it keep its customers?") and x.calls == 1 and x.failures == 0          # cached
    assert x("second question") == [] and x("third question") == [] and x.failures == 2
    assert "Do not answer" in llm.calls[0][0] and llm.calls[0][1] == "Did it keep its customers?"


def test_calculation_results_are_displayed_the_way_a_filing_prints_them():
    from app.orchestration.calc_stage import results_message, run_plan

    def inp(name, value, unit="USD millions"):
        return {"name": name, "value": value, "unit": unit, "chunk_id": "7"}
    done, errors = run_plan([
        {"id": "margin", "label": "operating margin", "expression": "op / rev", "inputs": [inp("op", "6,098"), inp("rev", "17,606")], "unit": "percent"},
        {"id": "ebitda", "expression": "op + da - capex", "inputs": [inp("op", "11,512"), inp("da", "2,763"), inp("capex", "5,207")], "unit": "USD millions"},
        {"id": "quick", "expression": "(cash + recv) / liab", "inputs": [inp("cash", "4,258"), inp("recv", "4,947"), inp("liab", "9,523")], "unit": "ratio"},
        {"id": "pp", "expression": "a / b - c / d", "inputs": [inp("a", "6,098"), inp("b", "17,606"), inp("c", "5,802"), inp("d", "15,785")], "unit": "percent"},
        {"id": "neg", "expression": "a - b", "inputs": [inp("a", "150,639"), inp("b", "150,868")], "unit": "USD millions"},
    ])
    assert not errors
    assert [c.display for c in done] == ["34.64%", "$9,068 million", "0.9666", "-2.12%", "-$229 million"]
    text = results_message(done)
    assert "margin, operating margin = 34.64%" in text and "(chunk 7)" in text
    done, errors = run_plan([{"id": "x", "expression": "a / b", "inputs": [inp("a", "5"), inp("b", "0")]},
                             {"id": "y", "expression": "a + ", "inputs": [inp("a", "5")]},
                             {"id": "z", "expression": "a + 1", "inputs": [{"name": "a", "value": "5"}]}])
    assert not done and len(errors) == 3 and errors[2].startswith("z:")
    assert run_plan([]) == ([], ["no calculation was given"])


def test_manual_rescaling_is_rejected_when_inputs_carry_their_scale():
    from app.orchestration.calc_stage import run_plan

    def inp(name, value, unit):
        return {"name": name, "value": value, "unit": unit, "chunk_id": "7"}
    mixed = [inp("lease", "149", "USD millions"), inp("debt", "385373", "USD thousands")]
    done, errors = run_plan([{"id": "c1", "expression": "lease / (debt / 1000)", "inputs": mixed, "unit": "percent"}])
    assert not done and "do not multiply or divide by 1000" in errors[0]
    done, errors = run_plan([{"id": "c1", "expression": "lease / debt", "inputs": mixed, "unit": "percent"}])
    assert not errors and done[0].display == "38.66%"
    # the scale written in the value and again in the unit is accepted when the two agree
    done, errors = run_plan([{"id": "c1", "expression": "a / b", "inputs": [inp("a", "118.4", "USD millions"), inp("b", "$50 million", "USD millions")]}])
    assert not errors and done[0].display == "2.37"
    done, errors = run_plan([{"id": "c1", "expression": "a / b", "inputs": [inp("a", "118.4", "USD millions"), inp("b", "$50 million", "USD thousands")]}])
    assert not done and "scale given twice" in errors[0]
    # a literal 1000 with plain counts is arithmetic, not rescaling
    done, errors = run_plan([{"id": "c1", "expression": "cost / cars * 1000", "inputs": [inp("cost", "75", "USD"), inp("cars", "165", "")]}])
    assert not errors and len(done) == 1


def test_numeric_grading_accepts_one_percent_or_equal_after_rounding():
    from eval.run_eval import numeric_answer_correct as ok
    assert ok("Adobe's net margin was 27.01% in fiscal 2022.", "27.01", "percent")
    assert ok("Revenue grew about 10% year over year.", "10.31", "percent")           # equal after rounding
    assert ok("Operating income fell by 65.4 percent.", "-65.35", "percent")           # magnitude; direction is reviewed
    assert not ok("Revenue grew 11%.", "10.31", "percent")
    assert ok("The margin declined by 1.74 percentage points.", "-1.74", "pp")
    assert ok("The ratio of liabilities to equity was 8.24.", "8.241", "ratio")
    assert not ok("Liabilities were $8.24 billion.", "8.241", "ratio")
    assert ok("Revenues increased by $8,543 million.", "8543", "USD millions")
    assert ok("Revenues increased by about $8.5 billion.", "8543", "USD millions")
    assert ok("Cash fell by 7,803 (in millions).", "-7803", "USD millions")
    assert not ok("Revenues increased by $8.9 billion, to $136,835 million.", "8543", "USD millions")
    assert not ok("Net income was 546 percent higher.", "-546", "USD millions")


def test_percent_traps_are_rejected_and_point_differences_are_labelled():
    from app.orchestration.calc_stage import results_message, run_plan

    def inp(name, value, unit="USD millions"):
        return {"name": name, "value": value, "unit": unit, "chunk_id": "7"}
    done, errors = run_plan([{"id": "c1", "expression": "100 * a / b", "inputs": [inp("a", "55,893"), inp("b", "66,608")], "unit": "percent"}])
    assert not done and "do not write 100" in errors[0]
    done, errors = run_plan([{"id": "c1", "expression": "total * (100 - p) / 100", "inputs": [inp("total", "700"), inp("p", "85", "percent")], "unit": "USD millions"}])
    assert not done and "do not write 100" in errors[0]
    done, errors = run_plan([
        {"id": "left", "expression": "total * (1 - p)", "inputs": [inp("total", "700"), inp("p", "85", "percent")], "unit": "USD millions"},
        {"id": "pts", "expression": "a - b", "inputs": [inp("a", "21.4%", "percent"), inp("b", "22.5%", "percent")], "unit": "percentage points"},
        {"id": "per100", "expression": "a / 100", "inputs": [inp("a", "4,200", "employees")], "unit": "employees"}])
    assert not errors and [c.display for c in done] == ["$105 million", "-1.1 percentage points", "42 employees"]
    assert done[1].unit == "percent"                       # what the validator recomputes with
    assert "you may instead reply once more" in results_message(done, may_recalculate=True)
    assert "you may instead reply once more" not in results_message(done)


def test_only_the_sentence_with_an_untraceable_number_is_removed():
    from app.validation.validator import _without_sentences
    text = ("No. At June 30, 2023 the quick ratio was 0.85, below 1.0, so liquid assets do not cover current "
            "liabilities. On this measure the profile is not healthy.")
    assert _without_sentences(text, ["1.0"]) == "No. On this measure the profile is not healthy."
    assert _without_sentences("Revenue was $12,500 million. It grew 9.5%.", ["9.5%"]) == "Revenue was $12,500 million."
    assert _without_sentences("It grew 9.5%.", ["9.5%"]) == ""
    assert _without_sentences("Stores numbered 1,000 and 2.15 per share.", ["1", "15"]) == "Stores numbered 1,000 and 2.15 per share."


def test_primary_statements_are_recognised_by_caption():
    from app.retrieval.statements import statement_kind as kind
    row = "\n|  | 2022 | 2021 |\n|---|---|---|\n| Revenue | 1 | 2 |"
    assert kind("Consolidated Statements of Operations" + row) == "income"
    assert kind("ADOBE INC.\nCONSOLIDATED STATEMENTS OF INCOME\n(In millions, except per share data)" + row) == "income"
    assert kind("New York, New York\nFebruary 23, 2023\nConsolidated Statements of Income" + row) == "income"
    assert kind("Condensed Consolidated Balance Sheets" + row) == "balance_sheet"
    assert kind("Consolidated Statements of Financial Position" + row) == "balance_sheet"
    assert kind("Consolidated Statement of Cash Flows (continued)\nFiscal years ended" + row) == "cash_flow"
    assert kind("Consolidated Statements of Income and Comprehensive Income" + row) == "income"   # a combined statement
    # not the statements themselves
    assert kind("Consolidated Statements of Comprehensive Income" + row) is None
    assert kind("Supplemental balance sheet information related to our operating leases is as follows:" + row) is None
    assert kind("Note 14 — Supplemental Financial Information\nBalance Sheet" + row) is None
    assert kind("Cost of Revenue" + row) is None
    assert kind("| Consolidated Balance Sheets | 2022 |\n|---|---|\n| Cash | 1 |") is None      # a cell, not a caption


def test_input_check_matches_reference_inputs_by_base_value():
    from eval.check_inputs import check
    questions = {"q1": {"gold_inputs": [{"name": "net_income", "value": "4756000000"}, {"name": "revenue", "value": "17606000000"}]},
                 "q2": {"gold_inputs": [{"name": "cash", "value": "3844000000"}]},
                 "q3": {"gold_inputs": [{"name": "eps", "value": "6.29"}]}}
    def calc(*pairs):
        return [{"inputs": [{"name": f"x{i}", "value": v, "unit": u, "chunk_id": "1"} for i, (v, u) in enumerate(pairs)]}]
    answers = {"per_question": [
        {"question_id": "q1", "status": "answered", "calculations": calc(("4,756", "USD millions"), ("17.606", "USD billions"))},
        {"question_id": "q2", "status": "answered", "calculations": calc(("3,844", "USD thousands"))},      # wrong scale
        {"question_id": "q3", "status": "abstained", "calculations": []},
        {"question_id": "other", "status": "answered", "calculations": calc(("1", "USD"))}]}
    res = check(answers, questions)
    assert (res["matched"], res["total"], res["questions"], res["questions_all_inputs_right"]) == (2, 3, 2, 1)
    assert res["without_calculation"] == [{"question_id": "q3", "status": "abstained"}]
    assert res["per_question"][1]["missing"] == ["cash"]


def test_prompt_v05_is_v04_with_four_amendments():
    from app.orchestration.fixed_pipeline import PROMPTS, _amended
    v4, v5 = PROMPTS["v0.4"], PROMPTS["v0.5"]
    assert len(v5) > len(v4) and v5[:200] == v4[:200]
    for phrase in ('no "proxy"', "name the premise that is not found", "(and only when)", "fastest growth: give both"):
        assert phrase in v5 and phrase not in v4
    import pytest
    with pytest.raises(ValueError):
        _amended(v4, [("text that is not in the prompt", "x")])


# ---------------------------------------------------------------- defects found at V2 acceptance
def test_a_number_of_years_given_as_an_input_becomes_a_constant():
    from app.orchestration.calc_stage import run_plan
    done, errors = run_plan([{"id": "c1", "label": "CAGR", "expression": "(end / begin) ** (1 / years) - 1", "unit": "percent",
                              "inputs": [{"name": "end", "value": "86,392", "unit": "USD millions", "chunk_id": "4945"},
                                         {"name": "begin", "value": "70,372", "unit": "USD millions", "chunk_id": "4945"},
                                         {"name": "years", "value": "2", "unit": "years", "chunk_id": "4945"}]}])
    assert not errors and done[0].display == "10.8%"
    assert [i["name"] for i in done[0].inputs] == ["end", "begin"] and done[0].params == {"years": "2"}
    assert done[0].as_schema()["params"] == {"years": "2"}
    # a figure that happens to be small stays an input: only durations and counts are constants
    done, errors = run_plan([{"id": "c1", "expression": "a / b", "unit": "ratio",
                              "inputs": [{"name": "a", "value": "6.29", "unit": "USD", "chunk_id": "1"},
                                         {"name": "b", "value": "2", "unit": "USD", "chunk_id": "1"}]}])
    assert not errors and len(done[0].inputs) == 2 and done[0].params == {}


def test_keys_outside_the_answer_format_are_dropped():
    from app.orchestration.fixed_pipeline import _normalise
    out = _normalise({"status": "answered", "answer": "x", "claims_note": "see above", "confidence": 0.9,
                      "claims": [{"text": "t", "citations": 812, "quote": "q", "source": "10-K"}], "abstain_reason": None})
    assert set(out) == {"status", "answer", "claims", "calculations", "abstain_reason"}
    assert out["claims"] == [{"text": "t", "citations": ["812"], "quote": "q"}]


def test_a_coarse_rescaled_number_needs_a_claim_not_just_any_table_cell():
    from app.tools.numparse import extract_numbers
    from app.validation import numbers as num

    def n(text):
        return extract_numbers(text)[0]
    assert [num.significant_digits(n(t)) for t in ("$12 billion", "$120 billion", "$4.6 billion", "$37.8 billion", "$0.9 billion")] == [2, 2, 2, 3, 1]
    cell = num.source_numbers("(in millions)\n| Operating Profit | 11,512 | 11,162 |", is_table=True)
    assert num.supported_by_numbers(n("$12 billion"), cell)                                      # as a claim about that row
    assert not num.supported_by_numbers(n("$12 billion"), cell, allow_coarse_rescale=False)      # in the summary
    assert num.supported_by_numbers(n("$11.5 billion"), cell, allow_coarse_rescale=False)        # three digits
    assert num.supported_by_numbers(n("$11,512 million"), cell, allow_coarse_rescale=False)      # same scale
    prose = num.source_numbers("Adobe agreed to pay approximately $20 billion.", is_table=False)
    assert num.supported_by_numbers(n("$20 billion"), prose, allow_coarse_rescale=False)         # not rescaled


# ---------------------------------------------------------------- prompt caching
def _cached_client(usage):
    import json as _json
    from app.llm.client import AnthropicClient
    sent = []

    def transport(url, headers, body, timeout):
        sent.append(_json.loads(body))
        return 200, {}, _json.dumps({"content": [{"type": "text", "text": "ok"}], "model": "claude-haiku-5-5",
                                     "usage": usage, "stop_reason": "end_turn"}).encode()
    return AnthropicClient(api_key="k", transport=transport, cache=True), sent


def test_cached_prefixes_are_marked_and_priced():
    llm, sent = _cached_client({"input_tokens": 300, "cache_creation_input_tokens": 20000, "cache_read_input_tokens": 2000,
                                "output_tokens": 500})
    r = llm.complete("SYSTEM", ["EXCERPTS", "\n\nQuestion: q"], max_tokens=10)
    body = sent[0]
    assert body["system"] == [{"type": "text", "text": "SYSTEM", "cache_control": {"type": "ephemeral"}}]
    content = body["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "EXCERPTS", "cache_control": {"type": "ephemeral"}}
    assert content[1] == {"type": "text", "text": "\n\nQuestion: q"}             # the last part is never a prefix
    assert (r.tokens_in, r.cache_write_tokens, r.cache_read_tokens) == (22300, 20000, 2000)
    # 300 plain + 20,000 written at 1.25x + 2,000 read at 0.1x, at $0.10 per million; 500 out at $0.50
    assert abs(r.cost_usd - (300 * 0.10 + 20000 * 0.125 + 2000 * 0.01 + 500 * 0.50) / 1e6) < 1e-12
    # a transcript of many parts: the three latest prefixes carry a breakpoint (four with the system prompt)
    llm.complete("SYSTEM", ["a", "b", "c", "d", "e", "f"])
    marks = ["cache_control" in b for b in sent[1]["messages"][0]["content"]]
    assert marks == [False, False, True, True, True, False]
    # a plain string is one part: nothing but the system prompt is marked
    llm.complete("SYSTEM", "just text")
    assert sent[2]["messages"][0]["content"] == [{"type": "text", "text": "just text"}]


def test_without_caching_the_request_is_unchanged():
    import json as _json
    from app.llm.client import AnthropicClient
    sent = []

    def transport(url, headers, body, timeout):
        sent.append(_json.loads(body))
        return 200, {}, _json.dumps({"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 10, "output_tokens": 2}}).encode()
    r = AnthropicClient(api_key="k", transport=transport).complete("SYSTEM", ["EXCERPTS", " tail"])
    assert sent[0]["system"] == "SYSTEM" and sent[0]["messages"][0]["content"] == "EXCERPTS tail"
    assert (r.tokens_in, r.cache_write_tokens, r.cache_read_tokens) == (10, 0, 0)


def test_a_percentage_written_as_a_plain_ratio_is_the_same_number():
    from eval.run_eval import numeric_answer_correct as ok
    assert ok("Boeing's total liabilities to total assets was 1.12, against 0.6821 for 3M.", "111.56", "percent")
    assert ok("Boeing's total liabilities to total assets was 1.12, against 0.6821 for 3M.", "68.21", "percent")
    assert not ok("The ratio was 1.3.", "111.56", "percent") and not ok("It paid $1.12 per share.", "111.56", "percent")
    assert not ok("Revenue was 1 times.", "111.56", "percent")


def test_coverage_checks_each_company_for_its_own_years():
    # found at V3 acceptance (v3-m17): "AMD (2022), Best Buy (fiscal 2023) and Boeing (2022)" was checked
    # as every company in every year, and a right answer was withheld for lack of "BA FY2023"
    from app.retrieval.filters import Company, parse_query

    def chunk(ticker, fy, text):
        return ChunkRecord(chunk_id=f"{ticker}{fy}", text=text, ticker=ticker, company=ticker, fiscal_year=fy)
    chunks = [chunk("AMD", 2022, "Net revenue | $23,601 | $16,434"), chunk("BBY", 2023, "Revenue | $46,298 | $51,761"),
              chunk("BA", 2022, "Total revenues | $66,608 | $62,286")]
    companies = [Company("AMD", "AMD"), Company("BBY", "Best Buy"), Company("BA", "Boeing")]
    parsed = parse_query("Among AMD (2022), Best Buy (fiscal 2023) and Boeing (2022), which grew fastest?", companies)
    assert check_coverage(Requested.from_parsed(parsed), chunks).ok
    # without the pairing every company is asked for every year, as before
    crossed = check_coverage(Requested(("AMD", "BBY", "BA"), (2022, 2023)), chunks)
    assert ("BA", 2023) in crossed.missing_periods
    # a company's own year still has to be covered
    assert check_coverage(Requested.from_parsed(parsed), chunks[:2] + [chunk("BA", 2020, "Total revenues | $58,158")]
                          ).missing_periods == [("BA", 2022)]
