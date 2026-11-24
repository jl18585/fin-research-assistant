"""V2-4: are the figures the model feeds into calculations the right ones?

    python eval/check_inputs.py --answers answers_v2_<config>_r1.json --testset eval/testset/v2.jsonl

For the self-written calculation questions the reference inputs are XBRL facts of the filing, or
rows read from its statements where the database has no XBRL fact (`gold_inputs`; the two kinds are
also counted separately, V2-4 is about the XBRL ones).  For every such question on which the pipeline carried out a calculation, each
reference input is looked for among the inputs the model named: same value in base units (the
value as written times the unit's scale).  Reported: reference inputs matched / reference inputs
of those questions.  Questions without a calculation (abstained, or answered from a figure the
filing states) are listed separately and are not in the denominator.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.tools.compute import ComputeError, _coerce_inputs    # noqa: E402


def base_values(calculations: list[dict[str, Any]]) -> list[Decimal]:
    out: list[Decimal] = []
    for calc in calculations:
        for item in calc.get("inputs", []):
            try:
                out += [i.base for i in _coerce_inputs([item]).values()]
            except ComputeError:
                continue
    return out


def check(answers: dict[str, Any], questions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows, matched, total, no_calc = [], 0, 0, []
    by_source: dict[str, list[int]] = {}
    for a in answers["per_question"]:
        q = questions.get(a["question_id"])
        if not q or not q.get("gold_inputs"):
            continue
        if not a.get("calculations"):
            no_calc.append({"question_id": a["question_id"], "status": a["status"]})
            continue
        have = base_values(a["calculations"])
        missing = [g["name"] for g in q["gold_inputs"]
                   if not any(abs(v) == abs(Decimal(g["value"])) for v in have)]
        total += len(q["gold_inputs"])
        matched += len(q["gold_inputs"]) - len(missing)
        tally = by_source.setdefault(q.get("reference_checked_against", "unknown"), [0, 0])
        tally[0] += len(q["gold_inputs"]) - len(missing)
        tally[1] += len(q["gold_inputs"])
        rows.append({"question_id": a["question_id"], "status": a["status"], "reference_inputs": len(q["gold_inputs"]),
                     "missing": missing})
    return {"definition": "reference (XBRL) inputs found among the model's calculation inputs, by base value; "
                          "self-written calculation questions on which a calculation was carried out",
            "matched": matched, "total": total, "rate": round(matched / total, 4) if total else None,
            "by_reference_source": {k: {"matched": m, "total": t} for k, (m, t) in sorted(by_source.items())},
            "questions": len(rows), "questions_all_inputs_right": sum(1 for r in rows if not r["missing"]),
            "without_calculation": no_calc, "per_question": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--testset", required=True)
    ap.add_argument("--out")
    args = ap.parse_args()
    questions = {q["id"]: q for q in (json.loads(l) for l in Path(args.testset).read_text(encoding="utf-8").splitlines() if l.strip())}
    result = check(json.loads(Path(args.answers).read_text(encoding="utf-8")), questions)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "per_question"}, ensure_ascii=False))
    for r in result["per_question"]:
        if r["missing"]:
            print("  ", r["question_id"], "missing", r["missing"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
