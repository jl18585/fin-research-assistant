"""Count graded failures by root cause over every grade file (R5.6).

    python eval/failure_summary.py [--grades eval/grades] [--current PREFIX ...] [--out summary.json] [--cases]

A failure is a graded entry that is not correct, or that carries a root cause.  The same question
failing for the same cause in several runs or rounds is one case with several instances.  Questions
that any note marks as screened (the reference is disputed; eval/testset/README.md) are counted
apart, in every run: they say nothing about the system.

--current names the grade-file prefixes that belong to the system as it stands (for example
v3-holdout v3-regress-v2), so the table can show what still fails and what earlier versions fixed.
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.apply_grades import ROOT_CAUSES    # noqa: E402


def collect(grades_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(grades_dir.glob("*.json")):
        grades = json.loads(path.read_text(encoding="utf-8"))
        for qid, g in grades.items():
            if qid == "_meta" or not isinstance(g, dict):
                continue
            if g.get("correct") is True and not g.get("root_cause"):
                continue
            if "correct" not in g and not g.get("root_cause"):
                continue
            cause = g.get("root_cause") or "other"
            if cause not in ROOT_CAUSES:
                raise SystemExit(f"{path.name} {qid}: unknown root cause {cause!r}")
            note = g.get("note", "")
            rows.append({"run": path.stem, "id": qid, "cause": cause, "note": note,
                         "screened": "screened" in note.casefold()})
    screened = {r["id"] for r in rows if r["screened"]}     # screening is a property of the question
    for r in rows:
        r["screened"] = r["id"] in screened
    return rows


def summarise(rows: list[dict[str, Any]], current: list[str]) -> dict[str, Any]:
    def is_current(r: dict[str, Any]) -> bool:
        return any(r["run"].startswith(p) for p in current)
    table = {}
    for cause in ROOT_CAUSES:
        mine = [r for r in rows if r["cause"] == cause and not r["screened"]]
        table[cause] = {"cases": len({r["id"] for r in mine}), "instances": len(mine),
                        "cases_current": len({r["id"] for r in mine if is_current(r)}),
                        "instances_current": sum(1 for r in mine if is_current(r))}
    screened = [r for r in rows if r["screened"]]
    cases: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for r in rows:
        if not r["screened"]:
            cases[(r["cause"], r["id"])].append(r)
    return {
        "grade_files": len({r["run"] for r in rows}),
        "by_cause": table,
        "total": {"cases": len(cases), "instances": sum(len(v) for v in cases.values()),
                  "cases_current": sum(1 for v in cases.values() if any(is_current(r) for r in v))},
        "screened": {"questions": sorted({r["id"] for r in screened}), "instances": len(screened)},
        "cases": [{"cause": c, "id": q, "instances": len(v), "current": any(is_current(r) for r in v),
                   "first_run": v[0]["run"], "last_run": v[-1]["run"], "note": v[-1]["note"]}
                  for (c, q), v in sorted(cases.items())],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grades", default=str(ROOT / "eval" / "grades"))
    ap.add_argument("--current", nargs="*", default=[])
    ap.add_argument("--out")
    ap.add_argument("--cases", action="store_true")
    args = ap.parse_args()
    summary = summarise(collect(Path(args.grades)), args.current)
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{summary['grade_files']} grade files with failures; {summary['total']['cases']} cases, "
          f"{summary['total']['instances']} instances; {summary['total']['cases_current']} cases in current runs")
    print("| root cause | cases | instances | cases in current runs |\n|---|---|---|---|")
    for cause, t in summary["by_cause"].items():
        print(f"| {cause} | {t['cases']} | {t['instances']} | {t['cases_current']} |")
    print("screened:", summary["screened"])
    if args.cases:
        for c in summary["cases"]:
            print(f"{c['cause']:22s} {c['id']:12s} x{c['instances']:<3d} {'current' if c['current'] else '       '} {c['note'][:130]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
