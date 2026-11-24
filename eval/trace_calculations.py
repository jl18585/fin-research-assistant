"""Print calculations from accepted answers next to the table rows their inputs cite, for the
manual check of V2-3 (docs/version-plan.md).

    python eval/trace_calculations.py --answers answers_r1.json [--answers ...] --n 20 --seed 20261124

Needs the database the run used (same chunk ids): FRA_DATABASE_URL.  For every sampled calculation
it shows the question, the expression, the result the program printed, and for each input the
filing, the caption of the cited chunk, its header rows, and every row in which the value occurs.
The reader checks three things the validator cannot: that the row is the line item the input's
name says, that the column is the period the question asks about, and that the expression is the
metric the question asks for.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import connect    # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", action="append", required=True)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=20261124)
    args = ap.parse_args()
    pool = []
    for path in args.answers:
        for a in json.loads(Path(path).read_text(encoding="utf-8"))["per_question"]:
            if a["status"] != "answered":
                continue
            for c in a.get("calculations") or []:
                pool.append((Path(path).name, a, c))
    random.Random(args.seed).shuffle(pool)
    db = connect()
    for k, (name, a, c) in enumerate(pool[: args.n], start=1):
        print(f"\n=== {k}. {a['question_id']} ({name})\nQ: {a['question']}\n{c['label']} = {c['display']}   [{c['expression']}]")
        for i in c["inputs"]:
            rows = db.query("SELECT d.doc_key, c.text FROM chunks c JOIN documents d ON d.id = c.document_id "
                            "WHERE c.id = %(id)s::bigint", {"id": int(i["chunk_id"])})
            if not rows:
                print(f"  {i['name']} = {i['value']} {i['unit']}: chunk {i['chunk_id']} NOT FOUND")
                continue
            text = rows[0]["text"]
            lines = text.splitlines()
            head = [l for l in lines if not l.startswith("|")][:3]
            table = [l for l in lines if l.startswith("|") and not l.startswith("|---")]
            digits = re.sub(r"[^\d.,]", "", str(i["value"]))
            hits = [l for l in lines if re.search(rf"(?<![\d.,]){re.escape(digits)}(?!\d|[.,]\d)", l)]
            print(f"  {i['name']} = {i['value']} {i['unit']}   <- {rows[0]['doc_key']} chunk {i['chunk_id']}: {' / '.join(head)[:110]}")
            for l in table[:3]:
                print(f"       header: {l[:150]}")
            for l in hits[:3]:
                print(f"       row:    {l[:150]}")
            if not hits:
                print("       row:    (value not found as written)")
    print(f"\n{min(args.n, len(pool))} of {len(pool)} calculations shown")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
