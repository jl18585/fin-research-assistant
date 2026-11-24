"""Build the V2 test set (eval/testset/v2.jsonl).

    python scripts/build_testset_v2.py [--seed 20261123] [--check-only]

Parts:
* the 17 FinanceBench calculation questions set aside in V1 (v2_calculation_pool.jsonl), with the
  development / held-out half they were given then, except those listed in v2_moved_to_dev.json
  (reference seen during development), which become development questions;
* self-written calculation questions (v2_calc_selfwritten.json).  Their inputs are XBRL facts the
  named filing reports (financial_facts), so the reference answer is computed from the company's own
  tagged values.  The script also checks that every input is printed in a table of that filing, and
  draws the split with a fixed seed, alternating within each company;
* self-written calculation questions on statement rows that have no XBRL fact in the database
  (v2_calc_tablebased.json): cost lines, cash flow items, tax, current assets and liabilities.  The
  script reads each input from the parsed statement by row label and column;
* self-written fact questions and questions the corpus cannot answer (v2_fact_selfwritten.json,
  v2_unanswerable.json), held-out only: the V1 held-out questions have been run, so the V2 held-out
  set is made of questions no pipeline has seen.  The V1 questions serve as development material.

Needs the database with the V1 corpus and its XBRL facts loaded (FRA_DATABASE_URL).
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
from check_xbrl_against_tables import found, printed_forms     # noqa: E402
from app.retrieval.statements import statement_kind            # noqa: E402

getcontext().prec = 40
TESTSET = ROOT / "eval/testset"
_KIND_DAYS = {"FY": (300, 380), "Q": (60, 125)}


def load_facts(db) -> dict[str, list[dict]]:
    by_doc: dict[str, list[dict]] = collections.defaultdict(list)
    for r in db.query("SELECT d.doc_key, f.concept, f.unit, f.period_start, f.period_end, f.value, "
                      "(f.period_end - f.period_start) AS days FROM financial_facts f "
                      "JOIN documents d ON d.id = f.document_id"):
        by_doc[r["doc_key"]].append(r)
    return by_doc


def pick(facts: list[dict], concept: str, end: str, kind: str) -> dict:
    rows = [f for f in facts if f["concept"] == concept and str(f["period_end"]) == end]
    if kind == "I":
        rows = [f for f in rows if f["period_start"] is None]
    else:
        lo, hi = _KIND_DAYS[kind]
        rows = [f for f in rows if f["period_start"] is not None and lo <= int(f["days"]) <= hi]
    if len(rows) != 1:
        raise SystemExit(f"{concept} {end} {kind}: expected one fact, found {len(rows)}")
    return rows[0]


def evaluate(expression: str, values: dict[str, Decimal]) -> Decimal:
    if not re.fullmatch(r"[A-Za-z0-9_ ()+\-*/.]+", expression):
        raise SystemExit(f"unexpected characters in {expression!r}")
    literals = re.sub(r"(?<![A-Za-z_])(\d+(?:\.\d+)?)", r"Decimal('\1')", expression)
    return Decimal(eval(literals, {"__builtins__": {}, "Decimal": Decimal}, dict(values)))   # noqa: S307 - own spec


def shown(value: Decimal, unit: str) -> tuple[Decimal, str, str]:
    """(gold value in the unit a reader would use, unit label, text)."""
    if unit in ("percent", "pp"):
        v = (value * 100).quantize(Decimal("0.01"))
        return v, unit, f"{v}%" if unit == "percent" else f"{v} percentage points"
    if unit == "ratio":
        v = value.quantize(Decimal("0.001"))
        return v, unit, f"{v}"
    if unit == "USD":
        v = (value / Decimal(10) ** 6).quantize(Decimal("1"))
        return v, "USD millions", f"${v:,} million"
    raise SystemExit(f"unknown unit {unit!r}")


def calculation_rows(db, spec: dict, seed: int) -> list[dict]:
    facts = load_facts(db)
    tables = {r["doc_key"]: r["text"] for r in db.query(
        "SELECT d.doc_key, string_agg(c.text, E'\\n') AS text FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE c.chunk_type = 'table' GROUP BY d.doc_key")}
    rows: list[dict] = []
    for q in spec["questions"]:
        if q["doc"] not in facts:
            raise SystemExit(f"no XBRL facts for {q['doc']}")
        inputs, values, keys = [], {}, []
        for name, (concept, end, kind) in q["facts"].items():
            try:
                f = pick(facts[q["doc"]], concept, end, kind)
            except SystemExit as exc:
                raise SystemExit(f"question {q['n']}, {name}: {exc}") from None
            value = Decimal(str(f["value"]))
            forms = printed_forms(value, f["unit"])
            if not found(forms, tables.get(q["doc"], "")):
                raise SystemExit(f"question {q['n']}, {name}: {value} is not printed in a table of {q['doc']}")
            printed = next(x for x in forms if found([x], tables[q["doc"]]))
            values[name] = value
            keys.append(printed)
            inputs.append({"name": name, "concept": concept, "period_end": end, "kind": kind, "value": str(value),
                           "unit": f["unit"], "printed": printed})
        gold, unit, text = shown(evaluate(q["expression"], values), q["unit"])
        rows.append({
            "id": f"v2-c{q['n']:02d}", "type": "calculation", "needs_calculation": True, "question": q["question"],
            "companies": [q["ticker"]], "answerable": True,
            "gold_answer": f"{text} ({q['expression']}; " + ", ".join(f"{i['name']} = {i['printed']}" for i in inputs) + ")",
            "gold_value": str(gold), "gold_unit": unit, "gold_formula": q["expression"], "gold_inputs": inputs,
            # one evidence item per input (the chunk must print that value); the answer key asks for
            # all inputs in one chunk, which a question spanning two statements cannot meet
            "gold_evidence": [{"doc": q["doc"], "contains": [k]} for k in keys],
            "answer_keys": [keys], "source": "self", "source_id": None, "reference_checked_against": "xbrl",
        })
    rng = random.Random(seed + 2)
    by_company: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_company[r["companies"][0]].append(r)
    flip = False
    for ticker in sorted(by_company):
        qs = sorted(by_company[ticker], key=lambda r: r["id"])
        rng.shuffle(qs)
        for r in qs:
            r["split"] = "holdout" if flip else "dev"
            flip = not flip
    return sorted(rows, key=lambda r: r["id"])


_CELL_NUMBER = re.compile(r"^\(?\$?\s*([\d,]+(?:\.\d+)?)\s*\)?%?$")


def _row_values(db, doc_key: str, kind: str, label: str, occurrence: int) -> tuple[list[Decimal], int, str]:
    """Numeric cells of a row of one of the filing's primary statements, in USD (the table must be in
    millions), with the chunk id and the row as printed."""
    seen = 0
    for r in db.query("SELECT c.id, c.text, c.meta FROM chunks c JOIN documents d ON d.id = c.document_id "
                      "WHERE d.doc_key = %(k)s::text AND c.chunk_type = 'table' ORDER BY c.id", {"k": doc_key}):
        if statement_kind(r["text"]) != kind:
            continue
        for line in r["text"].splitlines():
            cells = [c.strip() for c in line.split("|")[1:-1]] if line.startswith("|") else []
            if not cells or cells[0].casefold() != label.casefold():
                continue
            if seen < occurrence:
                seen += 1
                continue
            if (r["meta"] or {}).get("unit") != "millions":
                raise SystemExit(f"{doc_key} chunk {r['id']}: unit is {(r['meta'] or {}).get('unit')!r}, expected millions")
            values = []
            for cell in cells[1:]:
                m = _CELL_NUMBER.match(cell)
                if m:
                    v = Decimal(m.group(1).replace(",", "")) * Decimal(10) ** 6
                    values.append(-v if cell.startswith("(") else v)
            return values, int(r["id"]), line.strip()
    raise SystemExit(f"{doc_key}: no {kind} row labelled {label!r} (occurrence {occurrence})")


def table_rows(db, spec: dict, seed: int) -> list[dict]:
    """Calculation questions whose inputs are statement rows without an XBRL fact in the database."""
    rows: list[dict] = []
    for q in spec["questions"]:
        inputs, values, keys = [], {}, []
        for name, (kind, label, col, occurrence) in q["rows"].items():
            cells, chunk_id, printed_row = _row_values(db, q["doc"], kind, label, occurrence)
            if col >= len(cells):
                raise SystemExit(f"table question {q['n']}, {name}: row has {len(cells)} numeric cells, column {col} asked")
            value = cells[col]
            printed = f"{abs(value) / Decimal(10) ** 6:,.0f}"
            values[name] = value
            keys.append(printed)
            inputs.append({"name": name, "statement": kind, "row": label, "column": col, "value": str(value), "unit": "USD",
                           "printed": printed, "printed_row": printed_row, "chunk_id_when_built": chunk_id})
        expression = q["expression"].replace("abs(", "ABS(")
        value = eval(re.sub(r"(?<![A-Za-z_])(\d+(?:\.\d+)?)", r"Decimal('\1')", expression),          # noqa: S307 - own spec
                     {"__builtins__": {}, "Decimal": Decimal, "ABS": abs}, dict(values))
        gold, unit, text = shown(Decimal(value), q["unit"])
        rows.append({
            "id": f"v2-t{q['n']:02d}", "type": "calculation", "needs_calculation": True, "question": q["question"],
            "companies": [q["ticker"]], "answerable": True,
            "gold_answer": f"{text} ({q['expression']}; " + ", ".join(f"{i['name']} = {i['printed']}" for i in inputs) + ")",
            "gold_value": str(gold), "gold_unit": unit, "gold_formula": q["expression"], "gold_inputs": inputs,
            "gold_evidence": [{"doc": q["doc"], "contains": [i["row"], i["printed"]]} for i in inputs],
            "answer_keys": [keys], "source": "self", "source_id": None, "reference_checked_against": "filing table",
        })
    rng = random.Random(seed + 3)
    by_company: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        by_company[r["companies"][0]].append(r)
    flip = True                                    # start with the held-out half: the XBRL set started with dev
    for ticker in sorted(by_company):
        qs = sorted(by_company[ticker], key=lambda r: r["id"])
        rng.shuffle(qs)
        for r in qs:
            r["split"] = "holdout" if flip else "dev"
            flip = not flip
    return sorted(rows, key=lambda r: r["id"])


def _fold(text: str) -> str:
    return " ".join(text.replace("|", " ").split()).casefold()


def holdout_rows(db, path: Path, prefix: str, qtype: str) -> list[dict]:
    """Held-out fact and unanswerable questions.  A fact question's answer keys must be found in one
    chunk of its filing; an unanswerable question's check phrases must be found nowhere in the corpus."""
    if not path.exists():
        return []
    out = []
    for q in json.loads(path.read_text(encoding="utf-8"))["questions"]:
        if qtype == "fact":
            chunks = [_fold(r["text"]) for r in db.query(
                "SELECT c.text FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.doc_key = %(k)s::text",
                {"k": q["doc"]})]
            if not any(all(_fold(k) in c for k in alt) for alt in q["answer_keys"] for c in chunks):
                raise SystemExit(f"{path.name} question {q['n']}: answer keys not found in one chunk of {q['doc']}")
        else:
            for phrase in q["check"]:
                # within the company's own filings when the question names one of ours, else everywhere
                hit = db.query("SELECT d.doc_key FROM chunks c JOIN documents d ON d.id = c.document_id "
                               "WHERE c.text ILIKE %(p)s::text AND (%(t)s::text = '' OR d.ticker = %(t)s::text) LIMIT 1",
                               {"p": f"%{phrase}%", "t": (q["companies"] or [""])[0]})
                if hit:
                    raise SystemExit(f"{path.name} question {q['n']}: {phrase!r} occurs in {hit[0]['doc_key']}")
        row = {"id": f"{prefix}{q['n']:02d}", "type": qtype, "needs_calculation": False, "question": q["question"],
               "companies": q["companies"], "answerable": qtype == "fact", "gold_formula": None,
               "source": "self", "source_id": None, "split": "holdout"}
        if qtype == "fact":
            row.update(gold_answer=q["answer"], gold_evidence=[{"doc": q["doc"], "evidence_text": q.get("evidence", "")}],
                       answer_keys=q["answer_keys"])
        else:
            row.update(gold_answer=None, gold_evidence=[], unanswerable_reason=q["category"])
        out.append(row)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261123)
    ap.add_argument("--out", default=str(TESTSET / "v2.jsonl"))
    ap.add_argument("--check-only", action="store_true", help="print the reference answers, write nothing")
    args = ap.parse_args()
    db = connect()
    calc = calculation_rows(db, json.loads((TESTSET / "v2_calc_selfwritten.json").read_text(encoding="utf-8")), args.seed)
    pool = [json.loads(l) for l in (TESTSET / "v2_calculation_pool.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    moved = json.loads((TESTSET / "v2_moved_to_dev.json").read_text(encoding="utf-8"))["moved"]
    screened = json.loads((TESTSET / "v2_screening.json").read_text(encoding="utf-8"))["screened"]
    for r in pool:
        if r["id"] in moved:            # its reference was seen during development: not held-out any more
            r["split"], r["moved_to_dev"] = "dev", moved[r["id"]]
        if r["id"] in screened:         # disputed reference or missing condition: reported separately
            r["screened"] = {"rule": screened[r["id"]]["rule"], "reason": screened[r["id"]]["reason"]}
    tables = table_rows(db, json.loads((TESTSET / "v2_calc_tablebased.json").read_text(encoding="utf-8")), args.seed)
    calc = calc + tables
    rows = pool + calc + holdout_rows(db, TESTSET / "v2_fact_selfwritten.json", "v2-f", "fact") \
        + holdout_rows(db, TESTSET / "v2_unanswerable.json", "v2-u", "unanswerable")
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate question ids")
    for r in calc:
        print(f"{r['id']} {r['split']:7s} {r['companies'][0]:4s} {r['gold_value']:>10s} {r['gold_unit']:12s} {r['question'][:70]}")
    print(len(rows), "questions;", dict(collections.Counter((r["split"], r["type"]) for r in rows)))
    if not args.check_only:
        Path(args.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print("written:", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
