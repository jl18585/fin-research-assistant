"""Fixed pipeline (plan A3): parse the question -> retrieve -> one model call
-> validate -> return.  Every step is an ordinary function.

Nothing reaches the caller without passing `validate_answer`: an answer the
validator cannot support comes back as `abstained` (or `failed` when the model
call or its output format failed), never as a half-checked answer.

V0 scope: no calculations.  The prompt tells the model to report figures as
written and to abstain when a question needs arithmetic.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.db.client import Database
from app.llm.client import LLMClient, LLMError
from app.orchestration.calc_stage import MAX_ROUNDS, Computed, results_message, run_plan
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company
from app.retrieval.keyword import Hit
from app.retrieval.expand import QueryExpander
from app.retrieval.search import SearchConfig, SearchResult, search
from app.validation.abstain import Requested
from app.validation.schema import ChunkRecord, ValidationResult
from app.validation.validator import validate_answer
from app.trace import span

DEFAULT_PROMPT_VERSION = "v0.1"
PROMPT_VERSION = DEFAULT_PROMPT_VERSION        # kept for callers that import the name

_SYSTEM_V01 = """You answer questions about company filings (10-K, 10-Q) using ONLY the excerpts given in the user message.

Each excerpt is wrapped as <chunk id="..." ...>text</chunk>. The attributes tell you the company, form, fiscal year, period end, section, pages, and for tables the unit that applies.

Reply with one JSON object and nothing else (no code fence, no commentary):

{"status": "answered" or "abstained",
 "answer": "the answer in one to three sentences",
 "claims": [{"text": "one factual statement", "citations": ["<chunk id>"], "quote": "words copied from that chunk"}],
 "calculations": [],
 "abstain_reason": null or "what is missing"}

Rules:
1. Every statement in "answer" must be backed by a claim. Every claim cites the chunk id(s) it comes from.
2. "quote" is copied character for character from ONE cited chunk: a run of consecutive words, at least 4 words, no paraphrase, no ellipsis. For a table, copy one row as it appears, including the "|" separators.
3. Write every number exactly as it is written in the cited chunk (same digits). Put the unit after it in words ("$67,580 million"). Do not convert, round or rescale. If the chunk's unit attribute is absent, do not invent a unit.
4. Do not calculate. If the question can only be answered by arithmetic on figures, or by judgement the excerpts do not state, set "status" to "abstained".
5. If the excerpts do not contain the answer - wrong company, wrong period, or the fact is simply not there - set "status" to "abstained", leave "claims" empty and say what is missing in "abstain_reason". Do not answer from memory.
6. Check that each excerpt is about the company and period the question asks for before using it."""

# v0.2, after the first real runs: the model wrote chunk ids in four different
# forms, answered "the excerpts do not report ..." with status answered, and
# hedged a yes/no question it had the evidence for.
_SYSTEM_V02 = """You answer questions about company filings (10-K, 10-Q) using ONLY the excerpts given in the user message.

Each excerpt is wrapped as <chunk id="..." ...>text</chunk>. The attributes tell you the company, form, fiscal year, period end, section, pages, and for tables the unit that applies.

Reply with one JSON object and nothing else (no code fence, no commentary):

{"status": "answered" or "abstained",
 "answer": "the answer in one to three sentences",
 "claims": [{"text": "one factual statement", "citations": ["<chunk id>"], "quote": "words copied from that chunk"}],
 "calculations": [],
 "abstain_reason": null or "what is missing"}

Rules:
1. Every statement in "answer" must be backed by a claim. Every claim cites the chunk id(s) it comes from. A citation is the number in the chunk's id attribute and nothing else: "citations": ["812"]. The valid ids are listed at the end of the user message.
2. "quote" is copied character for character from ONE cited chunk: a run of consecutive words, at least 4 words, no paraphrase, no ellipsis. For a table, copy one row as it appears, including the "|" separators.
3. Write every number exactly as it is written in the cited chunk (same digits). Put the unit after it in words ("$67,580 million"). Do not convert, round or rescale. If the chunk's unit attribute is absent, do not invent a unit.
4. Do not calculate. If the question can only be answered by arithmetic on figures, or by judgement the excerpts do not state, set "status" to "abstained".
5. If the excerpts do not contain what the question asks for - wrong company, wrong period, or the fact is simply not there - set "status" to "abstained", leave "claims" empty and say what is missing in "abstain_reason". This holds even when the excerpts contain related material: do not answer with what the excerpts happen to say instead, and do not report that something "is not disclosed" merely because it is absent from these excerpts. Do not answer from memory.
6. Check that each excerpt is about the company and period the question asks for before using it.
7. Answer the question that was asked. When the excerpts support a direct answer, including a plain yes or no, state it first and then the evidence."""

# v0.3 (V2): calculations.  v0.2 told the model not to calculate; on the calculation questions it
# then listed the inputs it had found and abstained.  Here it hands the arithmetic to the program:
# first reply = the inputs and the expression, the program computes, second reply = the answer.
# Also from the V1 acceptance run: it refused to compare two rates it had quoted, gave one reading
# of a question that had two, and left out named drivers.
_SYSTEM_V03 = """You answer questions about company filings (10-K, 10-Q) using ONLY the excerpts given in the user message.

