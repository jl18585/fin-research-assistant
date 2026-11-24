"""Print what was stored for documents of one source format: sections, the
first table chunks and an evenly spaced sample of text chunks.  For reviewing
a parser on a document that has no page images to compare against.

    python scripts/dump_document.py --format html --tables 8 --text 12
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.client import connect    # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--format", default="html")
    ap.add_argument("--tables", type=int, default=8)
    ap.add_argument("--text", type=int, default=12)
    args = ap.parse_args()
    db = connect()
    docs = db.query("SELECT id, doc_key, source_url, sha256, parse_stats FROM documents "
                    "WHERE source_format = %(f)s::text AND status = 'ready' ORDER BY doc_key", {"f": args.format})
    if not docs:
        print(f"no ready documents with source_format = {args.format}")
        return
    for d in sorted(docs, key=lambda r: r["doc_key"]):
        st = d["parse_stats"]
        print(f"# {d['doc_key']}\n\n- source: {d['source_url']}\n- sha256: {d['sha256']}")
        print("- stats: " + ", ".join(f"{k}={st[k]}" for k in st if k not in ("sections", "chunk_params")))
        print("- sections:")
        for s in st.get("sections", []):
            print(f"  - {s}")
        chunks = db.query("SELECT seq, section, chunk_type, para_start, para_end, n_tokens, meta, text FROM chunks "
                          "WHERE document_id = %(id)s::bigint ORDER BY seq", {"id": d["id"]})
        chunks.sort(key=lambda r: r["seq"])
        tables = [c for c in chunks if c["chunk_type"] == "table" and c["meta"].get("numeric")]
        step = max(1, len(tables) // max(args.tables, 1))
        print(f"\n## Numeric tables: {len(tables)} (showing every {step}th)\n")
        for c in tables[::step][: args.tables]:
            print(f"### seq {c['seq']} | {c['section']} | unit={c['meta'].get('unit')} ({c['meta'].get('unit_source')}) "
                  f"| {c['n_tokens']} tokens\n\n```\n{c['text'][:2500]}\n```\n")
        texts = [c for c in chunks if c["chunk_type"] == "text"]
        step = max(1, len(texts) // max(args.text, 1))
        print(f"## Text chunks: {len(texts)} (showing every {step}th)\n")
        for c in texts[::step][: args.text]:
            print(f"### seq {c['seq']} | {c['section']} | blocks {c['para_start']}-{c['para_end']} | {c['n_tokens']} tokens\n\n"
                  f"```\n{c['text'][:900]}\n```\n")


if __name__ == "__main__":
    main()
