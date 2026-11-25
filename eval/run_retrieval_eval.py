"""Retrieval evaluation: Recall@k of a retrieval configuration on a test set.

    python eval/run_retrieval_eval.py --testset eval/testset/v0.jsonl --config hybrid --embedder fastembed

Recall@k = share of answerable questions whose gold evidence is among the
top k chunks.  A chunk matches an evidence item when it belongs to the same
document and the evidence page lies within the chunk's page range.
"any": at least one evidence item is matched; "all": every one.

Two matching levels are reported.  "page": the chunk shares a page with the
evidence (what V0 reported; it over-counts when a page is split into several
chunks).  "passage": the chunk holds the evidence text itself - see
`eval.common.passage_covers`.  Passage level is the one to quote.

Each run is stored in `eval_runs` / `eval_results` with the git commit, the
test set's sha256 and the corpus version, and optionally written as JSON.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import Database, connect                      # noqa: E402
from app.retrieval.embedder import Embedder                       # noqa: E402
from app.retrieval.expand import EXPAND_PROMPT_VERSION, QueryExpander   # noqa: E402
from app.retrieval.keyword import load_companies                  # noqa: E402
from app.retrieval.search import search                           # noqa: E402
from eval.common import (answer_key_rank, corpus_version, evidence_ranks, load_testset, make_embedder,   # noqa: E402
                         passage_ranks, start_run)
from eval.configs import RETRIEVAL, needs_embedder, search_settings   # noqa: E402

KS = (5, 10, 20, 50)


def run(db: Database, testset_path: Path, config_name: str, corpus: str,
        embedder: Embedder | None, split: str | None = None,
        expander: QueryExpander | None = None) -> dict[str, Any]:
    cfg = replace(RETRIEVAL[config_name], k=max(KS))
    questions, testset_sha = load_testset(testset_path, split)
    companies = load_companies(db)
    per_question: list[dict[str, Any]] = []
    for q in questions:
        t0 = time.perf_counter()
        q_cfg = replace(cfg, docs=tuple(q["scope_docs"])) if q.get("scope_docs") else cfg     # the question names its filing
        found = search(db, q["question"], q_cfg, companies, embedder, expander=expander)
        ms = (time.perf_counter() - t0) * 1000
        hits = found.hits
        gold = q.get("gold_evidence", [])
        ranks = evidence_ranks([(h.doc_key, h.page_start, h.page_end) for h in hits], gold)
        pranks = passage_ranks([(h.doc_key, h.page_start, h.page_end, h.text) for h in hits], gold)
        got = [r for r in ranks if r is not None]
        pgot = [r for r in pranks if r is not None]
        per_question.append({
            "question_id": q["id"], "type": q["type"], "answerable": q["answerable"],
            "n_hits": len(hits), "evidence_ranks": ranks, "passage_ranks": pranks,
            "best_rank": min(got) if got else None,
            "worst_rank": max(got) if ranks and len(got) == len(ranks) else None,
            "best_passage_rank": min(pgot) if pgot else None,
            "has_answer_keys": bool(q.get("answer_keys")),
            "screened": bool(q.get("screened")),
            "answer_key_rank": answer_key_rank([(h.doc_key, h.text) for h in hits], q),
            "filters": {"tickers": found.applied.tickers, "fiscal_years": found.applied.fiscal_years,
                        "form_types": found.applied.form_types, "doc_keys": found.applied.doc_keys,
                        "year_relaxed": found.year_relaxed},
            "latency_ms": round(ms, 1),
            "top": [{"chunk_id": h.chunk_id, "doc": h.doc_key, "page": h.page_start, "type": h.chunk_type,
                     "score": round(h.score, 5)} for h in hits[:5]],
            "top_ids": [h.chunk_id for h in hits],
            "extra_queries": found.queries,
        })

    def recall(rows: list[dict[str, Any]], key: str) -> dict[str, float | None]:
        rows = [r for r in rows if r["answerable"] and r["evidence_ranks"]]
        if not rows:
            return {f"recall@{k}": None for k in KS}
        return {f"recall@{k}": round(sum(1 for r in rows if r[key] is not None and r[key] <= k) / len(rows), 4)
                for k in KS}

    answerable = [r for r in per_question if r["answerable"]]
    keyed = [r for r in answerable if r["has_answer_keys"]]
    summary: dict[str, Any] = {
        "n_questions": len(per_question), "n_answerable": len(answerable),
        "passage": recall(per_question, "best_passage_rank"),
        "any": recall(per_question, "best_rank"), "all": recall(per_question, "worst_rank"),
        "by_type_passage": {t: {"n": sum(1 for r in answerable if r["type"] == t),
                                **recall([r for r in per_question if r["type"] == t], "best_passage_rank")}
                            for t in sorted({r["type"] for r in answerable})},
        "by_type_any": {t: {"n": sum(1 for r in answerable if r["type"] == t),
                            **recall([r for r in per_question if r["type"] == t], "best_rank")}
                        for t in sorted({r["type"] for r in answerable})},
        # same questions, other yardstick: a top-k chunk contains the answer strings (dev questions only)
        "answer_keys": {"n": len(keyed), **recall(keyed, "answer_key_rank")},
        "by_type_answer_keys": {t: {"n": sum(1 for r in keyed if r["type"] == t),
                                    **recall([r for r in keyed if r["type"] == t], "answer_key_rank")}
                                for t in sorted({r["type"] for r in keyed})},
        # without the questions set aside by eval/testset/v1_screening.json
        "answer_keys_without_screened": {"n": sum(1 for r in keyed if not r["screened"]),
                                         **recall([r for r in keyed if not r["screened"]], "answer_key_rank")},
        "passage_without_screened": {"n": sum(1 for r in answerable if not r["screened"]),
                                     **recall([r for r in answerable if not r["screened"]], "best_passage_rank")},
        "unanswerable_with_zero_hits": sum(1 for r in per_question if not r["answerable"] and r["n_hits"] == 0),
        "n_unanswerable": sum(1 for r in per_question if not r["answerable"]),
        "median_latency_ms": sorted(r["latency_ms"] for r in per_question)[len(per_question) // 2],
    }
    settings = {**search_settings(config_name), "k": cfg.k}
    emb_name = embedder.name if (embedder is not None and needs_embedder(config_name)) else None
    _, run_id, sha, dirty = start_run(
        db, config_name=config_name, retrieval_mode=cfg.mode, k=max(KS), params=settings, llm=None,
        embedding_model=emb_name, prompt_version=None, orchestration=None, testset_name=testset_path.name,
        testset_sha=testset_sha, corpus=corpus, summary={**summary, "split": split})
    db.copy_rows("eval_results", ["run_id", "question_id", "metrics"],
                 ([run_id, r["question_id"], r] for r in per_question))
    return {"run_id": run_id, "config": config_name, "settings": settings, "embedding_model": emb_name,
            "git_sha": sha, "git_dirty": dirty, "testset": testset_path.name, "testset_sha256": testset_sha,
            "corpus_version": corpus, "db_backend": db.backend, "summary": summary,
            "per_question": per_question}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", required=True)
    ap.add_argument("--config", required=True, choices=sorted(RETRIEVAL), action="append")
    ap.add_argument("--embedder", default="none", choices=["none", "fastembed", "hashing"])
    ap.add_argument("--corpus-manifest", default=str(ROOT / "corpus" / "v0.json"))
    ap.add_argument("--split", help="evaluate only questions of this split (dev | holdout)")
    ap.add_argument("--out-dir")
    args = ap.parse_args()
    corpus = corpus_version(Path(args.corpus_manifest))
    db = connect()
    embedder = make_embedder(args.embedder)
    failed: list[str] = []
    expander: QueryExpander | None = None
    if any(RETRIEVAL[name].expand for name in args.config):
        try:        # the query-writing model; without a key those configurations fail one by one below
            from app.llm.client import AnthropicClient
            expander = QueryExpander(AnthropicClient("claude-haiku-5-5"))
        except Exception as exc:
            print(f"no model client for query expansion: {type(exc).__name__}: {exc}")
    for name in args.config:
        try:
            result = run(db, Path(args.testset), name, corpus, embedder, args.split, expander)
        except Exception as exc:        # one broken configuration (a model that cannot be loaded) must not lose the others
            failed.append(name)
            print(f"{name:26s} FAILED: {type(exc).__name__}: {str(exc)[:600]}")
            if args.out_dir:
                Path(args.out_dir).mkdir(parents=True, exist_ok=True)
                (Path(args.out_dir) / f"retrieval_{Path(args.testset).stem}_{name}.FAILED.txt").write_text(
                    f"{type(exc).__name__}: {exc}\n", encoding="utf-8")
            try:
                db.execute("ROLLBACK")
            except Exception:
                pass
            continue
        result["split"] = args.split
        s = result["summary"]
        print(f"{name:26s} run_id={result['run_id']} n_answerable={s['n_answerable']} passage={s['passage']} "
              f"page={s['any']}")
        for t, v in s["by_type_passage"].items():
            print(f"    {t:8s} passage {v}")
        for t, v in s["by_type_answer_keys"].items():
            print(f"    {t:8s} answer keys {v}")
        print(f"    unanswerable with zero hits: {s['unanswerable_with_zero_hits']}/{s['n_unanswerable']}  "
              f"median latency {s['median_latency_ms']} ms")
        if args.out_dir:
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"retrieval_{Path(args.testset).stem}_{name}.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8")
    if expander is not None:
        usage = {"model": "claude-haiku-5-5", "prompt_version": EXPAND_PROMPT_VERSION, "calls": expander.calls,
                 "unusable_replies": expander.failures, "tokens_in": expander.tokens_in,
                 "tokens_out": expander.tokens_out, "cost_usd": round(expander.cost_usd, 6)}
        print("query expansion:", json.dumps(usage))
        if args.out_dir:
            (Path(args.out_dir) / f"query_expansions_{Path(args.testset).stem}.json").write_text(
                json.dumps({"usage": usage, "queries": expander.cache}, indent=2, ensure_ascii=False), encoding="utf-8")
    db.close()
    if failed:
        print("configurations that failed:", ", ".join(failed))
    return 0 if len(failed) < len(args.config) else 1


if __name__ == "__main__":
    sys.exit(main())
