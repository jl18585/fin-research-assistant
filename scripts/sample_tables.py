"""Draw a seeded random sample of numeric table chunks for manual inspection
(acceptance check V0-3).  Prints each chunk next to the raw text of its page so
a reviewer can compare rows, column heads and the unit caption.

    python scripts/sample_tables.py --raw data/raw --n 10 --seed 20261123 > tables_sample.md
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.client import connect    # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--seed", type=int, default=20261123)
    ap.add_argument("--max-chars", type=int, default=100000)
    args = ap.parse_args()
    import pdfplumber

    db = connect()
    rows = db.query(
        "SELECT c.id, d.doc_key, c.page_start, c.section, c.meta, c.text FROM chunks c "
        "JOIN documents d ON d.id = c.document_id "
        "WHERE c.chunk_type = 'table' AND (c.meta->>'numeric')::boolean AND d.source_format = 'pdf' "
        "ORDER BY d.doc_key, c.seq")
    rows.sort(key=lambda r: (r["doc_key"], r["id"]))
    sample = random.Random(args.seed).sample(rows, args.n)
    print(f"# Table sample: {args.n} of {len(rows)} numeric table chunks, seed {args.seed}\n")
    for i, r in enumerate(sample, 1):
        m = r["meta"]
        print(f"## {i}. {r['doc_key']} page {r['page_start']} (chunk {r['id']})\n")
        print(f"- section: {r['section']}\n- unit: {m.get('unit')} | source: {m.get('unit_source')} | "
              f"caption: {m.get('unit_caption')}\n- header recovered: {m.get('has_header')} | "
              f"{m.get('n_rows')} rows x {m.get('n_cols')} cols\n")
        print("### Chunk\n\n```\n" + r["text"][: args.max_chars] + "\n```\n")
        with pdfplumber.open(str(Path(args.raw) / f"{r['doc_key']}.pdf")) as pdf:
            raw = pdf.pages[r["page_start"] - 1].extract_text() or ""
        print("### Raw page text\n\n```\n" + raw[: args.max_chars] + "\n```\n")


if __name__ == "__main__":
    main()
