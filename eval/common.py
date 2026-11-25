"""Shared pieces of the evaluation scripts: run provenance, gold-evidence
matching, embedder selection, run bookkeeping in the database."""

from __future__ import annotations

import collections
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from app.db.client import Database
from app.retrieval.embedder import Embedder
from app.validation.citations import quote_in_text
from app.validation.citations import tokens as cite_tokens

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


def load_testset(path: Path, split: str | None = None) -> tuple[list[dict[str, Any]], str]:
    """Questions (optionally only one split) and the sha256 of the whole file."""
    raw = path.read_bytes()
    rows = [json.loads(l) for l in raw.decode("utf-8").splitlines() if l.strip()]
    if split:
        rows = [r for r in rows if r.get("split") == split]
    return rows, hashlib.sha256(raw).hexdigest()


def corpus_version(manifest: Path) -> str:
    return str(json.loads(manifest.read_text(encoding="utf-8"))["corpus_version"])


def covers(doc_key: str, page_start: int | None, page_end: int | None, evidence: dict[str, Any]) -> bool:
    """Page-level match: same document and the evidence page lies in the chunk's page range."""
    if evidence.get("whole_document"):          # the evidence is the document itself (one-page documents)
        return doc_key == evidence["doc"]
    page = evidence.get("page")
    return (doc_key == evidence["doc"] and page is not None and page_start is not None and page_end is not None
            and page_start <= page <= page_end)


def _shingles(tokens: list[str], n: int = 3) -> list[tuple[str, ...]]:
    if len(tokens) < n:
        return [tuple(tokens)] if tokens else []
    return [tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]


def _containment(part: list[str], whole: list[str]) -> float:
    """Share of `part`'s word 3-grams (with multiplicity) that also occur in
    `whole`.  3-grams, not single words: half the words of any English sentence
    are in any 400-word chunk, so single-word overlap matches everything."""
    a, b = _shingles(part), _shingles(whole)
    if not a:
        return 0.0
    have = collections.Counter(b)
    need = collections.Counter(a)
    return sum(min(n, have[t]) for t, n in need.items()) / len(a)


PASSAGE_THRESHOLD = 0.5        # share of the evidence text that must be inside one chunk
PART_OF_EVIDENCE = 0.8         # ... or share of the chunk that lies inside a longer evidence text


def passage_covers(doc_key: str, page_start: int | None, page_end: int | None, text: str,
                   evidence: dict[str, Any]) -> bool:
    """Passage-level match: does this chunk hold the evidence itself, not just
    share a page with it?

    * `quote`      - the quote is a contiguous run of the chunk's words;
    * `contains`   - every listed string occurs in the chunk;
    * `evidence_text` (FinanceBench's annotated sentence, paragraph or page) -
      at least half of its word 3-grams are in the chunk, or the chunk sits on the
      evidence page and at least 80% of the chunk's 3-grams are in the evidence
      (an evidence text longer than one chunk);
    * none of these - falls back to the page-level match.
    """
    if doc_key != evidence["doc"]:
        return False
    if evidence.get("quote"):
        return quote_in_text(evidence["quote"], text)[0]
    if evidence.get("contains"):
        folded = " ".join(text.casefold().split())
        return all(" ".join(str(c).casefold().split()) in folded for c in evidence["contains"])
    if evidence.get("evidence_text"):
        ev, ch = cite_tokens(evidence["evidence_text"]), cite_tokens(text)
        if _containment(ev, ch) >= PASSAGE_THRESHOLD:
            return True
        # the chunk is a piece of a longer evidence text; with a page number it must also be on that page
        on_page = evidence.get("page") is None or covers(doc_key, page_start, page_end, evidence)
        return on_page and len(ch) >= 30 and _containment(ch, ev) >= PART_OF_EVIDENCE
    return covers(doc_key, page_start, page_end, evidence)


def evidence_ranks(ranked: list[tuple[str, int | None, int | None]], gold: list[dict[str, Any]]) -> list[int | None]:
    """Page level.  For each gold evidence item, the 1-based rank of the first
    retrieved chunk that covers it (None if none does).  ranked: (doc_key, page_start, page_end)."""
    out: list[int | None] = []
    for e in gold:
        out.append(next((i for i, (d, a, b) in enumerate(ranked, start=1) if covers(d, a, b, e)), None))
    return out


def passage_ranks(ranked: list[tuple[str, int | None, int | None, str]], gold: list[dict[str, Any]]) -> list[int | None]:
    """Passage level.  ranked: (doc_key, page_start, page_end, chunk text)."""
    out: list[int | None] = []
    for e in gold:
        out.append(next((i for i, (d, a, b, t) in enumerate(ranked, start=1) if passage_covers(d, a, b, t, e)), None))
    return out


def answer_key_rank(ranked: list[tuple[str, str]], question: dict[str, Any]) -> int | None:
    """Rank of the first chunk that holds the answer itself.  ranked: (doc_key, chunk text).

    `answer_keys` is a list of alternatives, each a list of strings; a chunk holds the
    answer when it comes from a gold-evidence document (or one listed in `answer_key_docs`,
    another filing that prints the same fact) and contains every string of one alternative (case and whitespace ignored, table pipes removed).  This complements the
    evidence-text match, which misses a table rendered differently from FinanceBench's
    PDF text and a neighbouring chunk that carries the same figure."""
    keys = question.get("answer_keys")
    if not keys:
        return None
    docs = {e["doc"] for e in question.get("gold_evidence", [])} | set(question.get("answer_key_docs", []))
    for i, (doc, text) in enumerate(ranked, start=1):
        if doc not in docs:
            continue
        folded = " ".join(text.replace("|", " ").split()).casefold()
        if any(all(" ".join(str(k).split()).casefold() in folded for k in alt) for alt in keys):
            return i
    return None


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
