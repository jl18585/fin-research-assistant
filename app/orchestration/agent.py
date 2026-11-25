"""Agent orchestration (V3).

Same model, same tools and same validator as the fixed pipeline; the difference
is who decides what to read.  The fixed pipeline retrieves once, from the
question, and hands the model everything.  The agent starts with the question
and a list of the filings in the corpus, and in each step chooses one of:

    search      fetch excerpts from one filing (its three primary statements
                plus the passages that match a query the model writes)
    calculate   hand arithmetic to the program (app.orchestration.calc_stage)
    answered / abstained

At most MAX_STEPS model calls, the answer included.  The final reply goes
through `validate_answer` with every chunk the agent was shown.

The steps are nodes of a LangGraph StateGraph (model -> tools -> model ...
-> finish).  When LangGraph is not installed (the development machine has no
package index) the same node functions are driven by a plain loop; the result
records which one ran, and CI runs the tests with LangGraph.
"""

from __future__ import annotations

import dataclasses
import json
import time
from typing import Any, Callable, TypedDict

from app.db.client import Database
from app.llm.client import LLMClient, LLMError
from app.orchestration.calc_stage import Computed, run_plan
from app.orchestration.fixed_pipeline import (PROMPTS, PipelineConfig, PipelineResult, _normalise, format_chunk,
                                              parse_model_json, to_record)
from app.retrieval.embedder import Embedder
from app.retrieval.filters import Company, parse_query
from app.retrieval.keyword import Hit, load_documents
from app.retrieval.search import search
from app.validation.abstain import Requested
from app.validation.validator import ValidationResult, validate_answer
from app.trace import span

MAX_STEPS = 6
MAX_SEARCHES_PER_STEP = 3
SEARCH_K = 8                      # ranked passages per search, besides the filing's statements
SEARCH_DEPTH_MAX = 40      # how far down the ranking a repeated search may look
AGENT_PROMPT_VERSION = "a0.1"
BASE_PROMPT = "v0.5"              # the fixed pipeline's rules on claims, quotes, numbers and definitions

_AGENT_RULES = """

HOW YOU WORK HERE (this replaces "the excerpts given in the user message" above)

You do not get the excerpts up front. The user message starts with the question and the list of filings that exist. You work in steps; in each reply "status" is one of:

- "search": fetch excerpts. Add "searches": [{"company": "<ticker>", "fiscal_year": 2022, "form": "10-K" or "10-Q", "quarter": "Q3" (for a 10-Q), "query": "what you are looking for, in the filing's own words"}], at most 3 searches per step. Each search returns that filing's income statement, balance sheet and cash flow statement, plus the passages that match the query best. Leave "answer" empty and "claims" empty.
- "calculate", "answered", "abstained": exactly as described above, from the excerpts you have received so far.

You have a fixed number of steps, the final answer included; the user message tells you how many are left. Fetch only what the question needs: one search per company and fiscal year is normally enough, and several can go in one step. A fourth quarter is not reported on its own: it is the annual figure less the year-to-date figure of the third-quarter 10-Q. A year earlier than the oldest filing listed may still be printed as a comparative column in a later annual report. If a company or a period that the question needs is not among the filings listed and cannot be found that way, set "status" to "abstained" and say which one is missing; do not answer for the part that is available."""

SYSTEM = PROMPTS[BASE_PROMPT].replace(
    '{"status": "answered" or "abstained" or "calculate",',
    '{"status": "search" or "calculate" or "answered" or "abstained",') + _AGENT_RULES


class AgentState(TypedDict, total=False):
    parts: list[str]                 # the user message so far, in consecutive parts (cacheable prefixes)
    step: int                        # model calls made
    reply: dict[str, Any] | None     # the model's latest reply, parsed
    raw: str | None
    done: bool
    log: list[dict[str, Any]]        # one entry per step: what was asked for and what came back


