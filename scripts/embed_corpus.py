"""Embed every chunk that has no embedding from the configured model yet.

    python scripts/embed_corpus.py [--embedder fastembed]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.client import connect                 # noqa: E402
from app.retrieval.vector import EmbeddingCache, embed_missing, embed_windows     # noqa: E402
from eval.common import make_embedder              # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", default="fastembed", choices=["fastembed", "hashing"])
    ap.add_argument("--cache", help="file to read cached vectors from and add new ones to")
    ap.add_argument("--windows", action="store_true",
                    help="also create and embed sentence windows of the text chunks (migration 0004)")
    args = ap.parse_args()
    db = connect()
    embedder = make_embedder(args.embedder)
    assert embedder is not None
    t0 = time.time()
    cache = EmbeddingCache(args.cache) if args.cache else None
    n = embed_missing(db, embedder, cache=cache, progress=True)
    if cache is not None:
        print(f"embedding cache: {cache.hits} reused, {cache.misses} computed")
    if args.windows:
        t1 = time.time()
        w = embed_windows(db, embedder, cache=cache, progress=True)
        print(f"sentence windows: {w} in {time.time() - t1:.1f}s; table now: "
              f"{db.query('SELECT count(*) AS n, count(DISTINCT chunk_id) AS chunks FROM chunk_windows')[0]}")
    done = db.query("SELECT count(*) AS n, count(embedding) AS with_embedding FROM chunks")[0]
    print(f"embedded {n} chunks with {embedder.name} in {time.time() - t0:.1f}s; table now: {done}")
    db.close()
    return 0 if done["n"] == done["with_embedding"] else 1


if __name__ == "__main__":
    sys.exit(main())
