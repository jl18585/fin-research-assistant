"""Process configuration, read once from the environment.

    FRA_DATABASE_URL        PostgreSQL
    FRA_UPLOAD_DIR          where uploaded files are kept (default ./data/uploads)
    FRA_API_KEYS            "name:key,name:key"; unset = no authentication (local development only)
    FRA_LLM                 stub (default) | anthropic
    FRA_STUB_DELAY_MS       fixed latency of the stub model
    FRA_STUB_FAIL           make every stub call fail: timeout | rate_limit | server | bad_json
    FRA_EMBEDDER            none (default: keyword retrieval) | hash | fastembed
    FRA_PIPELINE            a name from eval/configs.py PIPELINES; default by FRA_LLM and FRA_EMBEDDER
    FRA_CACHE               1 (default) | 0
    FRA_JOB_TIMEOUT_SECONDS time limit of an ingest job (default 600)
    FRA_JOB_MAX_ATTEMPTS    default 3
    FRA_LLM_TIMEOUT_SECONDS / FRA_LLM_MAX_ATTEMPTS   per model call (defaults 120 s, 4)
    FRA_DB_POOL             connections the API shares; 0 (default) = one connection per request
    FRA_PUBLIC_DEMO         1 = visitors without a key may ask and read filings (never upload); default 0
    FRA_PUBLIC_RATE         questions and searches per minute and visitor (default 6)
    FRA_PUBLIC_BUDGET_USD   what visitors' questions may cost per UTC day (default 0.50)
    FRA_PROXY_HOPS          proxies in front of the API that append to X-Forwarded-For (default 0)
    FRA_WEB_DIR             the built web interface (default web/dist; not served when missing)
    FRA_ANTHROPIC_URL       another messages endpoint (fault injection against a stand-in server)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from app.llm.client import LLMClient
from app.orchestration.fixed_pipeline import PipelineConfig
from app.retrieval.embedder import Embedder
from app.retrieval.search import SearchConfig
from app.service.questions import Runtime

KEYWORD_CONFIG = "service-keyword-k20"


@dataclass(frozen=True)
class Settings:
    database_url: str
    upload_dir: Path
    api_keys: dict[str, str] = field(default_factory=dict)      # key -> user name
    llm: str = "stub"
    embedder: str = "none"
    pipeline: str | None = None
    cache: bool = True
    job_timeout_seconds: int = 600
    job_max_attempts: int = 3
    stub_delay_ms: int = 0
    stub_fail: str | None = None
    db_pool: int = 0
    public_demo: bool = False
    public_rate: int = 6
    public_budget_usd: float = 0.50
    proxy_hops: int = 0
    web_dir: Path = Path("web/dist")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        e = os.environ if env is None else env
        keys = {}
        for item in filter(None, (s.strip() for s in e.get("FRA_API_KEYS", "").split(","))):
            name, _, key = item.partition(":")
            if key:
                keys[key] = name
        return cls(
            database_url=e.get("FRA_DATABASE_URL", "postgresql://fra:fra@127.0.0.1:5432/fra"),
            upload_dir=Path(e.get("FRA_UPLOAD_DIR", "data/uploads")),
            api_keys=keys, llm=e.get("FRA_LLM", "stub"), embedder=e.get("FRA_EMBEDDER", "none"),
            pipeline=e.get("FRA_PIPELINE") or None, cache=e.get("FRA_CACHE", "1") != "0",
            job_timeout_seconds=int(e.get("FRA_JOB_TIMEOUT_SECONDS", "600")),
            job_max_attempts=int(e.get("FRA_JOB_MAX_ATTEMPTS", "3")),
            stub_delay_ms=int(e.get("FRA_STUB_DELAY_MS", "0")), stub_fail=e.get("FRA_STUB_FAIL") or None,
            db_pool=int(e.get("FRA_DB_POOL", "0")), public_demo=e.get("FRA_PUBLIC_DEMO", "0") == "1",
            public_rate=int(e.get("FRA_PUBLIC_RATE", "6")), public_budget_usd=float(e.get("FRA_PUBLIC_BUDGET_USD", "0.50")),
            proxy_hops=int(e.get("FRA_PROXY_HOPS", "0")), web_dir=Path(e.get("FRA_WEB_DIR", "web/dist")))


def make_embedder(kind: str) -> Embedder | None:
    if kind in ("", "none"):
        return None
    if kind == "hash":
        from app.retrieval.embedder import HashingEmbedder
        return HashingEmbedder()
    if kind == "fastembed":
        from app.retrieval.embedder import FastEmbedEmbedder
        return FastEmbedEmbedder()
    raise ValueError(f"unknown embedder {kind!r}")


def make_llm(settings: Settings) -> LLMClient:
    if settings.llm == "stub":
        from app.llm.stub import ExtractiveStub
        return ExtractiveStub(delay_seconds=settings.stub_delay_ms / 1000.0, fail=settings.stub_fail)
    if settings.llm == "anthropic":
        from app.llm.client import AnthropicClient
        client = AnthropicClient(cache=True, timeout=float(os.environ.get("FRA_LLM_TIMEOUT_SECONDS", "120")),
                                 max_attempts=int(os.environ.get("FRA_LLM_MAX_ATTEMPTS", "4")))
        if os.environ.get("FRA_ANTHROPIC_URL"):            # a stand-in endpoint for fault injection, never the default
            client.URL = os.environ["FRA_ANTHROPIC_URL"]
        return client
    raise ValueError(f"unknown FRA_LLM {settings.llm!r}")


def make_runtimes(settings: Settings, *, llm: LLMClient | None = None, embedder: Embedder | None = None,
                  spans: Any = None) -> dict[str, Runtime]:
    """One Runtime per orchestration the API offers."""
    llm = llm or make_llm(settings)
    embedder = embedder if embedder is not None else make_embedder(settings.embedder)
    expander = None
    if settings.pipeline:
        from eval.configs import PIPELINES, pipeline_config          # the evaluated configurations are the source of truth
        name, cfg = settings.pipeline, pipeline_config(settings.pipeline)
        if "-x" in PIPELINES[name]["retrieval"] and settings.llm != "stub":
            from app.retrieval.expand import QueryExpander
            expander = QueryExpander(llm)
    elif embedder is None:
        # no vectors: BM25 within the filings the question names, primary statements pinned
        name = KEYWORD_CONFIG
        cfg = PipelineConfig(search=SearchConfig("keyword", ranker="bm25", scope="report", k=20, statements=True,
                                                 statement_docs=6, across_filings=True, per_doc=True),
                             prompt_version="v0.5", cache_context=True, max_context_tokens=40000)
    else:
        from eval.configs import pipeline_config
        name = "v3-fixed-k20-haiku55"
        cfg = pipeline_config(name)
        if settings.llm != "stub":
            from app.retrieval.expand import QueryExpander
            expander = QueryExpander(llm)
        else:
            cfg = replace(cfg, search=replace(cfg.search, expand=False))
    fixed = Runtime(llm=llm, config_name=name, config=cfg, orchestration="fixed", embedder=embedder,
                    expander=expander, use_cache=settings.cache, spans=spans)
    agent = replace(fixed, config_name=name + "+agent", orchestration="agent", expander=None)
    return {"fixed": fixed, "agent": agent}
