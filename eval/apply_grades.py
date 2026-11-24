"""Combine a run's automatic grades with a person's grades and compute the
answer-level metrics (plan section 6).

    python eval/apply_grades.py --answers answers_v0_<config>.json --grades eval/grades/<file>.json [--out graded.json]

The grades file maps question id to {"correct": true|false, "citation_supported": true|false|null,
"root_cause": "...", "note": "..."}.  A human grade overrides the automatic one.  Every
answered, answerable question must end up graded, otherwise the script stops:
a metric computed over a partly graded set would look better than it is.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.metrics import Graded, answer_metrics    # noqa: E402

ROOT_CAUSES = ("retrieval_miss", "period_mismatch", "table_parsing", "unit_scale", "calculation",
               "citation_not_supporting", "should_have_abstained", "wrongly_abstained", "validator_false_block",
               "model_reading", "other")


def grade(answers: dict[str, Any], grades: dict[str, Any], screened: frozenset[str] = frozenset()) -> dict[str, Any]:
    rows = []
    for q in answers["per_question"]:
        g = grades.get(q["question_id"], {})        # keys starting with "_" (e.g. "_meta") are not questions
        if "root_cause" in g and g["root_cause"] is not None and g["root_cause"] not in ROOT_CAUSES:
            raise ValueError(f"{q['question_id']}: unknown root cause {g['root_cause']!r}")
        correct = g["correct"] if "correct" in g else q["auto_correct"]
        if q["answerable"] and q["status"] == "answered" and correct is None:
            raise ValueError(f"{q['question_id']}: answered but not graded")
        rows.append({**q, "correct": correct, "graded_by": "human" if "correct" in g else "auto",
                     "auto_agrees": (None if "correct" not in g or q["auto_correct"] is None
                                     else g["correct"] == q["auto_correct"]),
                     "citation_supported": g.get("citation_supported"),
                     "root_cause": g.get("root_cause"), "note": g.get("note", "")})
    metrics = answer_metrics([
        Graded(answerable=r["answerable"], status=r["status"],
               correct=(bool(r["correct"]) if r["answerable"] and r["status"] == "answered" else None))
        for r in rows])
    with_citation_grade = [r for r in rows if r["citation_supported"] is not None]
    by_type: dict[str, dict[str, int]] = {}
    for r in rows:
        t = by_type.setdefault(r["type"], {"n": 0, "answered": 0, "abstained": 0, "failed": 0, "correct": 0})
        t["n"] += 1
        t[r["status"]] += 1
        ok = (r["status"] == "abstained") if not r["answerable"] else (r["status"] == "answered" and bool(r["correct"]))
        t["correct"] += int(ok)
    causes: dict[str, int] = {}
    for r in rows:
        if r["root_cause"]:
            causes[r["root_cause"]] = causes.get(r["root_cause"], 0) + 1
    kept = [r for r in rows if r["question_id"] not in screened]
    without = answer_metrics([
        Graded(answerable=r["answerable"], status=r["status"],
               correct=(bool(r["correct"]) if r["answerable"] and r["status"] == "answered" else None))
        for r in kept]) if kept and len(kept) < len(rows) else None
    fact_kept = [r for r in kept if r["type"] == "fact"]
    return {
        "config": answers["config"], "git_sha": answers["git_sha"], "testset_sha256": answers["testset_sha256"],
        "metrics": metrics, "by_type": by_type, "root_causes": causes,
        # questions with a disputed reference or a missing condition (eval/testset/v1_screening.json) left out
        "screened_out": sorted(r["question_id"] for r in rows if r["question_id"] in screened),
        "metrics_without_screened": without,
        "fact_without_screened": ({"n": len(fact_kept),
                                   "correct": sum(1 for r in fact_kept if r["status"] == "answered" and r["correct"])}
                                  if without else None),
        "citation_support": {"graded": len(with_citation_grade),
                             "supported": sum(1 for r in with_citation_grade if r["citation_supported"])},
        "auto_vs_human": {"compared": sum(1 for r in rows if r["auto_agrees"] is not None),
                          "agree": sum(1 for r in rows if r["auto_agrees"])},
        "rows": [{k: r[k] for k in ("question_id", "type", "answerable", "status", "correct", "graded_by",
                                    "citation_supported", "root_cause", "note")} for r in rows],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--grades", required=True)
    ap.add_argument("--out")
    ap.add_argument("--screening", default=str(Path(__file__).resolve().parent / "testset/v1_screening.json"),
                    help="questions reported separately; metrics are also given without them")
    args = ap.parse_args()
    screened = (frozenset(json.loads(Path(args.screening).read_text(encoding="utf-8"))["screened"])
                if args.screening and Path(args.screening).exists() else frozenset())
    result = grade(json.loads(Path(args.answers).read_text(encoding="utf-8")),
                   json.loads(Path(args.grades).read_text(encoding="utf-8")), screened)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
