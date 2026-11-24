"""Build the V3 test set (eval/testset/v3.jsonl): multi-document questions.

    FRA_DATABASE_URL=... python scripts/build_testset_v3.py [--seed 20261123] [--check-only]

Every answerable question needs figures from two or more filings.  The specification
(eval/testset/v3_multidoc.json) names each input by filing, never by value:

    ["x", filing, concept, k]         XBRL fact of that filing: the k-th most recent fiscal year
                                      (duration concepts) or balance sheet date (instant concepts)
    ["ytd", filing, concept, k]       year-to-date XBRL fact of a 10-Q (two or three quarters)
    ["r", filing, statement, row, c]  the c-th numeric cell of a row of a primary statement

The script reads the values, refuses to build when another filing of the same company reports a
different value for the same concept and period (a restatement would make the reference ambiguous),
checks that every XBRL input is printed in a table of its filing, computes the reference values,
and draws the development / held-out split with a fixed seed, alternating within each kind of
question.  The held-out half is run once, at V3 acceptance.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import re
import sys
from decimal import Decimal, getcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.db.client import connect                              # noqa: E402
from build_testset_v2 import _row_values, shown                # noqa: E402
from check_xbrl_against_tables import found, printed_forms     # noqa: E402

getcontext().prec = 40
TESTSET = ROOT / "eval/testset"
REVENUE = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax")


def load(db):
    facts = collections.defaultdict(list)
    for r in db.query("SELECT d.doc_key, d.ticker, f.concept, f.unit, f.period_start, f.period_end, f.value, "
                      "(f.period_end - f.period_start) AS days FROM financial_facts f "
                      "JOIN documents d ON d.id = f.document_id"):
        facts[r["doc_key"]].append(r)
    tables = {r["doc_key"]: r["text"] for r in db.query(
        "SELECT d.doc_key, string_agg(c.text, E'\\n') AS text FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.chunk_type = 'table' GROUP BY d.doc_key")}
    return facts, tables


def xbrl(facts, doc: str, concept: str, k: int, ytd: bool) -> dict:
    if doc not in facts:
        raise SystemExit(f"no XBRL facts for {doc}")
    names = REVENUE if concept == "Revenue" else (concept,)
    rows = []
    for name in names:
        rows = [f for f in facts[doc] if f["concept"] == name]
        if rows:
            break
    if ytd:
        rows = [f for f in rows if f["period_start"] is not None and 150 <= int(f["days"]) <= 290]
    elif any(f["period_start"] is None for f in rows):
        rows = [f for f in rows if f["period_start"] is None]
    else:
        rows = [f for f in rows if f["period_start"] is not None and 300 <= int(f["days"]) <= 380]
    ends = sorted({f["period_end"] for f in rows}, reverse=True)
    if k >= len(ends):
        raise SystemExit(f"{doc} {concept}: only {len(ends)} periods, asked for #{k}")
    picked = [f for f in rows if f["period_end"] == ends[k]]
    if len({str(f["value"]) for f in picked}) != 1:
        raise SystemExit(f"{doc} {concept} {ends[k]}: {len(picked)} different facts")
    fact = picked[0]
    # the same concept and period in another filing of the company must agree
    for other, items in facts.items():
        for g in items:
            if (other != doc and g["ticker"] == fact["ticker"] and g["concept"] == fact["concept"]
                    and g["period_end"] == fact["period_end"] and g["period_start"] == fact["period_start"]
                    and Decimal(str(g["value"])) != Decimal(str(fact["value"]))):
                raise SystemExit(f"{doc} {concept} {fact['period_end']}: {fact['value']} here, {g['value']} in {other} (restated)")
    return fact


def evaluate(expression: str, values: dict[str, Decimal]) -> Decimal:
    if not re.fullmatch(r"[A-Za-z0-9_ ()+\-*/.]+", expression):
        raise SystemExit(f"unexpected characters in {expression!r}")
    literals = re.sub(r"(?<![A-Za-z_\d.])(\d+(?:\.\d+)?)(?![\d.]*[A-Za-z_])", r"Decimal('\1')", expression)
    return Decimal(eval(literals, {"__builtins__": {}, "Decimal": Decimal, "abs": abs}, dict(values)))   # noqa: S307 - own spec


def display(value: Decimal, unit: str) -> tuple[Decimal, str, str]:
    if unit == "per_share":
        v = value.quantize(Decimal("0.01"))
        return v, "USD per share", f"${v}"
    return shown(value, unit)


def build(db, spec: dict, seed: int) -> list[dict]:
    facts, tables = load(db)
    own_period = {(r["ticker"], str(r["report_date"])): r["doc_key"] for r in db.query(
        "SELECT ticker, report_date, doc_key FROM documents WHERE form_type = '10-K'")}
    rows: list[dict] = []
    for q in spec["questions"]:
        values: dict[str, Decimal] = {}
        inputs, docs = [], []
        for name, ref in q["inputs"].items():
            kind, doc = ref[0], ref[1]
            if kind in ("x", "ytd"):
                fact = xbrl(facts, doc, ref[2], ref[3], kind == "ytd")
                value = Decimal(str(fact["value"]))
                forms = printed_forms(value, fact["unit"])
                if not found(forms, tables.get(doc, "")):
                    raise SystemExit(f"question {q['n']}, {name}: {value} is not printed in a table of {doc}")
                printed = next(x for x in forms if found([x], tables[doc]))
                # A comparative figure (fiscal 2020 read in the 2021 report) is also printed, with the same
                # value, in the report of its own year when the corpus has it; that filing is the evidence.
                home = own_period.get((fact["ticker"], str(fact["period_end"])))
                if kind == "x" and home and home != doc and found(forms, tables.get(home, "")):
                    doc = home
                inputs.append({"name": name, "doc": doc, "source": "xbrl", "concept": fact["concept"],
                               "period_start": None if fact["period_start"] is None else str(fact["period_start"]),
                               "period_end": str(fact["period_end"]), "value": str(value), "unit": fact["unit"], "printed": printed})
            else:
                cells, chunk_id, printed_row = _row_values(db, doc, ref[2], ref[3], 0)
                value = cells[ref[4]]
                printed = f"{abs(value) / Decimal(10) ** 6:,.0f}"
                inputs.append({"name": name, "doc": doc, "source": "statement row", "statement": ref[2], "row": ref[3],
                               "column": ref[4], "value": str(value), "unit": "USD", "printed": printed, "printed_row": printed_row})
            values[name] = value
            if doc not in docs:
                docs.append(doc)
        if len(docs) < 2:
            raise SystemExit(f"question {q['n']} uses one filing only")
        gold_values, parts = [], []
        for v in q["values"]:
            number, unit, text = display(evaluate(v["expr"], values), v["unit"])
            gold_values.append({"label": v["label"], "value": str(number), "unit": unit, "key": v["key"],
                                "entity": v.get("entity"), "expression": v["expr"]})
            parts.append(f"{v['label']}: {text}")
        ranking = None
        if q.get("rank"):
            ranked = sorted((gold_values[i] for i in q["rank"]), key=lambda g: Decimal(g["value"]), reverse=True)
            if len({g["value"] for g in ranked}) != len(ranked):
                raise SystemExit(f"question {q['n']}: tie in the ranking")
            ranking = [g["entity"] for g in ranked]
            parts.append("Order, highest first: " + ", ".join(ranking))
        if q.get("direction"):
            parts.append(f"Direction: {q['direction']}")
        rows.append({
            "id": f"v3-m{q['n']:02d}", "type": "multidoc", "kind": q["kind"], "needs_calculation": True,
            "question": q["question"], "companies": q["companies"], "answerable": True,
            "gold_answer": "; ".join(parts), "gold_values": gold_values, "gold_ranking": ranking,
            "gold_direction": q.get("direction"), "gold_inputs": inputs, "gold_docs": docs,
            "gold_evidence": [{"doc": i["doc"], "contains": [i["printed"]]} for i in inputs],
            "source": "self", "source_id": None,
            "reference_checked_against": "xbrl" if all(i["source"] == "xbrl" for i in inputs) else "filing table",
        })
    for u in spec["unanswerable"]:
        for phrase in u["check"]:
            # in the filings of the company the question names; the other party is not in the corpus at all
            hit = db.query("SELECT d.doc_key FROM chunks c JOIN documents d ON d.id = c.document_id "
                           "WHERE c.text ILIKE %(p)s::text AND d.ticker = ANY (%(t)s::text[]) LIMIT 1",
                           {"p": f"%{phrase}%", "t": u["companies"]})
            if hit:
                raise SystemExit(f"unanswerable question {u['n']}: {phrase!r} occurs in {hit[0]['doc_key']}")
        rows.append({"id": f"v3-u{u['n']:02d}", "type": "unanswerable", "kind": "unanswerable", "needs_calculation": False,
                     "question": u["question"], "companies": u["companies"], "answerable": False, "gold_answer": None,
                     "gold_evidence": [], "unanswerable_reason": u["category"], "source": "self", "source_id": None})
    rng = random.Random(seed + 4)
    by_kind: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_kind[r["kind"]].append(r)
    flip = False
    for kind in sorted(by_kind):
        qs = sorted(by_kind[kind], key=lambda r: r["id"])
        rng.shuffle(qs)
        for r in qs:
            r["split"] = "holdout" if flip else "dev"
            flip = not flip
    return sorted(rows, key=lambda r: r["id"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261123)
    ap.add_argument("--out", default=str(TESTSET / "v3.jsonl"))
    ap.add_argument("--check-only", action="store_true", help="print the development half's references, write nothing")
    args = ap.parse_args()
    rows = build(connect(), json.loads((TESTSET / "v3_multidoc.json").read_text(encoding="utf-8")), args.seed)
    for r in rows:
        if r["split"] == "dev" and r["answerable"]:      # the held-out references are not printed
            print(f"{r['id']} {r['kind']:17s} {len(r['gold_docs'])} filings | {r['gold_answer'][:150]}")
    print(len(rows), "questions;", dict(collections.Counter((r["split"], r["kind"]) for r in rows)))
    if not args.check_only:
        Path(args.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print("written:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
