"""Independent check of the parsed tables: is every XBRL fact of a filing found in
that filing's tables?

    python scripts/check_xbrl_against_tables.py [--out report.json]

For each row of `financial_facts` the value is written the ways a statement prints it
(millions or thousands with thousands separators; per-share values with two decimals;
negatives in parentheses or with a minus sign) and looked for, as a whole number token,
in the text of the filing's table chunks.  "Found" means the figure survived parsing
somewhere in the filing's tables; it does not prove the row label next to it is right.
A fact that is missing is listed: it is either a parsing loss or a value the filing
only tags inline in its prose.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import connect                 # noqa: E402


def printed_forms(value: Decimal, unit: str) -> list[str]:
    """How a statement may print this value (without sign)."""
    v = abs(value)
    if unit != "USD":                              # per-share and other ratios
        return list(dict.fromkeys([f"{v:.2f}", f"{v:,.2f}"]))
    forms: list[str] = []
    for scale in (Decimal(1_000_000), Decimal(1_000), Decimal(1)):
        q = v / scale
        if q == q.to_integral_value() and q >= 1:
            forms.append(f"{int(q):,}")
    return list(dict.fromkeys(forms))


def found(forms: list[str], tables_text: str) -> bool:
    return any(re.search(rf"(?<![\d,.]){re.escape(f)}(?![\d,]|\.\d)", tables_text) for f in forms)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    args = ap.parse_args()
    db = connect()
    tables: dict[int, str] = defaultdict(str)
    prose: dict[int, str] = defaultdict(str)
    for r in db.query("SELECT document_id, chunk_type, text FROM chunks ORDER BY id"):
        (tables if r["chunk_type"] == "table" else prose)[r["document_id"]] += "\n" + r["text"]
    facts = db.query("SELECT f.document_id, d.doc_key, f.concept, f.unit, f.period_start::text AS period_start, "
                     "f.period_end::text AS period_end, f.value::text AS value FROM financial_facts f "
                     "JOIN documents d ON d.id = f.document_id ORDER BY d.doc_key, f.concept, f.period_end")
    db.close()
    by_concept: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])      # facts, in tables, only in prose
    missing = []
    for f in facts:
        forms = printed_forms(Decimal(f["value"]), f["unit"])
        c = by_concept[f["concept"]]
        c[0] += 1
        if forms and found(forms, tables[f["document_id"]]):
            c[1] += 1
        elif forms and found(forms, prose[f["document_id"]]):
            c[2] += 1
        else:
            missing.append({k: f[k] for k in ("doc_key", "concept", "unit", "period_start", "period_end", "value")}
                           | {"looked_for": forms})
    total = [sum(c[i] for c in by_concept.values()) for i in range(3)]
    report = {"facts": total[0], "found_in_tables": total[1], "found_only_in_prose": total[2],
              "not_found": len(missing),
              "by_concept": {k: {"facts": v[0], "in_tables": v[1], "only_in_prose": v[2]} for k, v in sorted(by_concept.items())},
              "not_found_examples": missing[:40]}
    print(json.dumps({k: v for k, v in report.items() if k != "not_found_examples"}))
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
