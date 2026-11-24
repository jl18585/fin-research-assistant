"""Named experiment configurations.  A result is always reported under the
name of the configuration that produced it; changing a setting means adding a
name, not editing one."""

from __future__ import annotations

import dataclasses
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
    # V1: the filings a question is about are resolved first (annual report for a fiscal year, ...)
    "keyword-bm25-report": SearchConfig("keyword", ranker="bm25", scope="report"),
    "vector-report": SearchConfig("vector", scope="report"),
    "hybrid-bm25-rrf10-report": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report"),
    # V1: cross-encoder second stage over the first 50 hybrid results
    "hybrid-bm25-report-rr-minilm6": SearchConfig("hybrid", ranker="bm25", scope="report", rerank="minilm-l6"),
    "hybrid-bm25-report-rr-minilm12": SearchConfig("hybrid", ranker="bm25", scope="report", rerank="minilm-l12"),
    "hybrid-bm25-report-rr-bge": SearchConfig("hybrid", ranker="bm25", scope="report", rerank="bge-base"),
    "hybrid-bm25-report-rr-jina": SearchConfig("hybrid", ranker="bm25", scope="report", rerank="jina-turbo"),
    "hybrid-bm25-rr-minilm12": SearchConfig("hybrid", ranker="bm25", rerank="minilm-l12"),
    # V1: sentence-window embeddings next to the chunk embeddings (needs scripts/embed_corpus.py --windows)
    "vector-report-win": SearchConfig("vector", scope="report", dense="window"),
    "hybrid-bm25-rrf10-report-win": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report", dense="window"),
    "hybrid-bm25-report-win": SearchConfig("hybrid", ranker="bm25", scope="report", dense="window"),
    # V1: three more queries written by the model, every ranking fused (app.retrieval.expand)
    "keyword-bm25-report-x": SearchConfig("keyword", ranker="bm25", scope="report", expand=True, rrf_k=10),
    "hybrid-bm25-rrf10-report-x": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report", expand=True),
    # V2: the same, with the scoped filing's three primary statements put in front of the ranked chunks
    "hybrid-bm25-rrf10-report-x-st": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report", expand=True,
                                                  statements=True),
    "keyword-bm25-report-st": SearchConfig("keyword", ranker="bm25", scope="report", statements=True),
    # V3: questions that need several filings.  Comparative years and fourth quarters are scoped to the
    # filings that print them, ranked chunks are taken from the filings in turn, statements of up to six filings
    "hybrid-bm25-rrf10-report-x-st-multi": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report", expand=True,
                                                        statements=True, statement_docs=6, across_filings=True, per_doc=True),
    "keyword-bm25-report-st-multi": SearchConfig("keyword", ranker="bm25", scope="report", statements=True,
                                                 statement_docs=6, across_filings=True, per_doc=True),
    "hybrid-bm25-rrf10-report-win-x": SearchConfig("hybrid", ranker="bm25", rrf_k=10, scope="report", dense="window",
                                                   expand=True),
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
    # V1 (EDGAR corpus): filings resolved per question; 10 or 30 chunks of context
    "v1-bm25report-haiku55": {"retrieval": "keyword-bm25-report", "llm": "claude-haiku-5-5", "validate": True,
                              "prompt": "v0.2"},
    "v1-hybridreport-haiku55": {"retrieval": "hybrid-bm25-rrf10-report", "llm": "claude-haiku-5-5", "validate": True,
                                "prompt": "v0.2"},
    "v1-hybridreport-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report", "llm": "claude-haiku-5-5",
                                    "validate": True, "prompt": "v0.2", "k": 30},
    "v1-hybridreportwin-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-win", "llm": "claude-haiku-5-5",
                                   "validate": True, "prompt": "v0.2"},
    "v1-hybridreportx-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x", "llm": "claude-haiku-5-5",
                                 "validate": True, "prompt": "v0.2"},
    "v1-hybridreportx-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x", "llm": "claude-haiku-5-5",
                                     "validate": True, "prompt": "v0.2", "k": 30},
    # V2: the same retrieval and model; prompt v0.3 lets the model ask the program for calculations
    "v2-calc-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x", "llm": "claude-haiku-5-5",
                            "validate": True, "prompt": "v0.3", "k": 30},
    "v2-calc4-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x", "llm": "claude-haiku-5-5",
                             "validate": True, "prompt": "v0.4", "k": 30},
    "v2-calc4st-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x-st", "llm": "claude-haiku-5-5",
                               "validate": True, "prompt": "v0.4", "k": 30},
    "v2-calc5st-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x-st", "llm": "claude-haiku-5-5",
                               "validate": True, "prompt": "v0.5", "k": 30},
    # V3: questions that need several filings.  The two orchestrations share the model, the prompt rules
    # (v0.5), the search and compute tools, the validator and prompt caching.
    "v3-fixed-k20-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x-st-multi", "llm": "claude-haiku-5-5",
                             "validate": True, "prompt": "v0.5", "k": 20, "cache": True, "max_context_tokens": 40000},
    "v3-agent-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-x-st-multi", "llm": "claude-haiku-5-5",
                         "validate": True, "prompt": "v0.5", "k": 20, "cache": True, "orchestration": "agent"},
    # the V2 configuration with prompt caching: the system prompt across questions, the excerpts
    # across the calls of one question (code after the three fixes of aa2bd10)
    "v2-calc5st-k30-haiku55-cache": {"retrieval": "hybrid-bm25-rrf10-report-x-st", "llm": "claude-haiku-5-5",
                                     "validate": True, "prompt": "v0.5", "k": 30, "cache": True},
    "v1-hybridreportwinx-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-win-x", "llm": "claude-haiku-5-5",
                                    "validate": True, "prompt": "v0.2"},
    "v1-hybridreportwinx-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-win-x", "llm": "claude-haiku-5-5",
                                        "validate": True, "prompt": "v0.2", "k": 30},
    "v1-hybridreportwin-k30-haiku55": {"retrieval": "hybrid-bm25-rrf10-report-win", "llm": "claude-haiku-5-5",
                                       "validate": True, "prompt": "v0.2", "k": 30},
}


def needs_embedder(retrieval_name: str) -> bool:
    return RETRIEVAL[retrieval_name].mode != "keyword"


def search_settings(name: str) -> dict[str, Any]:
    return dataclasses.asdict(RETRIEVAL[name])


def pipeline_config(name: str, k: int = 10) -> PipelineConfig:
    p = PIPELINES[name]
    base = RETRIEVAL[p["retrieval"]]
    return PipelineConfig(search=dataclasses.replace(base, k=p.get("k", k)), validate=p["validate"],
                          prompt_version=p.get("prompt", DEFAULT_PROMPT_VERSION), cache_context=bool(p.get("cache")),
                          max_context_tokens=p.get("max_context_tokens", PipelineConfig().max_context_tokens))
