"""Shared pieces of the evaluation scripts: run provenance, gold-evidence
matching, embedder selection, run bookkeeping in the database."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from app.db.client import Database
from app.retrieval.embedder import Embedder

ROOT = Path(__file__).resolve().parents[1]


def git_state() -> tuple[str, bool]:
    try:
        sha = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True,
                                    text=True, check=True).stdout.strip())
        return sha, dirty
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown", True


def load_testset(path: Path) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    return ([json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()],
            hashlib.sha256(raw).hexdigest())


def corpus_version(manifest: Path) -> str:
    return str(json.loads(manifest.read_text(encoding="utf-8"))["corpus_version"])


def covers(doc_key: str, page_start: int | None, page_end: int | None, evidence: dict[str, Any]) -> bool:
    return (doc_key == evidence["doc"] and page_start is not None and page_end is not None
            and page_start <= evidence["page"] <= page_end)


def evidence_ranks(ranked: list[tuple[str, int | None, int | None]], gold: list[dict[str, Any]]) -> list[int | None]:
    """For each gold evidence item, the 1-based rank of the first retrieved
    chunk that covers it (None if none does).  ranked: (doc_key, page_start, page_end)."""
    out: list[int | None] = []
    for e in gold:
        out.append(next((i for i, (d, a, b) in enumerate(ranked, start=1) if covers(d, a, b, e)), None))
    return out


def make_embedder(kind: str) -> Embedder | None:
    if kind == "none":
        return None
    if kind == "hashing":
        from app.retrieval.embedder import HashingEmbedder
        return HashingEmbedder()
    if kind == "fastembed":
        from app.retrieval.embedder import FastEmbedEmbedder
        return FastEmbedEmbedder()
    raise ValueError(f"unknown embedder {kind!r}")


def start_run(db: Database, *, config_name: str, retrieval_mode: str, k: int, params: dict[str, Any],
              llm: str | None, embedding_model: str | None, prompt_version: str | None,
              orchestration: str | None, testset_name: str, testset_sha: str, corpus: str,
              summary: dict[str, Any]) -> tuple[int, int, str, bool]:
    db.execute(
        "INSERT INTO model_configs (name, llm, embedding_model, retrieval_mode, k, prompt_version, "
        "orchestration, params) VALUES (%(n)s::text, %(llm)s::text, %(emb)s::text, %(m)s::text, %(k)s::int, "
        "%(pv)s::text, %(orch)s::text, %(p)s::jsonb) ON CONFLICT (name) DO UPDATE SET llm = EXCLUDED.llm, "
        "embedding_model = EXCLUDED.embedding_model, retrieval_mode = EXCLUDED.retrieval_mode, k = EXCLUDED.k, "
        "prompt_version = EXCLUDED.prompt_version, orchestration = EXCLUDED.orchestration, params = EXCLUDED.params",
        {"n": config_name, "llm": llm, "emb": embedding_model, "m": retrieval_mode, "k": k,
         "pv": prompt_version, "orch": orchestration, "p": params})
    cfg_id = db.query("SELECT id FROM model_configs WHERE name = %(n)s::text", {"n": config_name})[0]["id"]
    sha, dirty = git_state()
    run_id = db.query(
        "INSERT INTO eval_runs (model_config_id, git_sha, git_dirty, testset, testset_sha256, corpus_version, "
        "summary) VALUES (%(c)s::bigint, %(sha)s::text, %(dirty)s::boolean, %(t)s::text, %(ts)s::text, "
        "%(cv)s::text, %(s)s::jsonb) RETURNING id",
        {"c": cfg_id, "sha": sha, "dirty": dirty, "t": testset_name, "ts": testset_sha, "cv": corpus,
         "s": summary})[0]["id"]
    return cfg_id, run_id, sha, dirty
