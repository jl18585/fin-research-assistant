"""Answering a question for the API: input check, cache, the pipeline, and what is stored.

Two rules from the plan (A6 task 6, A7 cache):

- A failed model call never produces half an answer.  The pipeline already returns status
  "failed" when a call fails for good or the reply cannot be used; here that becomes an error
  with a stable code, and the stored row carries no answer text and no claims.
- An answer is served again only for the same question, the same configuration and the same
  corpus.  The corpus version is computed from the ready documents and their versions, so
  ingesting a filing, or a new version of one, makes every cached answer stale.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from app.db.client import Database
from app.llm.client import LLMClient
from app.orchestration.fixed_pipeline import PipelineConfig, PipelineResult, answer_question
from app.retrieval.embedder import Embedder
from app.retrieval.keyword import load_companies
from app import trace
from app.service.log import current, log

MAX_QUESTION_CHARS = 1000
ORCHESTRATIONS = ("fixed", "agent")

# pipeline failure -> (error code, HTTP status)
_MODEL_ERRORS = {"timeout": ("model_timeout", 504), "rate_limit": ("model_rate_limited", 503),
                 "server": ("model_unavailable", 502), "bad_response": ("model_bad_response", 502),
                 "client": ("model_request_rejected", 502)}


class QuestionRejected(ValueError):
    def __init__(self, code: str, message: str, http_status: int = 422):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status


@dataclass(frozen=True)
class Runtime:
    """What answering needs besides the database: fixed for the life of the process."""
    llm: LLMClient
    config_name: str                         # stored in model_configs.name
    config: PipelineConfig
    orchestration: str = "fixed"
    embedder: Embedder | None = None
    expander: Any = None
    use_cache: bool = True
    spans: Callable[[str, dict[str, int]], None] | None = None     # receives the timing of each request


@dataclass
class Served:
    answer_id: int
    status: str                              # answered | abstained | failed
    body: dict[str, Any]                     # what the API returns
    http_status: int = 200
    cached: bool = False
    timing: dict[str, int] = field(default_factory=dict)


def normalise(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip()


def check_question(question: Any) -> str:
    if not isinstance(question, str) or not normalise(question):
        raise QuestionRejected("empty_question", "question is required")
    q = normalise(question)
    if len(q) > MAX_QUESTION_CHARS:
        raise QuestionRejected("question_too_long", f"question is longer than {MAX_QUESTION_CHARS} characters")
    return q


def corpus_version(db: Database) -> str:
    rows = db.query("SELECT coalesce(md5(string_agg(id::text || ':' || version::text || ':' || sha256, ',' ORDER BY id)), "
                    "'empty') AS v FROM documents WHERE status = 'ready'")
    return str(rows[0]["v"])


def cache_key(question: str, rt: Runtime, corpus: str) -> str:
    cfg = rt.config
    parts = [question.casefold(), rt.config_name, rt.orchestration, getattr(rt.llm, "model", type(rt.llm).__name__),
             cfg.prompt_version, repr(cfg.search), cfg.validate, getattr(rt.embedder, "name", None), corpus]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def _config_id(db: Database, rt: Runtime) -> int:
    cfg = rt.config
    db.execute(
        "INSERT INTO model_configs (name, llm, embedding_model, retrieval_mode, k, prompt_version, orchestration) "
        "VALUES (%(n)s::text, %(llm)s::text, %(emb)s::text, %(m)s::text, %(k)s::int, %(pv)s::text, %(o)s::text) "
        "ON CONFLICT (name) DO NOTHING",
        {"n": rt.config_name, "llm": getattr(rt.llm, "model", None), "emb": getattr(rt.embedder, "name", None),
         "m": cfg.search.mode, "k": cfg.search.k, "pv": cfg.prompt_version, "o": rt.orchestration})
    return int(db.query("SELECT id FROM model_configs WHERE name = %(n)s::text", {"n": rt.config_name})[0]["id"])


def _error_of(res: PipelineResult) -> tuple[str, str, int]:
    for issue in res.issues:
        if issue.get("code") == "MODEL_CALL_FAILED":
            kind = str(issue.get("message", "")).split(":", 1)[0]
            code, http = _MODEL_ERRORS.get(kind, ("model_call_failed", 502))
            return code, str(issue.get("message", ""))[:500], http
    code = str(res.issues[0].get("code", "FAILED")).lower() if res.issues else "failed"
    return code, res.abstain_reason or "the question could not be answered", 502


def _body(answer_id: int, question: str, status: str, payload: dict[str, Any], *, cached: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"id": answer_id, "question": question, "status": status, "cached": cached}
    if status == "failed":
        out["error"] = payload.get("error") or {"code": "failed", "message": ""}
        return out                                   # nothing else: no half answer
    out.update({"answer": payload.get("answer", ""), "claims": payload.get("claims", []),
                "calculations": payload.get("calculations", []), "abstain_reason": payload.get("abstain_reason"),
                "sources": payload.get("sources", [])})
    return out


def _sources(res: PipelineResult) -> list[dict[str, Any]]:
    cited = {str(c) for claim in res.claims for c in claim.get("citations", [])}
    return [{"chunk_id": r["chunk_id"], "doc": r.get("doc"), "section": r.get("section"), "type": r.get("type")}
            for r in res.retrieved if str(r["chunk_id"]) in cited]


def ask(db: Database, rt: Runtime, question: Any, *, asked_by: str | None = None,
        before_model: Callable[[], None] | None = None) -> Served:
    """before_model runs after the cache lookup and before anything that costs money; it may raise."""
    t0 = time.perf_counter()
    q = check_question(question)
    request_id = current("request_id")
    corpus = corpus_version(db)
    key = cache_key(q, rt, corpus)
    timing: dict[str, int] = {}

    if rt.use_cache:
        hit = db.query(
            "SELECT id, answer_json, status FROM answers WHERE cache_key = %(k)s::text AND served_from IS NULL "
            "AND status IN ('answered', 'abstained') ORDER BY id DESC LIMIT 1", {"k": key})
        if hit:
            payload = hit[0]["answer_json"]
            payload = json.loads(payload) if isinstance(payload, str) else payload
            total = int((time.perf_counter() - t0) * 1000)
            answer_id = int(db.query(
                "INSERT INTO answers (question, answer_json, status, latency_ms, tokens_in, tokens_out, cost, request_id, "
                "cache_key, served_from, corpus_version, asked_by) VALUES (%(q)s::text, %(a)s::jsonb, %(s)s::text, %(l)s::int, 0, 0, 0, "
                "%(rid)s::text, %(k)s::text, %(src)s::bigint, %(cv)s::text, %(by)s::text) RETURNING id",
                {"by": asked_by, "q": q, "a": payload, "s": hit[0]["status"], "l": total, "rid": request_id, "k": key,
                 "src": hit[0]["id"], "cv": corpus})[0]["id"])
            log("question_answered", answer_id=answer_id, status=hit[0]["status"], cached=True, ms=total)
            timing = {"cache": total, "total": total}
            if rt.spans:
                rt.spans("question", timing)
            return Served(answer_id, hit[0]["status"], _body(answer_id, q, hit[0]["status"], payload, cached=True),
                          cached=True, timing=timing)

    if before_model is not None:
        before_model()
    with trace.collect() as spans:
        companies = load_companies(db)
        if rt.orchestration == "agent":
            from app.orchestration.agent import run_agent
            res = run_agent(db, rt.llm, q, rt.config, companies, rt.embedder)
        else:
            res = answer_question(db, rt.llm, q, rt.config, companies, rt.embedder, rt.expander)
    segments = trace.rounded(spans)

    http = 200
    if res.status == "failed":
        code, message, http = _error_of(res)
        stored: dict[str, Any] = {"error": {"code": code, "message": message}, "issues": res.issues}
    else:
        stored = {"answer": res.answer, "claims": res.claims, "calculations": res.calculations,
                   "abstain_reason": res.abstain_reason, "issues": res.issues, "sources": _sources(res),
                   "raw_status": res.raw_status, "validated": res.validated, "filters": res.filters}
    # the six segments of plan A7, exclusive of one another, and the request total (which also has the
    # cache lookup, loading the company table and storing the answer)
    timing = {**{k: int(round(v)) for k, v in segments["ms"].items()}, "total": int((time.perf_counter() - t0) * 1000)}
    stored["timing"] = {**segments, "total_ms": timing["total"]}
    answer_id = int(db.query(
        "INSERT INTO answers (question, answer_json, status, model_config_id, latency_ms, tokens_in, tokens_out, cost, "
        "request_id, cache_key, error, corpus_version, asked_by) VALUES (%(q)s::text, %(a)s::jsonb, %(s)s::text, %(c)s::bigint, "
        "%(l)s::int, %(ti)s::int, %(to)s::int, %(cost)s::numeric, %(rid)s::text, %(k)s::text, %(e)s::text, %(cv)s::text, "
        "%(by)s::text) RETURNING id",
        {"by": asked_by, "q": q, "a": stored, "s": res.status, "c": _config_id(db, rt), "l": timing["total"], "ti": res.tokens_in,
         "to": res.tokens_out, "cost": res.cost_usd, "rid": request_id, "k": key,
         "e": stored["error"]["code"] if res.status == "failed" else None, "cv": corpus})[0]["id"])
    if res.status != "failed":
        shown = {str(r["chunk_id"]) for r in res.retrieved}
        rows = [[answer_id, int(cid), claim.get("quote", ""), res.validated]
                for claim in res.claims for cid in claim.get("citations", []) if str(cid) in shown]
        if rows:
            db.copy_rows("citations", ["answer_id", "chunk_id", "quote", "verified"], rows)
    log("question_answered", answer_id=answer_id, status=res.status, cached=False, ms=timing["total"],
        model_calls=res.model_calls, tokens_in=res.tokens_in, tokens_out=res.tokens_out, cost_usd=res.cost_usd,
        error=stored.get("error", {}).get("code") if res.status == "failed" else None)
    if rt.spans:
        rt.spans("question", timing)
    return Served(answer_id, res.status, _body(answer_id, q, res.status, stored, cached=False), http_status=http,
                  timing=timing)


def get_answer(db: Database, answer_id: int) -> dict[str, Any] | None:
    rows = db.query("SELECT id, question, answer_json, status, served_from, latency_ms, created_at FROM answers "
                    "WHERE id = %(id)s::bigint", {"id": answer_id})
    if not rows:
        return None
    r = rows[0]
    payload = json.loads(r["answer_json"]) if isinstance(r["answer_json"], str) else r["answer_json"]
    body = _body(int(r["id"]), r["question"], r["status"], payload, cached=r["served_from"] is not None)
    body["latency_ms"] = r["latency_ms"]
    body["created_at"] = r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else str(r["created_at"])
    return body


def list_eval_runs(db: Database, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT r.id, c.name AS config, r.git_sha, r.testset, r.corpus_version, r.summary, r.created_at "
        "FROM eval_runs r JOIN model_configs c ON c.id = r.model_config_id ORDER BY r.id DESC LIMIT %(n)s::int",
        {"n": max(1, min(int(limit), 200))})
    for r in rows:
        if isinstance(r["summary"], str):
            r["summary"] = json.loads(r["summary"])
        r["created_at"] = r["created_at"].isoformat() if hasattr(r["created_at"], "isoformat") else str(r["created_at"])
    return rows