def filings_listing(db: Database, companies: list[Company]) -> str:
    by_ticker: dict[str, list[str]] = {}
    for d in load_documents(db):
        label = f"FY{d.fiscal_year}" if d.form_type == "10-K" else f"{d.fiscal_year}{d.fiscal_period}"
        by_ticker.setdefault(d.ticker, []).append(f"{d.form_type} {label}")
    names = {c.ticker: c.name for c in companies}
    lines = []
    for t in sorted(by_ticker):
        annual = sorted(x.split()[1] for x in by_ticker[t] if x.startswith("10-K"))
        quarterly = sorted(x.split()[1] for x in by_ticker[t] if x.startswith("10-Q"))
        lines.append(f"- {t} ({names.get(t, t)}): 10-K {', '.join(annual) or 'none'}; 10-Q {', '.join(quarterly) or 'none'}")
    return "\n".join(lines)


class _Run:
    """One question.  Holds what the nodes share; the graph state carries only what changes hands."""

    def __init__(self, db: Database, llm: LLMClient, question: str, cfg: PipelineConfig,
                 companies: list[Company], embedder: Embedder | None):
        self.db, self.llm, self.question, self.cfg = db, llm, question, cfg
        self.companies, self.embedder = companies, embedder
        self.names = {c.ticker: c.name for c in companies}
        self.shown: dict[str, Hit] = {}           # every chunk the model has been given, by id
        self.computed: dict[str, Computed] = {}   # latest result per calculation id
        self.usage = {"tokens_in": 0, "tokens_out": 0, "calls": 0, "cost": 0.0, "cost_known": True,
                      "cache_read": 0, "cache_write": 0}
        self.search_ms = 0
        self.searches: list[dict[str, Any]] = []
        # one filing per search; the agent writes its own query, so no query-writing call
        self.search_cfg = dataclasses.replace(cfg.search, expand=False, k=SEARCH_K, statements=True,
                                              statement_docs=2, per_doc=False, across_filings=False,
                                              relax_year=False)     # a filing that does not exist returns nothing

    # ------------------------------------------------------------------ model
    def ask(self, parts: list[str]) -> tuple[dict[str, Any] | None, str | None]:
        text: str | None = None
        for attempt in range(2):
            send = parts if attempt == 0 else parts + [
                "\n\nYour previous reply was not a single valid JSON object with a \"status\". Reply again with only that object."]
            with span("model"):
                resp = self.llm.complete(SYSTEM, send if self.cfg.cache_context else "".join(send),
                                         max_tokens=self.cfg.max_output_tokens * 2)
            u = self.usage
            u["calls"] += 1
            u["tokens_in"] += resp.tokens_in
            u["tokens_out"] += resp.tokens_out
            u["cache_read"] += int(getattr(resp, "cache_read_tokens", 0) or 0)
            u["cache_write"] += int(getattr(resp, "cache_write_tokens", 0) or 0)
            if resp.cost_usd is None:
                u["cost_known"] = False
            else:
                u["cost"] += resp.cost_usd
            text = resp.text
            obj = parse_model_json(resp.text)
            if obj is not None and "status" in obj and getattr(resp, "stop_reason", None) != "max_tokens":
                return obj, text
        return None, text

    # ------------------------------------------------------------------ tools
    def do_search(self, requests: Any) -> tuple[str, dict[str, Any]]:
        t = time.perf_counter()
        out: list[str] = []
        entry: dict[str, Any] = {"action": "search", "searches": []}
        if not isinstance(requests, list) or not requests:
            return "No search was given. Reply with \"searches\": [...] or with another status.", entry
        for req in requests[:MAX_SEARCHES_PER_STEP]:
            if not isinstance(req, dict):
                continue
            ticker = str(req.get("company") or "").strip()
            name = self.names.get(ticker.upper(), ticker)
            form = str(req.get("form") or "10-K").upper()
            year, quarter = req.get("fiscal_year"), str(req.get("quarter") or "").upper()
            query = str(req.get("query") or "").strip()
            label = f"{name} {form} fiscal year {year}" + (f" {quarter}" if quarter.startswith("Q") and form == "10-Q" else "")
            # A search that follows others looks further down the ranking, so that it brings up to SEARCH_K
            # excerpts not shown yet; rewording a query moves the top of the ranking very little.
            depth = min(SEARCH_K + len(self.shown), SEARCH_DEPTH_MAX)
            with span("retrieve"):
                found = search(self.db, f"{label}: {query}", dataclasses.replace(self.search_cfg, k=depth),
                               self.companies, self.embedder)
            docs = found.applied.doc_keys or []
            pinned = set(found.rankings.get("statements", []))           # the filing's statements come besides
            fresh = [h for h in found.hits if str(h.chunk_id) not in self.shown]
            ranked = [h for h in fresh if h.chunk_id not in pinned][:SEARCH_K]
            new = [h for h in fresh if h.chunk_id in pinned] + ranked
            last = found.hits.index(ranked[-1]) if ranked else len(found.hits)
            seen = [h for h in found.hits[:last] if str(h.chunk_id) in self.shown]
            for h in new:
                self.shown[str(h.chunk_id)] = h
            record = {"company": ticker, "fiscal_year": year, "form": form, "quarter": quarter or None, "query": query,
                      "docs": list(docs), "new_chunks": [h.chunk_id for h in new], "repeated_chunks": len(seen)}
            entry["searches"].append(record)
            self.searches.append(record)
            if not found.hits:
                out.append(f"Search \"{label}\": no such filing, or nothing in it matches. The filings that exist are "
                           f"listed at the top.")
                continue
            head = f"Search \"{label}\" ({', '.join(docs) or 'no filing resolved'}): {len(new)} new excerpts"
            if seen:
                head += f"; already shown: {', '.join(str(h.chunk_id) for h in seen)}"
            out.append(head + "\n\n" + "\n\n".join(format_chunk(h) for h in new))
        if len(requests) > MAX_SEARCHES_PER_STEP:
            out.append(f"Only the first {MAX_SEARCHES_PER_STEP} searches of a step are run.")
        self.search_ms += int((time.perf_counter() - t) * 1000)
        return "\n\n".join(out), entry

    def do_calculate(self, calculations: Any) -> tuple[str, dict[str, Any]]:
        with span("tool"):
            done, errors = run_plan(calculations)
        for c in done:
            self.computed[c.id] = c
        lines = []
        if done:
            lines.append("Computed results (calculated by the program; use these numbers exactly):")
            for c in done:
                ins = ", ".join(f"{i['name']} = {i['value']} {i['unit'] or ''}".strip() + f" (chunk {i['chunk_id']})"
                                for i in c.inputs)
                lines.append(f"- {c.id}, {c.label} = {c.display}   [{c.expression}; {ins}]")
        if errors:
            lines.append("Rejected by the program:")
            lines += [f"- {e}" for e in errors]
        return "\n".join(lines), {"action": "calculate", "computed": [c.as_record() for c in done], "errors": errors}

    # ------------------------------------------------------------------ nodes
    def start(self) -> AgentState:
        intro = (f"Question: {self.question}\n\nFilings available:\n{filings_listing(self.db, self.companies)}\n\n"
                 f"Steps left: {MAX_STEPS}.")
        return {"parts": [intro], "step": 0, "reply": None, "raw": None, "done": False, "log": []}

    def model_node(self, state: AgentState) -> AgentState:
        reply, raw = self.ask(state["parts"])
        step = state["step"] + 1
        status = str((reply or {}).get("status"))
        done = reply is None or status in ("answered", "abstained") or step >= MAX_STEPS
        return {"reply": reply, "raw": raw, "step": step, "done": done}

    def tool_node(self, state: AgentState) -> AgentState:
        reply = state["reply"] or {}
        status = str(reply.get("status"))
        if status == "search":
            observation, entry = self.do_search(reply.get("searches"))
        elif status == "calculate":
            observation, entry = self.do_calculate(reply.get("calculations"))
        else:
            observation, entry = (f"\"status\": {status!r} is not one of search, calculate, answered, abstained.",
                                  {"action": status})
        left = MAX_STEPS - state["step"]
        note = (f"Steps left: {left}." if left > 1 else
                "This is your last step: reply with \"status\": \"answered\" or \"abstained\" now.")
        ids = ", ".join(sorted(self.shown, key=int)) or "none yet"
        part = (f"\n\n--- Your step {state['step']} ---\n{json.dumps(_brief(reply))}\n\n--- Result ---\n{observation}\n\n"
                f"Valid chunk ids so far: {ids}\n{note}")
        entry["step"] = state["step"]
        return {"parts": state["parts"] + [part], "log": state["log"] + [entry]}

    @staticmethod
    def route(state: AgentState) -> str:
        return "finish" if state["done"] else "tools"


