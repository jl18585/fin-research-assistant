"""Named experiment configurations.  A result is always reported under the
name of the configuration that produced it; changing a setting means adding a
name, not editing one."""

from __future__ import annotations

from typing import Any

from app.orchestration.fixed_pipeline import DEFAULT_PROMPT_VERSION, PipelineConfig
from app.retrieval.search import SearchConfig

RETRIEVAL: dict[str, SearchConfig] = {
    # V0a baselines (kept as first measured: no year relaxation)
    "keyword-nofilter": SearchConfig("keyword", use_filters=False, normalization=1, relax_year=False),
    "keyword-filtered": SearchConfig("keyword", use_filters=True, normalization=1, relax_year=False),
    "keyword-filtered-norm0": SearchConfig("keyword", use_filters=True, normalization=0, relax_year=False),
    # current
    "keyword": SearchConfig("keyword"),
    "vector": SearchConfig("vector"),
    "hybrid": SearchConfig("hybrid"),
    # exploratory: plain RRF lets a chunk that is mediocre in both lists outrank one that is
    # first in a single list; these two weight the top of each list more
    "hybrid-rrf10": SearchConfig("hybrid", rrf_k=10),
    "hybrid-c20": SearchConfig("hybrid", candidates=20),
    # V1: BM25 instead of ts_rank for the keyword side (ts_rank has no IDF and collapses on 70 filings)
    "keyword-bm25": SearchConfig("keyword", ranker="bm25"),
    "keyword-bm25-nofilter": SearchConfig("keyword", ranker="bm25", use_filters=False),
    "hybrid-bm25": SearchConfig("hybrid", ranker="bm25"),
    "hybrid-bm25-rrf10": SearchConfig("hybrid", ranker="bm25", rrf_k=10),
    "vector-nofilter": SearchConfig("vector", use_filters=False),
    "hybrid-nofilter": SearchConfig("hybrid", use_filters=False),
}

PIPELINES: dict[str, dict[str, Any]] = {
    # name -> retrieval config, model, validation
    "fixed-keyword-haiku55": {"retrieval": "keyword", "llm": "claude-haiku-5-5", "validate": True},
    "fixed-hybrid-haiku55": {"retrieval": "hybrid", "llm": "claude-haiku-5-5", "validate": True},
    "fixed-hybridrrf10-haiku55": {"retrieval": "hybrid-rrf10", "llm": "claude-haiku-5-5", "validate": True},
    "fixed-hybridrrf10-haiku55-p02": {"retrieval": "hybrid-rrf10", "llm": "claude-haiku-5-5", "validate": True,
                                      "prompt": "v0.2"},
    "fixed-hybrid-haiku55-novalidate": {"retrieval": "hybrid", "llm": "claude-haiku-5-5", "validate": False},
}


def needs_embedder(retrieval_name: str) -> bool:
    return RETRIEVAL[retrieval_name].mode != "keyword"


def search_settings(name: str) -> dict[str, Any]:
    c = RETRIEVAL[name]
    return {"mode": c.mode, "use_filters": c.use_filters, "k": c.k, "candidates": c.candidates,
            "rrf_k": c.rrf_k, "normalization": c.normalization, "relax_year": c.relax_year}


def pipeline_config(name: str, k: int = 10) -> PipelineConfig:
    p = PIPELINES[name]
    base = RETRIEVAL[p["retrieval"]]
    return PipelineConfig(
        search=SearchConfig(base.mode, base.use_filters, k, base.candidates, base.rrf_k, base.normalization,
                            base.relax_year),
        validate=p["validate"], prompt_version=p.get("prompt", DEFAULT_PROMPT_VERSION))