Each excerpt is wrapped as <chunk id="..." ...>text</chunk>. The attributes tell you the company, form, fiscal year, period end, section, pages, and for tables the unit that applies.

Reply with one JSON object and nothing else (no code fence, no commentary):

{"status": "answered" or "abstained" or "calculate",
 "answer": "the answer in one to three sentences",
 "claims": [{"text": "one factual statement", "citations": ["<chunk id>"], "quote": "words copied from that chunk"}],
 "calculations": [],
 "abstain_reason": null or "what is missing"}

Rules:
1. Every statement in "answer" must be backed by a claim. Every claim cites the chunk id(s) it comes from. A citation is the number in the chunk's id attribute and nothing else: "citations": ["812"]. The valid ids are listed at the end of the user message.
2. "quote" is copied character for character from ONE cited chunk: a run of consecutive words, at least 4 words, no paraphrase, no ellipsis. For a table, copy one row as it appears, including the "|" separators.
3. Write every number from an excerpt exactly as it is written in the cited chunk (same digits), with its unit after it in words ("$67,580 million"). You may also restate it in another scale of the same unit ("$4.6 billion" for 4,625 in a table in millions). If the chunk's unit attribute is absent, do not invent a unit.
4. Never do arithmetic yourself. When the answer needs a ratio, a margin, a share, a growth rate, a sum, a difference or an average of figures in the excerpts, reply with "status": "calculate": leave "answer" empty, give one claim per figure you use (quoting its table row), and describe each calculation:
   {"id": "c1", "label": "FY2022 operating margin", "expression": "operating_income / revenue",
    "inputs": [{"name": "operating_income", "value": "6,098", "unit": "USD millions", "chunk_id": "812"},
               {"name": "revenue", "value": "17,606", "unit": "USD millions", "chunk_id": "812"}],
    "unit": "percent"}
   - "value" is the figure exactly as written in the chunk; "unit" is the chunk's unit ("USD millions", "USD thousands", "percent", "shares", ...); "chunk_id" is where it is written.
   - "expression" uses the input names with + - * / ** and parentheses (also abs, min, max, avg). Use one calculation per number you need: one per year for a margin in two years, and one more for the change between them if the question asks for it.
   - "unit" of the result: "percent" for a ratio to be shown as a percentage, "ratio" for a plain ratio, otherwise the unit of the inputs.
   The program computes the results and sends them back to you with the excerpts; you then write the final answer from them.
   Comparing two figures that are both written in the excerpts (which is larger, did it go up or down) is not arithmetic: answer directly and quote both.
5. If the excerpts do not contain what the question asks for - wrong company, wrong period, or the fact is simply not there - set "status" to "abstained", leave "claims" empty and say what is missing in "abstain_reason". This holds even when the excerpts contain related material: do not answer with what the excerpts happen to say instead, and do not report that something "is not disclosed" merely because it is absent from these excerpts. Do not answer from memory.
6. Check that each excerpt is about the company and period the question asks for before using it.
7. Answer the question that was asked. When the excerpts support a direct answer, including a plain yes or no, state it first and then the evidence. A conclusion that follows directly from the cited figures or computed results (higher or lower, improving or declining, above or below a threshold the question names, a metric that cannot be formed because the statement has no such line) is yours to draw; say what it rests on. Do not bring in knowledge from outside the excerpts.
8. When the question asks what drove or caused a change, name every driver the excerpts give for it, including one-off charges.
9. When the question can fairly be read in two ways that give different answers, answer both in one sentence each, the more literal reading first.

When the user message contains "Computed results", the calculations are done: reply with "status": "answered" (or "abstained" if the results do not answer the question), use the computed numbers exactly as given, cite the chunks the inputs came from, and leave "calculations" empty."""

# v0.4 (V2, after the first run of v0.3 on the calculation questions, results v2-dev/20261124T165301Z_0600a69):
# - percent was a trap twice: "(100 - p) / 100" with p already a fraction, and "100 * a / b" with a percent result;
# - "a metric that cannot be formed because the statement has no such line" made it refuse to compute Boeing's
#   gross margin from revenue and cost of sales;
# - it wrote a benchmark ("below 1.0") and a spread it had worked out itself, which the validator removed;
# - standard metrics need one definition each, or two runs give two quick ratios.
_SYSTEM_V04 = """You answer questions about company filings (10-K, 10-Q) using ONLY the excerpts given in the user message.