def _brief(reply: dict[str, Any]) -> dict[str, Any]:
    """The model's own step as it is echoed back to it: the request, without empty answer fields."""
    return {k: v for k, v in reply.items() if k in ("status", "searches", "calculations") and v}


def _drive_with_langgraph(run: _Run) -> AgentState | None:
    try:
        from langgraph.graph import END, START, StateGraph
    except ImportError:
        return None
    graph = StateGraph(AgentState)
    graph.add_node("model", run.model_node)
    graph.add_node("tools", run.tool_node)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", run.route, {"tools": "tools", "finish": END})
    graph.add_edge("tools", "model")
    return graph.compile().invoke(run.start(), {"recursion_limit": 4 * MAX_STEPS + 4})   # type: ignore[return-value]


def _drive_with_loop(run: _Run) -> AgentState:
    state = run.start()
    while True:
        state = {**state, **run.model_node(state)}
        if run.route(state) == "finish":
            return state
        state = {**state, **run.tool_node(state)}


def run_agent(db: Database, llm: LLMClient, question: str, cfg: PipelineConfig, companies: list[Company],
              embedder: Embedder | None = None, *, driver: str = "auto") -> PipelineResult:
    """Answer one question with the agent.  driver: "auto" (LangGraph when installed), "langgraph", "loop"."""
    t0 = time.perf_counter()
    run = _Run(db, llm, question, cfg, companies, embedder)
    parsed = parse_query(question, companies)
    used = "loop"

    def result(status: str, **kw: Any) -> PipelineResult:
        u = run.usage
        retrieved = [{"chunk_id": h.chunk_id, "doc": h.doc_key, "page_start": h.page_start, "page_end": h.page_end,
                      "type": h.chunk_type, "score": round(h.score, 5)} for h in run.shown.values()]
        base: dict[str, Any] = dict(
            question=question, status=status, answer="", claims=[], abstain_reason=None, issues=[],
            retrieved=retrieved,
            filters={"parsed": {"tickers": parsed.tickers, "fiscal_years": parsed.fiscal_years, "form_types": parsed.form_types},
                     "orchestration": "agent", "driver": used, "agent_prompt": AGENT_PROMPT_VERSION,
                     "searches": run.searches},
            raw_model_output=None, model=getattr(llm, "model", None),
            tokens_in=u["tokens_in"], tokens_out=u["tokens_out"], model_calls=u["calls"],
            cache_read_tokens=u["cache_read"], cache_write_tokens=u["cache_write"],
            cost_usd=round(u["cost"], 6) if u["cost_known"] else None,
            calculations=[c.as_record() for c in run.computed.values()],
            latency_ms={"search": run.search_ms, "total": int((time.perf_counter() - t0) * 1000)})
        base.update(kw)
        return PipelineResult(**base)

    try:
        state: AgentState | None = None
        if driver in ("auto", "langgraph"):
            state = _drive_with_langgraph(run)
            if state is None and driver == "langgraph":
                raise RuntimeError("LangGraph is not installed")
            used = "langgraph" if state is not None else "loop"
        if state is None:
            state = _drive_with_loop(run)
    except LLMError as exc:
        return result("failed", abstain_reason=f"model call failed ({exc.kind})",
                      issues=[{"code": "MODEL_CALL_FAILED", "message": str(exc)}])

    reply, raw, log = state.get("reply"), state.get("raw"), state.get("log", [])
    steps = {"agent_steps": log}
    if reply is None:
        return result("failed", abstain_reason="model reply was not valid JSON", raw_model_output=raw,
                      issues=[{"code": "OUTPUT_NOT_JSON", "message": "no JSON object in the model reply"}], raw_calc_plan=json.dumps(steps))
    status = str(reply.get("status"))
    if status not in ("answered", "abstained"):
        return result("abstained", raw_model_output=raw, raw_status="abstained", validated=cfg.validate, raw_calc_plan=json.dumps(steps),
                      abstain_reason=f"no answer within {MAX_STEPS} steps",
                      issues=[{"code": "STEP_LIMIT", "message": f"the last reply was a {status!r} step"}])

    def assemble(obj: dict[str, Any]) -> dict[str, Any]:
        final = _normalise(obj)
        final["calculations"] = [c.as_schema() for c in run.computed.values()]
        return final

    records = {cid: to_record(h) for cid, h in run.shown.items()}

    def check(obj: dict[str, Any]) -> ValidationResult:
        with span("validate"):
            return validate_answer(obj, records.get, question=question,
                                   requested=None if cfg.search.docs else Requested.from_parsed(parsed),
                                   retrieved=list(records.values()))

    final = assemble(reply)
    if not cfg.validate:
        return result(status, answer=str(final.get("answer", "")), claims=list(final.get("claims", [])),
                      abstain_reason=final.get("abstain_reason"), raw_model_output=raw, raw_status=status,
                      raw_calc_plan=json.dumps(steps))
    v = check(final)
    extra: list[dict[str, Any]] = []
    stray = [i.message.split(" in the answer text")[0] for i in v.issues
             if i.code in ("ANSWER_NUMBER_UNSUPPORTED", "ANSWER_YEAR_UNSUPPORTED")]
    if v.status == "answered" and stray:
        # as in the fixed pipeline: one request to rewrite a summary that carries an untraceable number
        try:
            again, again_raw = run.ask(state["parts"] + [
                "\n\nYour reply was:\n" + json.dumps({k: final[k] for k in ("status", "answer", "claims")})
                + "\n\nA checker found numbers in \"answer\" that are neither written in a cited chunk nor among the "
                  "computed results: " + ", ".join(stray) + ". Reply with the same JSON object, changing only "
                  "\"answer\": take those numbers out, or use a computed result in their place. Add no other number."])
        except LLMError:
            again = None
        if again is not None and str(again.get("status")) == "answered":
            v2 = check(assemble(again))
            if v2.status == "answered" and not [i for i in v2.issues if i.code.startswith("ANSWER_")] and len(v2.claims) >= len(v.claims):
                extra = [{"code": "ANSWER_REWRITTEN_ON_REQUEST", "claim_index": None, "calc_index": None,
                          "message": "untraceable numbers in the first answer: " + ", ".join(stray)}]
                v, raw = v2, again_raw
    issues = extra + [{"code": i.code, "message": i.message, "claim_index": i.claim_index, "calc_index": i.calc_index}
                      for i in v.issues]
    return result(v.status, answer=v.answer, claims=v.claims, abstain_reason=v.abstain_reason, issues=issues,
                  validated=True, raw_status=status, raw_model_output=raw, raw_calc_plan=json.dumps(steps))


Orchestrator = Callable[..., PipelineResult]
