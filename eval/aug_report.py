"""Results of a run on the augmented questions (eval/testset/aug_v1_run.jsonl), read two ways.

    python eval/aug_report.py --answers answers_aug_v1_run_<config>.json [--grades eval/grades/<file>.json]
        --parents <answers.json>[:<grades.json>] ... [--out report.json] [--list-ungraded]

1. Per kind of row: how many were right, wrong, abstained.
2. Rewordings against their parents: for parents whose own answer was graded (in the runs given
   with --parents, later ones override earlier ones), how often the rewording has the same outcome.
   The parent runs were made at other commits and the model is not deterministic, so a difference
   is not all due to the wording; that share is not measured here.

An answer is "right" by the hand grade when the grades file has one, else by the automatic check
(numeric questions; an unanswerable question is right when the system abstained).  Fact questions
have no automatic check: without a hand grade they are "ungraded".
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def outcome(q: dict[str, Any], a: dict[str, Any], grade: dict[str, Any] | None) -> str:
    if not q.get("answerable", True):
        return "right" if a["status"] != "answered" else "wrong"
    if a["status"] != "answered":
        return "abstained"
    if grade is not None and "correct" in grade:
        return "right" if grade["correct"] else "wrong"
    if a.get("auto_correct") is None:
        return "ungraded"
    return "right" if a["auto_correct"] else "wrong"


def load_rows(path: Path) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--grades")
    ap.add_argument("--testset", default="eval/testset/aug_v1_run.jsonl")
    ap.add_argument("--parents", nargs="*", default=[])
    ap.add_argument("--out")
    ap.add_argument("--list-ungraded", action="store_true")
    args = ap.parse_args()
    rows = load_rows(Path(args.testset))
    originals: dict[str, dict[str, Any]] = {}
    for name in ("v1", "v2", "v3"):
        originals.update(load_rows(Path(args.testset).parent / f"{name}.jsonl"))
    answers = {a["question_id"]: a for a in json.loads(Path(args.answers).read_text(encoding="utf-8"))["per_question"]}
    grades = json.loads(Path(args.grades).read_text(encoding="utf-8")) if args.grades else {}

    parent_outcome: dict[str, tuple[str, str]] = {}                 # id -> (outcome, run)
    for spec in args.parents:
        ans_path, _, grade_path = spec.partition(":")
        pg = json.loads(Path(grade_path).read_text(encoding="utf-8")) if grade_path else {}
        for a in json.loads(Path(ans_path).read_text(encoding="utf-8"))["per_question"]:
            q = originals.get(a["question_id"])
            if q is not None:
                parent_outcome[q["id"]] = (outcome(q, a, pg.get(q["id"])), Path(ans_path).parent.name)

    by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    pairs: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
    per_parent: dict[str, list[str]] = defaultdict(list)
    changed: list[dict[str, Any]] = []
    for qid, a in answers.items():
        q = rows[qid]
        got = outcome(q, a, grades.get(qid))
        kind = q["augmentation"]
        by_kind[kind][got] += 1
        by_kind[("reword" if kind.startswith("reword:") else "generated") + ", " + q["type"]][got] += 1
        if kind.startswith("reword:"):
            per_parent[q["parent"]].append(got)
            was = parent_outcome.get(q["parent"])
            if was is not None and "ungraded" not in (was[0], got):
                pairs[kind][(was[0], got)] += 1
                pairs["all rewordings"][(was[0], got)] += 1
                if was[0] != got:
                    changed.append({"id": qid, "parent": q["parent"], "parent_outcome": was[0], "parent_run": was[1],
                                    "outcome": got, "question": q["question"]})
        if args.list_ungraded and got == "ungraded":
            print(f"\n## {qid} [{q['type']}] {q['question']}\nREF: {q.get('gold_answer')}\nANS: {a['answer']}")

    def line(c: Counter[str]) -> dict[str, int]:
        return {k: c.get(k, 0) for k in ("right", "wrong", "abstained", "ungraded")} | {"n": sum(c.values())}

    def same(c: Counter[tuple[str, str]]) -> dict[str, Any]:
        n = sum(c.values())
        kept = sum(v for (was, now), v in c.items() if was == now)
        return {"n": n, "same_outcome": kept, "parent_right": sum(v for (was, _), v in c.items() if was == "right"),
                "parent_right_still_right": c.get(("right", "right"), 0),
                "transitions": {f"{was} -> {now}": v for (was, now), v in sorted(c.items())}}

    report = {
        "answers": args.answers, "n": len(answers),
        "by_kind": {k: line(c) for k, c in sorted(by_kind.items())},
        "rewordings_vs_parent": {k: same(c) for k, c in sorted(pairs.items())},
        "parents_with_two_rewordings": dict(Counter(
            "both right" if v == ["right", "right"] else "neither right" if "right" not in v else "one right"
            for v in per_parent.values() if len(v) == 2 and "ungraded" not in v)),
        "changed": changed,
    }
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    if not args.list_ungraded:
        print(json.dumps({k: v for k, v in report.items() if k != "changed"}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
