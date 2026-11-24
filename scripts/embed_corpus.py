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
from app.retrieval.vector import embed_missing     # noqa: E402
from eval.common import make_embedder              # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedder", default="fastembed", choices=["fastembed", "hashing"])
    args = ap.parse_args()
    db = connect()
    embedder = make_embedder(args.embedder)
    assert embedder is not None
    t0 = time.time()
    n = embed_missing(db, embedder)
    done = db.query("SELECT count(*) AS n, count(embedding) AS with_embedding FROM chunks")[0]
    print(f"embedded {n} chunks with {embedder.name} in {time.time() - t0:.1f}s; table now: {done}")
    db.close()
    return 0 if done["n"] == done["with_embedding"] else 1


if __name__ == "__main__":
    sys.exit(main())