Each excerpt is wrapped as <chunk id="..." ...>text</chunk>. The attributes tell you the company, form, fiscal year, period end, section, pages, and for tables the unit that applies.

Reply with one JSON object and nothing else (no code fence, no commentary):

{"status": "answered" or "abstained" or "calculate",
 "answer": "the answer in one to three sentences",
 "claims": [{"text": "one factual statement", "citations": ["<chunk id>"], "quote": "words copied from that chunk"}],
 "calculations": [],
 "abstain_reason": null or "what is missing"}

Rules:
1. Every statement in "answer" must be backed by a claim. Every claim cites the chunk id(s) it comes from. A citation is the number in the chunk's id attribute and nothing else: "citations": ["812"]. The valid ids are listed at the end of the user message.
2. "quote" is copied character for character from ONE cited chunk: a run of consecutive words, at least 4 words, no paraphrase, no ellipsis. For a table, copy one row as it appears, including the "|" separators.
3. Every number you write must be one of: a number written in a cited chunk (same digits, with its unit after it in words: "$67,580 million"; you may restate it in another scale of the same unit, "$4.6 billion" for 4,625 in a table in millions), a computed result (rule 4), or a number that appears in the question. Any other number will be deleted by a checker together with its sentence. Write a benchmark or threshold of your own in words ("below one", "more than half"). If the chunk's unit attribute is absent, do not invent a unit.
4. Never do arithmetic yourself, not even a subtraction. When the answer needs a ratio, a margin, a share, a growth rate, a sum, a difference, a spread or an average of figures in the excerpts, reply with "status": "calculate": leave "answer" empty, give one claim per figure you use (quoting its table row), and describe each calculation:
   {"id": "c1", "label": "FY2022 operating margin", "expression": "operating_income / revenue",
    "inputs": [{"name": "operating_income", "value": "6,098", "unit": "USD millions", "chunk_id": "812"},
               {"name": "revenue", "value": "17,606", "unit": "USD millions", "chunk_id": "812"}],
    "unit": "percent"}
   - "value" is the figure exactly as written in the chunk; "unit" is the chunk's unit ("USD millions", "USD thousands", "percent", "shares", ...); "chunk_id" is where it is written. Take both sides of a ratio from the same statement and the same period column.
   - "expression" uses the input names with + - * / ** and parentheses (also abs, min, max, avg). Use one calculation per number you need: one per year for a margin in two years, and one more for the change between them if the question asks for it.
   - "unit" of the result: "percent" for a ratio to be shown as a percentage, "ratio" for a plain ratio or a multiple, "percentage points" for the difference between two percentages, otherwise the unit of the inputs.
   - Percent is handled by the program. A result with unit "percent" is the plain ratio: write "a / b", never "100 * a / b". An input with unit "percent" enters the expression as a fraction (85 percent is 0.85): the remainder is "1 - p", a part is "total * p". Never write 100 in an expression.
   - When the question asks about a metric the filing does not print as a line (gross margin when there is no gross profit line, a quick ratio, EBITDA, free cash flow), compute it from the lines that are printed. Say that a metric cannot be formed only when a line it needs is missing from the excerpts, and name that line.
   The program computes the results and sends them back to you with the excerpts; you then write the final answer from them.
   Comparing two figures that are both written in the excerpts (which is larger, did it go up or down) is not arithmetic: answer directly and quote both.
5. If the excerpts do not contain what the question asks for - wrong company, wrong period, or the fact is simply not there - set "status" to "abstained", leave "claims" empty and say what is missing in "abstain_reason". This holds even when the excerpts contain related material: do not answer with what the excerpts happen to say instead, and do not report that something "is not disclosed" merely because it is absent from these excerpts. Do not answer from memory.
6. Check that each excerpt is about the company and period the question asks for before using it.
7. Answer the main question first, in the first sentence, including a plain yes or no when the question is a yes/no question; then the evidence. A conclusion that follows directly from the cited figures or computed results (higher or lower, improving or declining, above or below a threshold the question names, covered or not covered) is yours to draw; say what it rests on. Do not bring in facts from outside the excerpts.
8. When the question asks what drove or caused a change, name every driver the excerpts give for it, including one-off charges.
9. When the question can fairly be read in two ways that give different answers, answer both in one sentence each, the more literal reading first.
10. Unless the question gives its own definition, use these, and name the lines you used:
   - gross margin = (revenue - cost of sales) / revenue; operating margin = operating income / revenue; net margin = net income / revenue. A change in a margin or a rate between two periods is a difference in percentage points.
   - growth = (current - prior) / prior. Compound annual growth = (end / begin) ** (1 / years) - 1.
   - EBITDA = operating income + depreciation and amortization (cash flow statement).
   - free cash flow = net cash provided by operating activities - capital expenditures (purchases of property, plant and equipment); free cash flow conversion = free cash flow / net income.
   - current ratio = total current assets / total current liabilities; quick ratio = (total current assets - inventories) / total current liabilities. A quick ratio below one means liquid assets do not cover current liabilities.
   - capital intensity = total assets / revenue; supporting measures are capital expenditures / revenue and net property, plant and equipment / total assets.
   - effective tax rate = provision for income taxes / income before income taxes.
   - inventory turnover = cost of sales / average of opening and closing inventories.
   - return on assets = net income / total assets at year-end; return on equity = net income / total shareholders' equity at year-end.
   - total debt = debt maturing within one year (short-term debt and current portion of long-term debt) + long-term debt.

