"""Retrieval evaluation: Recall@k of a retrieval configuration on a test set.

    python eval/run_retrieval_eval.py --testset eval/testset/v0.jsonl --config keyword-filtered

Recall@k = share of answerable questions whose gold evidence is among the
top k chunks.  A chunk matches an evidence item when it belongs to the same
document and the evidence page lies within the chunk's page range.
"any": at least one evidence item is matched; "all": every one.

Each run is stored in `eval_runs` / `eval_results` with the git commit, the
test set's sha256 and the corpus version, and optionally written as JSON.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import Database, connect                      # noqa: E402
from app.retrieval.filters import QueryFilters, parse_query       # noqa: E402
from app.retrieval.keyword import Hit, keyword_search, load_companies   # noqa: E402

KS = (5, 10, 20)

CONFIGS: dict[str, dict[str, Any]] = {
    # name -> retrieval settings
    "keyword-nofilter": {"retrieval_mode": "keyword", "filters": False, "normalization": 1},
    "keyword-filtered": {"retrieval_mode": "keyword", "filters": True, "normalization": 1},
    "keyword-filtered-norm0": {"retrieval_mode": "keyword", "filters": True, "normalization": 0},
}


def git_state() -> tuple[str, bool]:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True,
                                    text=True, check=True).stdout.strip())
        return sha, dirty
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown", True


def evidence_rank(hits: list[Hit], evidence: dict[str, Any]) -> int | None:
    """1-based rank of the first chunk covering this evidence item, or None."""
    for rank, h in enumerate(hits, start=1):
        if h.doc_key == evidence["doc"] and h.page_start is not None and h.page_end is not None \
                and h.page_start <= evidence["page"] <= h.page_end:
            return rank
    return None


def run(db: Database, testset_path: Path, config_name: str, corpus_version: str) -> dict[str, Any]:
    cfg = CONFIGS[config_name]
    questions = [json.loads(l) for l in testset_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    companies = load_companies(db)
    kmax = max(KS)
    per_question: list[dict[str, Any]] = []
    for q in questions:
        filters = parse_query(q["question"], companies) if cfg["filters"] else QueryFilters()
        t0 = time.perf_counter()
        hits = keyword_search(db, q["question"], k=kmax, filters=filters if cfg["filters"] else None,
                              normalization=cfg["normalization"])
        ms = (time.perf_counter() - t0) * 1000
        ranks = [evidence_rank(hits, e) for e in q.get("gold_evidence", [])]
        found = [r for r in ranks if r is not None]
        per_question.append({
            "question_id": q["id"], "type": q["type"], "answerable": q["answerable"],
            "n_hits": len(hits), "evidence_ranks": ranks,
            "best_rank": min(found) if found else None,
            "worst_rank": max(found) if ranks and len(found) == len(ranks) else None,
            "filters": {"tickers": filters.tickers, "fiscal_years": filters.fiscal_years,
                        "form_types": filters.form_types},
            "latency_ms": round(ms, 1),
            "top": [{"chunk_id": h.chunk_id, "doc": h.doc_key, "page": h.page_start, "type": h.chunk_type,
                     "score": round(h.score, 5)} for h in hits[:5]],
        })

    def recall(rows: list[dict[str, Any]], key: str) -> dict[str, float | None]:
        rows = [r for r in rows if r["answerable"] and r["evidence_ranks"]]
        if not rows:
            return {f"recall@{k}": None for k in KS}
        return {f"recall@{k}": round(sum(1 for r in rows if r[key] is not None and r[key] <= k) / len(rows), 4)
                for k in KS}

    answerable = [r for r in per_question if r["answerable"]]
    summary: dict[str, Any] = {
        "n_questions": len(per_question), "n_answerable": len(answerable),
        "any": recall(per_question, "best_rank"), "all": recall(per_question, "worst_rank"),
        "by_type_any": {t: {"n": sum(1 for r in answerable if r["type"] == t),
                            **recall([r for r in per_question if r["type"] == t], "best_rank")}
                        for t in sorted({r["type"] for r in answerable})},
        "unanswerable_with_zero_hits": sum(1 for r in per_question if not r["answerable"] and r["n_hits"] == 0),
        "n_unanswerable": sum(1 for r in per_question if not r["answerable"]),
        "median_latency_ms": sorted(r["latency_ms"] for r in per_question)[len(per_question) // 2],
    }

    sha, dirty = git_state()
    testset_sha = hashlib.sha256(testset_path.read_bytes()).hexdigest()
    db.execute(
        "INSERT INTO model_configs (name, retrieval_mode, k, params) VALUES (%(n)s::text, %(m)s::text, "
        "%(k)s::int, %(p)s::jsonb) ON CONFLICT (name) DO UPDATE SET params = EXCLUDED.params",
        {"n": config_name, "m": cfg["retrieval_mode"], "k": kmax, "p": cfg})
    cfg_id = db.query("SELECT id FROM model_configs WHERE name = %(n)s::text", {"n": config_name})[0]["id"]
    run_id = db.query(
        "INSERT INTO eval_runs (model_config_id, git_sha, git_dirty, testset, testset_sha256, corpus_version, "
        "summary) VALUES (%(c)s::bigint, %(sha)s::text, %(dirty)s::boolean, %(t)s::text, %(ts)s::text, "
        "%(cv)s::text, %(s)s::jsonb) RETURNING id",
        {"c": cfg_id, "sha": sha, "dirty": dirty, "t": testset_path.name, "ts": testset_sha,
         "cv": corpus_version, "s": summary})[0]["id"]
    db.copy_rows("eval_results", ["run_id", "question_id", "metrics"],
                 ([run_id, r["question_id"], r] for r in per_question))
    return {"run_id": run_id, "config": config_name, "settings": cfg, "git_sha": sha, "git_dirty": dirty,
            "testset": testset_path.name, "testset_sha256": testset_sha, "corpus_version": corpus_version,
            "db_backend": db.backend, "summary": summary, "per_question": per_question}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", required=True)
    ap.add_argument("--config", required=True, choices=sorted(CONFIGS), action="append")
    ap.add_argument("--corpus-manifest", default=str(ROOT / "corpus" / "v0.json"))
    ap.add_argument("--out-dir")
    args = ap.parse_args()
    corpus_version = json.loads(Path(args.corpus_manifest).read_text(encoding="utf-8"))["corpus_version"]
    db = connect()
    for name in args.config:
        result = run(db, Path(args.testset), name, corpus_version)
        s = result["summary"]
        print(f"{name:26s} run_id={result['run_id']} n_answerable={s['n_answerable']} any={s['any']} "
              f"all={s['all']}")
        for t, v in s["by_type_any"].items():
            print(f"    {t:8s} {v}")
        print(f"    unanswerable with zero hits: {s['unanswerable_with_zero_hits']}/{s['n_unanswerable']}  "
              f"median latency {s['median_latency_ms']} ms")
        if args.out_dir:
            out = Path(args.out_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"retrieval_{Path(args.testset).stem}_{name}.json").write_text(
                json.dumps(result, indent=2), encoding="utf-8")
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
