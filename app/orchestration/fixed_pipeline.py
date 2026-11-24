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
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company
from app.retrieval.keyword import Hit
from app.retrieval.expand import QueryExpander
from app.retrieval.search import SearchConfig, SearchResult, search
from app.validation.abstain import Requested
from app.validation.schema import ChunkRecord, ValidationResult
from app.validation.validator import validate_answer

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

PROMPTS: dict[str, str] = {"v0.1": _SYSTEM_V01, "v0.2": _SYSTEM_V02}
SYSTEM_PROMPT = _SYSTEM_V01


@dataclass(frozen=True)
class PipelineConfig:
    search: SearchConfig = field(default_factory=SearchConfig)
    validate: bool = True
    max_output_tokens: int = 4000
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


def build_user_message(question: str, hits: list[Hit], prompt_version: str = DEFAULT_PROMPT_VERSION) -> str:
    text = "Excerpts:\n\n" + "\n\n".join(format_chunk(h) for h in hits) + f"\n\nQuestion: {question}"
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


def _normalise(obj: dict[str, Any]) -> dict[str, Any]:
    """Coerce harmless shape differences (ids as numbers, null lists) before
    schema validation; anything else is left for the validator to reject."""
    out = dict(obj)
    claims = []
    for c in out.get("claims") or []:
        if isinstance(c, dict):
            c = dict(c)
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
    tokens_in, tokens_out, calls = x_in, x_out, x_calls
    cost = x_cost
    cost_known = True
    t1 = time.perf_counter()
    raw_text: str | None = None
    parsed: dict[str, Any] | None = None
    try:
        for attempt in range(2):                     # one repair attempt if the reply is not JSON
            prompt = user if attempt == 0 else (
                user + "\n\nYour previous reply was not a single valid JSON object. Reply again with only "
                       "the JSON object described in the instructions.")
            resp = llm.complete(system, prompt, max_tokens=cfg.max_output_tokens)
            calls += 1
            tokens_in += resp.tokens_in
            tokens_out += resp.tokens_out
            if resp.cost_usd is None:
                cost_known = False
            else:
                cost += resp.cost_usd
            raw_text = resp.text
            parsed = parse_model_json(resp.text)
            if parsed is not None:
                break
    except LLMError as exc:
        return result("failed", abstain_reason=f"model call failed ({exc.kind})",
                      issues=[{"code": "MODEL_CALL_FAILED", "message": str(exc)}], model_calls=calls,
                      tokens_in=tokens_in, tokens_out=tokens_out, cost_usd=cost if cost_known else None)
    t_model = int((time.perf_counter() - t1) * 1000)
    common: dict[str, Any] = dict(raw_model_output=raw_text, tokens_in=tokens_in, tokens_out=tokens_out,
                                  cost_usd=round(cost, 6) if cost_known else None, model_calls=calls)
    if parsed is None:
        return result("failed", abstain_reason="model reply was not valid JSON",
                      issues=[{"code": "OUTPUT_NOT_JSON", "message": "no JSON object in the model reply"}],
                      latency_ms={"search": t_search, "model": t_model,
                                  "total": int((time.perf_counter() - t0) * 1000)}, **common)
    parsed = _normalise(parsed)
    raw_status = str(parsed.get("status"))

    t2 = time.perf_counter()
    if cfg.validate:
        records = {str(h.chunk_id): to_record(h) for h in hits}      # only what the model was shown
        v: ValidationResult = validate_answer(
            parsed, records.get, question=question,
            requested=Requested(tickers=tuple(found.parsed.tickers),
                                fiscal_years=tuple(found.parsed.fiscal_years)),
            retrieved=list(records.values()))
        status: str = v.status
        answer, claims = v.answer, v.claims
        reason = v.abstain_reason
        issues = [{"code": i.code, "message": i.message, "claim_index": i.claim_index} for i in v.issues]
    else:                                             # validation switched off (comparison runs only)
        status = raw_status if raw_status in ("answered", "abstained") else "failed"
        answer, claims = str(parsed.get("answer", "")), list(parsed.get("claims", []))
        reason, issues = parsed.get("abstain_reason"), []
    t_validate = int((time.perf_counter() - t2) * 1000)
    return result(status, answer=answer, claims=claims, abstain_reason=reason, issues=issues,
                  validated=cfg.validate, raw_status=raw_status,
                  latency_ms={"search": t_search, "model": t_model, "validate": t_validate,
                              "total": int((time.perf_counter() - t0) * 1000)}, **common)