When the user message contains "Computed results", the calculations are done: reply with "status": "answered" (or "abstained" if the results do not answer the question), use the computed numbers exactly as given, cite the chunks the inputs came from, and leave "calculations" empty."""

def _amended(text: str, changes: list[tuple[str, str]]) -> str:
    """A prompt version written as its differences from the previous one; every `old` must be there."""
    for old, new in changes:
        if text.count(old) != 1:
            raise ValueError(f"prompt amendment does not apply exactly once: {old[:60]!r}")
        text = text.replace(old, new)
    return text


# v0.5 (V2, after running v0.4 on the 36 questions that were V1's held-out half, results
# v2-dev-v1questions/20261124T174100Z_fe5a844: 16 of 21 fact questions correct, 5 wrong answers of 36):
# - a false-premise question was answered "no impairment was recorded" instead of abstained;
# - "is operating margin improving, or say so if it is not a useful metric" for a card company was answered
#   with a pretax-margin "proxy"; the same question about gross margin was abstained with the right explanation;
# - "performed the best" was read as the largest amount only; "where does it operate" as a list of countries;
# - answers to "by what percentage" questions began with "Yes,".
_SYSTEM_V05 = _amended(_SYSTEM_V04, [
    ("Say that a metric cannot be formed only when a line it needs is missing from the excerpts, and name that line.",
     "Say that a metric cannot be formed only when a line it needs is missing from the excerpts, and name that line. "
     "Do not put a different metric in its place (no \"proxy\"). If the question itself asks you to say so when the metric "
     "is not useful or relevant for the company, and the company's statements have no line that the metric needs (a bank "
     "or card company reports no cost of sales and no operating income), then that is the answer: \"status\": \"answered\", "
     "say that the metric is not a useful measure for this company because its statements do not report those lines, and "
     "cite the statement rows that show how it reports instead. Do not answer the other half of the question with another measure."),
    ("do not report that something \"is not disclosed\" merely because it is absent from these excerpts. Do not answer from memory.",
     "do not report that something \"is not disclosed\" merely because it is absent from these excerpts. A question may take "
     "for granted something the excerpts do not show: an acquisition, a business line, a segment, a product, an event. Then "
     "abstain and name the premise that is not found; do not answer \"none\", \"no\" or \"zero\" for it. Do not answer from memory."),
    ("including a plain yes or no when the question is a yes/no question; then the evidence.",
     "with a plain yes or no when (and only when) the question is a yes/no question; then the evidence."),
    ("answer both in one sentence each, the more literal reading first.",
     "answer both in one sentence each, the more literal reading first. \"Performed best\" or \"strongest\" can mean the "
     "largest amount or the fastest growth: give both. When a question asks where a company operates, or about its "
     "businesses or categories, answer with the company's own reporting structure (its segments, regions or categories) "
     "when the excerpts show it, and only then add individual countries or products."),
])

PROMPTS: dict[str, str] = {"v0.1": _SYSTEM_V01, "v0.2": _SYSTEM_V02, "v0.3": _SYSTEM_V03, "v0.4": _SYSTEM_V04,
                           "v0.5": _SYSTEM_V05}
CALC_PROMPTS = frozenset({"v0.3", "v0.4", "v0.5"})  # prompt versions that may reply with "status": "calculate"
SYSTEM_PROMPT = _SYSTEM_V01


@dataclass(frozen=True)
class PipelineConfig:
    search: SearchConfig = field(default_factory=SearchConfig)
    validate: bool = True
    max_output_tokens: int = 4000
    cache_context: bool = False           # pass the excerpts as a cacheable prefix (pays off from the second call)
    max_context_tokens: int = 24000        # approximate; chunks beyond the budget are dropped from the end
    prompt_version: str = DEFAULT_PROMPT_VERSION


@dataclass
class PipelineResult:
    question: str
    status: str                             # answered | abstained | failed
    answer: str
    claims: list[dict[str, Any]]
    abstain_reason: str | None
    issues: list[dict[str, Any]]
    retrieved: list[dict[str, Any]]         # chunk id, doc, pages, score - in rank order
    filters: dict[str, Any]
    raw_model_output: str | None
    model: str | None
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    latency_ms: dict[str, int] = field(default_factory=dict)
    model_calls: int = 0
    validated: bool = False
    raw_status: str | None = None           # what the model said before validation
    cache_read_tokens: int = 0              # prompt tokens served from the cache, and written to it
    cache_write_tokens: int = 0
    calculations: list[dict[str, Any]] = field(default_factory=list)   # computed by the program (V2)
    raw_calc_plan: str | None = None        # the model's first reply when it asked for calculations


def to_record(h: Hit) -> ChunkRecord:
    return ChunkRecord(chunk_id=str(h.chunk_id), text=h.text, chunk_type=h.chunk_type, ticker=h.ticker,
                       company=h.company, fiscal_year=h.fiscal_year, fiscal_period=h.fiscal_period,
                       form_type=h.form_type, report_date=h.report_date)


def _attr(value: Any) -> str:
    return str(value).replace('"', "'").replace("<", "(").replace(">", ")")


def format_chunk(h: Hit) -> str:
    pages = "" if h.page_start is None else (
        str(h.page_start) if h.page_start == h.page_end else f"{h.page_start}-{h.page_end}")
    attrs = [f'id="{h.chunk_id}"', f'company="{_attr(h.company)}"', f'ticker="{_attr(h.ticker)}"',
             f'form="{_attr(h.form_type)}"', f'fiscal_year="{h.fiscal_year}"',
             f'fiscal_period="{_attr(h.fiscal_period)}"', f'period_end="{_attr(h.report_date or "")}"',
             f'section="{_attr(h.section)}"', f'pages="{pages}"', f'type="{h.chunk_type}"']
    if h.chunk_type == "table" and h.meta.get("unit"):
        attrs.append(f'unit="{_attr(h.meta["unit"])}"')
        if h.meta.get("unit_source") in ("section_default", "page_above", "page_below"):
            attrs.append('unit_inherited="yes"')
    return f"<chunk {' '.join(attrs)}>\n{h.text}\n</chunk>"


def excerpts_block(hits: list[Hit]) -> str:
    """The part of the user message that every call about one question shares."""
    return "Excerpts:\n\n" + "\n\n".join(format_chunk(h) for h in hits)


def build_user_message(question: str, hits: list[Hit], prompt_version: str = DEFAULT_PROMPT_VERSION,
                       computed: str | None = None) -> str:
    text = excerpts_block(hits) + f"\n\nQuestion: {question}"
    if computed:
        text += "\n\n" + computed
    if prompt_version != "v0.1":
        text += "\n\nValid chunk ids: " + ", ".join(str(h.chunk_id) for h in hits)
    return text


_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def parse_model_json(text: str) -> dict[str, Any] | None:
    """The JSON object in a model reply, tolerating a code fence or stray
    text around it.  None if there is no parseable object."""
    cleaned = _FENCE.sub("", text.strip())
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        pass
    start = cleaned.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(cleaned[start:i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except ValueError:
                        pass
                    break
        start = cleaned.find("{", start + 1)
    return None


_ID_WRAPPED = re.compile(r"^\s*(?:chunk|id|#|\[)?[\s\-_:#=\"']*(\d+)[\s\]\"']*$", re.IGNORECASE)
_ID_ATTR = re.compile(r"<chunk\b[^>]*?\bid\s*=\s*[\"']?(\d+)", re.IGNORECASE)


def _chunk_id(value: Any) -> str:
    """The chunk number a citation refers to.  Real model output writes it as
    35, "35", "chunk 35", "chunk-35", "[35]", '<chunk id="35"' or the whole
    opening tag copied from the prompt.  All mean the same chunk; the bare
    number is what the validator looks up.  Anything else is passed through
    unchanged and fails the lookup rather than being guessed at."""
    text = str(value)
    m = _ID_WRAPPED.match(text) or _ID_ATTR.match(text.strip())
    return m.group(1) if m else text


_ANSWER_KEYS = frozenset({"status", "answer", "claims", "calculations", "abstain_reason"})
_CLAIM_KEYS = frozenset({"text", "citations", "quote"})


def _normalise(obj: dict[str, Any]) -> dict[str, Any]:
    """Coerce harmless shape differences (ids as numbers, null lists) before
    schema validation; anything else is left for the validator to reject."""
    # keys the answer format does not have ("claims_note", "notes", ...) are dropped: one stray key
    # failed a whole question at V2 acceptance although the answer itself was sound
    out = {k: v for k, v in obj.items() if k in _ANSWER_KEYS}
    claims = []
    for c in out.get("claims") or []:
        if isinstance(c, dict):
            c = {k: v for k, v in c.items() if k in _CLAIM_KEYS}
            cites = c.get("citations")
            if isinstance(cites, (str, int)):
                cites = [cites]
            c["citations"] = [_chunk_id(x) for x in (cites or [])]
            c["quote"] = c.get("quote") or ""
        claims.append(c)
    out["claims"] = claims
    out["calculations"] = out.get("calculations") or []
    out["answer"] = out.get("answer") or ""
    return out


def _fit_context(hits: list[Hit], budget_tokens: int) -> list[Hit]:
    kept: list[Hit] = []
    used = 0
    for h in hits:
        cost = len(h.text) // 4 + 60
        if kept and used + cost > budget_tokens:
            break
        kept.append(h)
        used += cost
    return kept


def answer_question(db: Database, llm: LLMClient, question: str, cfg: PipelineConfig,
                    companies: list[Company], embedder: Embedder | None = None,
                    expander: QueryExpander | None = None) -> PipelineResult:
    t0 = time.perf_counter()
    if cfg.search.expand and expander is None:
        expander = QueryExpander(llm)
    before = (expander.calls, expander.tokens_in, expander.tokens_out, expander.cost_usd) if expander else (0, 0, 0, 0.0)
    with span("retrieve"):
        found: SearchResult = search(db, question, cfg.search, companies, embedder, expander=expander)
    # what the query-writing call cost for this question (nothing when it was already cached)
    x_calls, x_in, x_out, x_cost = ((expander.calls - before[0], expander.tokens_in - before[1],
                                     expander.tokens_out - before[2], expander.cost_usd - before[3])
                                    if expander else (0, 0, 0, 0.0))
    t_search = int((time.perf_counter() - t0) * 1000)
    hits = _fit_context(found.hits, cfg.max_context_tokens)
    retrieved = [{"chunk_id": h.chunk_id, "doc": h.doc_key, "page_start": h.page_start,
                  "page_end": h.page_end, "type": h.chunk_type, "score": round(h.score, 5)} for h in hits]
    filters = {"parsed": {"tickers": found.parsed.tickers, "fiscal_years": found.parsed.fiscal_years,
                          "form_types": found.parsed.form_types},
               "applied": {"tickers": found.applied.tickers, "fiscal_years": found.applied.fiscal_years,
                           "form_types": found.applied.form_types, "doc_keys": found.applied.doc_keys},
               "year_relaxed": found.year_relaxed, "extra_queries": found.queries}

    def result(status: str, **kw: Any) -> PipelineResult:
        base: dict[str, Any] = dict(
            question=question, status=status, answer="", claims=[], abstain_reason=None, issues=[],
            retrieved=retrieved, filters=filters, raw_model_output=None, model=getattr(llm, "model", None),
            latency_ms={"search": t_search, "total": int((time.perf_counter() - t0) * 1000)})
        base.update(kw)
        return PipelineResult(**base)

    if not hits:
        return result("abstained", abstain_reason="no passage in the corpus matches the company, period "
                                                  "or report type the question asks about", validated=True)

    if cfg.prompt_version not in PROMPTS:
        raise ValueError(f"unknown prompt version {cfg.prompt_version!r}")
    system = PROMPTS[cfg.prompt_version]
    user = build_user_message(question, hits, cfg.prompt_version)
    usage = {"tokens_in": x_in, "tokens_out": x_out, "calls": x_calls, "cost": x_cost, "cost_known": True,
             "cache_read": 0, "cache_write": 0}
    head = excerpts_block(hits)
    t1 = time.perf_counter()

    # a calculation plan lists every input of every calculation and is much longer than an answer
    output_limit = cfg.max_output_tokens * (2 if cfg.prompt_version in CALC_PROMPTS else 1)

    def ask(prompt_text: str) -> tuple[dict[str, Any] | None, str | None]:
        """One exchange with the model; one repair attempt if the reply is not JSON."""
        text: str | None = None
        obj: dict[str, Any] | None = None
        cut_off = False
        for attempt in range(2):
            prompt = prompt_text if attempt == 0 else (
                prompt_text + ("\n\nYour previous reply was cut off at the length limit. Reply again more briefly: "
                               "each figure in one claim only, short labels, no repeated claims."
                               if cut_off else
                               "\n\nYour previous reply was not a single valid JSON object. Reply again with only "
                               "the JSON object described in the instructions."))
            parts: str | list[str] = prompt
            if cfg.cache_context and prompt.startswith(head):
                parts = [head, prompt[len(head):]]
            with span("model"):
                resp = llm.complete(system, parts, max_tokens=output_limit)
            usage["calls"] += 1
            usage["cache_read"] += int(getattr(resp, "cache_read_tokens", 0) or 0)
            usage["cache_write"] += int(getattr(resp, "cache_write_tokens", 0) or 0)
            usage["tokens_in"] += resp.tokens_in
            usage["tokens_out"] += resp.tokens_out
            if resp.cost_usd is None:
                usage["cost_known"] = False
            else:
                usage["cost"] += resp.cost_usd
            text = resp.text
            obj = parse_model_json(resp.text)
            cut_off = getattr(resp, "stop_reason", None) == "max_tokens"
            if obj is not None and ("status" not in obj or cut_off):
                obj = None            # a fragment: an inner object of a reply that was cut off, not the answer
            if obj is not None:
                break
        return obj, text

    def spent() -> dict[str, Any]:
        return dict(tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"], model_calls=usage["calls"],
                    cache_read_tokens=usage["cache_read"], cache_write_tokens=usage["cache_write"],
                    cost_usd=round(usage["cost"], 6) if usage["cost_known"] else None)

    def timing(**extra: int) -> dict[str, int]:
        return {"search": t_search, "model": int((time.perf_counter() - t1) * 1000), **extra,
                "total": int((time.perf_counter() - t0) * 1000)}

    raw_text: str | None = None
    raw_plan: str | None = None
    computed: list[Computed] = []
    plan_claims: list[dict[str, Any]] = []
    message = user

    def assemble(obj: dict[str, Any]) -> dict[str, Any]:
        """The model's final reply as the answer to validate: with the program's calculations and the
        figure claims of the plan attached, harmless shape differences coerced."""
        final = dict(obj)
        calcs: list[dict[str, Any]] = []
        if computed:
            own = [c for c in (final.get("claims") or []) if isinstance(c, dict)]
            texts = {str(c.get("text", "")).strip() for c in own}
            # the figures the calculation used stay on record as claims with their quotes
            final["claims"] = own + [c for c in plan_claims if str(c.get("text", "")).strip() not in texts]
            calcs = [c.as_schema() for c in computed]
        final = _normalise(final)
        final["calculations"] = calcs
        if str(final.get("status")) == "calculate":   # a prompt without the calculation step
            final["status"] = "abstained"
            final["abstain_reason"] = final.get("abstain_reason") or "the answer needs a calculation that was not carried out"
            final["claims"], final["calculations"], final["answer"] = [], [], ""      # a plan is not an answer
        return final

    try:
        parsed, raw_text = ask(user)
        rounds = 0
        while (parsed is not None and str(parsed.get("status")) == "calculate"
               and cfg.prompt_version in CALC_PROMPTS and rounds < MAX_ROUNDS):
            # the model asked for arithmetic: compute, then let it write the answer from the results
            rounds += 1
            raw_plan = raw_text
            plan = _normalise(parsed)
            with span("tool"):
                computed, errors = run_plan(parsed.get("calculations"))
            if errors:                                # one chance to correct a rejected calculation
                parsed_again, again_text = ask(
                    message + "\n\nYour calculations were rejected by the program:\n"
                    + "\n".join(f"- {e}" for e in errors)
                    + '\nReply again with the corrected JSON object ("status": "calculate", the complete list of '
                      'calculations), or with "status": "abstained" if the figures needed are not in the excerpts.')
                if parsed_again is not None and str(parsed_again.get("status")) == "calculate":
                    raw_plan = again_text
                    plan = _normalise(parsed_again)
                    with span("tool"):
                        computed, errors = run_plan(parsed_again.get("calculations"))
                elif parsed_again is not None:        # it answered or abstained instead: that is its final word
                    parsed, raw_text, computed = parsed_again, again_text, []
                    break
            if errors:
                return result("abstained", abstain_reason="the calculation could not be carried out: " + "; ".join(errors),
                              issues=[{"code": "CALC_INVALID", "message": e} for e in errors], raw_status="abstained",
                              raw_model_output=raw_plan, raw_calc_plan=raw_plan, validated=cfg.validate,
                              latency_ms=timing(), **spent())
            known = {str(c.get("text", "")).strip() for c in plan_claims}
            plan_claims += [c for c in plan["claims"] if isinstance(c, dict) and str(c.get("text", "")).strip() not in known]
            # The answer is written from the same excerpts as the plan, not only the chunks the plan cited:
            # a question that asks for a margin and what drove it needs the text as well as the table.
            message = build_user_message(question, hits, cfg.prompt_version,
                                         results_message(computed, may_recalculate=rounds < MAX_ROUNDS))
            parsed, raw_text = ask(message)
        if parsed is not None and computed and str(parsed.get("status")) == "calculate":
            parsed = {"status": "abstained", "answer": "", "claims": [], "calculations": [],
                      "abstain_reason": "the model kept asking for calculations instead of answering"}
            computed = []
    except LLMError as exc:
        return result("failed", abstain_reason=f"model call failed ({exc.kind})",
                      issues=[{"code": "MODEL_CALL_FAILED", "message": str(exc)}], raw_calc_plan=raw_plan, **spent())
    if parsed is None:
        return result("failed", abstain_reason="model reply was not valid JSON",
                      issues=[{"code": "OUTPUT_NOT_JSON", "message": "no JSON object in the model reply"}],
                      latency_ms=timing(), raw_model_output=raw_text, raw_calc_plan=raw_plan,
                      calculations=[c.as_record() for c in computed], **spent())
    parsed = assemble(parsed)
    raw_status = str(parsed.get("status"))            # the model's final word, before validation

    def run_validation(obj: dict[str, Any]) -> ValidationResult:
        records = {str(h.chunk_id): to_record(h) for h in hits}      # only what the model was shown
        with span("validate"):
            # When the caller names the filings (cfg.search.docs), the question of whether the right company
            # and year were retrieved does not arise, and a single page's own year says nothing about the
            # years in its tables - the coverage check is for searches over the whole corpus.
            return validate_answer(obj, records.get, question=question,
                                   requested=None if cfg.search.docs else Requested.from_parsed(found.parsed),
                                   retrieved=list(records.values()))

    def stray_numbers(v: ValidationResult) -> list[str]:
        return [i.message.split(" in the answer text")[0] for i in v.issues
                if i.code in ("ANSWER_NUMBER_UNSUPPORTED", "ANSWER_YEAR_UNSUPPORTED")]

    repair_issues: list[dict[str, Any]] = []
    if cfg.validate:
        v = run_validation(parsed)
        stray = stray_numbers(v)
        if v.status == "answered" and stray and cfg.prompt_version in CALC_PROMPTS:
            # The summary has a number that is neither in a cited chunk nor computed (usually arithmetic the
            # model did in its head).  The validator has already taken its sentence out; ask once for a
            # rewrite, so the traceable figures that shared the sentence are not lost with it.
            try:
                again, again_text = ask(
                    message + "\n\nYour reply was:\n" + json.dumps({k: parsed[k] for k in ("status", "answer", "claims")})
                    + "\n\nA checker found numbers in \"answer\" that are neither written in a cited chunk nor among "
                      "the computed results: " + ", ".join(stray) + ". Reply with the same JSON object, changing only "
                      "\"answer\": take those numbers out, or use a computed result listed above in their place. "
                      "Add no other number, and do not write a number out in words instead. Keep \"calculations\" empty.")
            except LLMError:
                again = None
            if again is not None and str(again.get("status")) == "answered":
                candidate = assemble(again)
                v2 = run_validation(candidate)
                if v2.status == "answered" and not stray_numbers(v2) and len(v2.claims) >= len(v.claims):
                    repair_issues = [{"code": "ANSWER_REWRITTEN_ON_REQUEST", "claim_index": None, "calc_index": None,
                                      "message": "untraceable numbers in the first answer: " + ", ".join(stray)}]
                    parsed, v, raw_text = candidate, v2, again_text
    t_model = int((time.perf_counter() - t1) * 1000)
    common: dict[str, Any] = dict(raw_model_output=raw_text, raw_calc_plan=raw_plan,
                                  calculations=[c.as_record() for c in computed], **spent())

    t2 = time.perf_counter()
    if cfg.validate:
        status: str = v.status
        answer, claims = v.answer, v.claims
        reason = v.abstain_reason
        issues = repair_issues + [{"code": i.code, "message": i.message, "claim_index": i.claim_index,
                                   "calc_index": i.calc_index} for i in v.issues]
    else:                                             # validation switched off (comparison runs only)
        status = raw_status if raw_status in ("answered", "abstained") else "failed"
        answer, claims = str(parsed.get("answer", "")), list(parsed.get("claims", []))
        reason, issues = parsed.get("abstain_reason"), []
    t_validate = int((time.perf_counter() - t2) * 1000)
    return result(status, answer=answer, claims=claims, abstain_reason=reason, issues=issues,
                  validated=cfg.validate, raw_status=raw_status,
                  latency_ms={"search": t_search, "model": t_model, "validate": t_validate,
                              "total": int((time.perf_counter() - t0) * 1000)}, **common)
