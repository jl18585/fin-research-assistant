"""Print the answers of several rounds side by side, question by question, for a person to grade.

    python eval/show_for_grading.py --testset eval/testset/v2.jsonl --answers r1.json r2.json r3.json [--types fact calculation]
        [--only-ungraded]

For each question: the question, the reference, then per round the status, the answer, the computed
results and the validator's issues.  --only-ungraded leaves out answers the automatic check already
marked correct (self-written calculation questions, abstained unanswerable questions).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--testset", required=True)
    ap.add_argument("--answers", nargs="+", required=True)
    ap.add_argument("--types", nargs="*")
    ap.add_argument("--only-ungraded", action="store_true")
    ap.add_argument("--ids", nargs="*")
    args = ap.parse_args()
    questions = {q["id"]: q for q in (json.loads(l) for l in Path(args.testset).read_text(encoding="utf-8").splitlines() if l.strip())}
    rounds = [{a["question_id"]: a for a in json.loads(Path(p).read_text(encoding="utf-8"))["per_question"]} for p in args.answers]
    for qid in rounds[0]:
        q = questions.get(qid)
        if q is None:
            continue
        if args.types and q["type"] not in args.types:
            continue
        if args.ids and qid not in args.ids:
            continue
        got = [r.get(qid) for r in rounds]
        if args.only_ungraded and all(a is not None and a["auto_correct"] is True for a in got):
            continue
        print(f"\n## {qid} [{q['type']}{', screened' if q.get('screened') else ''}] {q['question']}")
        print(f"REF: {q.get('gold_answer') or '(unanswerable: ' + q.get('unanswerable_reason', '') + ')'}")
        for n, a in enumerate(got, start=1):
            if a is None:
                print(f"  r{n}: (not run)")
                continue
            line = f"  r{n}: {a['status']} auto={a['auto_correct']} calls={a.get('model_calls')}"
            print(line)
            if a["answer"]:
                print(f"      {a['answer']}")
            if a["abstain_reason"]:
                print(f"      abstain: {a['abstain_reason'][:300]}")
            for c in a.get("calculations") or []:
                print(f"      calc: {c['label'][:70]} = {c['display']}  [{c['expression'][:70]}]")
            if a["issues"]:
                print("      issues: " + "; ".join(f"{i['code']}: {i['message'][:110]}" for i in a["issues"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
