"""Build the FinanceBench part of the V1 test set.

Takes every FinanceBench open-source question whose document is in the corpus,
attaches the annotated evidence text (matching is passage-level; the corpus is
HTML, so page numbers do not apply), and splits the questions into a
development half and a held-out half, stratified by company, with a fixed seed.

    python scripts/build_testset_v1.py --financebench-jsonl fb.jsonl --corpus corpus/v1.json \
        --out eval/testset/v1.jsonl [--seed 20261123]

The held-out half is run once, at V1 acceptance.  Do not tune on it.
"""

from __future__ import annotations

import argparse
import collections
import json
import random
from pathlib import Path


def build(fb_rows: list[dict], corpus: dict, seed: int, calc: set[str] | None = None) -> list[dict]:
    by_upper = {d["doc_key"].upper(): d for d in corpus["documents"]}
    picked = [q for q in fb_rows if q["doc_name"].upper() in by_upper]
    by_company: dict[str, list[dict]] = collections.defaultdict(list)
    for q in picked:
        by_company[by_upper[q["doc_name"].upper()]["ticker"]].append(q)
    rng = random.Random(seed)
    out: list[dict] = []
    flip = False                                   # carries over between companies so the halves stay even
    for ticker in sorted(by_company):
        qs = sorted(by_company[ticker], key=lambda q: q["financebench_id"])
        rng.shuffle(qs)
        for q in qs:
            doc = by_upper[q["doc_name"].upper()]
            qid = "v1-fb-" + q["financebench_id"].split("_")[-1]
            out.append({
                "id": qid,
                # V1 measures fact questions; questions that need arithmetic are V2's (docs/version-plan.md)
                "type": ("calculation" if qid in calc else "fact") if calc is not None else "financebench",
                "fb_question_type": q["question_type"], "fb_reasoning": q["question_reasoning"],
                "needs_calculation": (qid in calc) if calc is not None else None,
                "question": q["question"], "companies": [ticker], "answerable": True,
                "gold_answer": q["answer"], "gold_justification": q.get("justification"),
                "gold_evidence": [{"doc": doc["doc_key"], "evidence_text": e["evidence_text"]} for e in q["evidence"]],
                "gold_formula": None, "source": "financebench", "source_id": q["financebench_id"],
                "split": "holdout" if flip else "dev",
            })
            flip = not flip
    out.sort(key=lambda r: r["id"])
    return out


def unanswerable(spec: dict, seed: int) -> list[dict]:
    """Self-written questions the corpus cannot answer, split in half within each category."""
    rng = random.Random(seed + 1)
    by_cat: dict[str, list[dict]] = collections.defaultdict(list)
    for q in spec["questions"]:
        by_cat[q["category"]].append(q)
    out: list[dict] = []
    flip = False
    for cat in sorted(by_cat):
        qs = sorted(by_cat[cat], key=lambda q: q["n"])
        rng.shuffle(qs)
        for q in qs:
            out.append({
                "id": f"v1-u{q['n']:02d}", "type": "unanswerable", "needs_calculation": False,
                "question": q["question"], "companies": q["companies"], "answerable": False,
                "gold_answer": None, "gold_evidence": [], "gold_formula": None,
                "unanswerable_reason": cat, "source": "self", "source_id": None,
                "split": "holdout" if flip else "dev",
            })
            flip = not flip
    out.sort(key=lambda r: r["id"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--financebench-jsonl", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--calc-out", default=str(Path(__file__).resolve().parents[1] / "eval/testset/v2_calculation_pool.jsonl"))
    ap.add_argument("--seed", type=int, default=20261123)
    ap.add_argument("--unanswerable", default=str(Path(__file__).resolve().parents[1] / "eval/testset/v1_unanswerable.json"),
                    help="self-written questions the corpus cannot answer")
    ap.add_argument("--answer-keys", default=str(Path(__file__).resolve().parents[1] / "eval/testset/v1_answer_keys.json"),
                    help="strings a chunk must contain to hold the answer (second retrieval yardstick)")
    ap.add_argument("--screening", default=str(Path(__file__).resolve().parents[1] / "eval/testset/v1_screening.json"),
                    help="questions with a disputed reference or a missing condition (rules inside the file)")
    ap.add_argument("--calc-labels", default=str(Path(__file__).resolve().parents[1] / "eval/testset/v1_calc_labels.json"),
                    help="hand labels: which questions need arithmetic (see the rule inside the file)")
    args = ap.parse_args()
    fb = [json.loads(l) for l in Path(args.financebench_jsonl).read_text(encoding="utf-8").splitlines() if l.strip()]
    calc = set(json.loads(Path(args.calc_labels).read_text(encoding="utf-8"))["calculation"])
    rows = build(fb, json.loads(Path(args.corpus).read_text(encoding="utf-8")), args.seed, calc)
    unknown = calc - {r["id"] for r in rows}
    if unknown:
        raise SystemExit(f"labels for questions that are not in the set: {sorted(unknown)}")
    key_file = json.loads(Path(args.answer_keys).read_text(encoding="utf-8"))
    keys, key_docs = key_file["keys"], key_file.get("docs", {})
    screened = json.loads(Path(args.screening).read_text(encoding="utf-8"))["screened"]
    for r in rows:
        if r["id"] in keys:
            r["answer_keys"] = keys[r["id"]]
        if r["id"] in key_docs:
            r["answer_key_docs"] = key_docs[r["id"]]
        if r["id"] in screened:         # disputed reference or missing condition: reported separately
            r["screened"] = {"rule": screened[r["id"]]["rule"], "reason": screened[r["id"]]["reason"]}
    rows += unanswerable(json.loads(Path(args.unanswerable).read_text(encoding="utf-8")), args.seed)
    # V1 is measured on fact and unanswerable questions; the calculation questions keep their
    # dev / holdout half and wait in a separate file for V2
    pool = [r for r in rows if r["type"] == "calculation"]
    rows = [r for r in rows if r["type"] != "calculation"]
    Path(args.calc_out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in pool), encoding="utf-8")
    Path(args.out).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(len(pool), "calculation questions ->", args.calc_out, dict(collections.Counter(r["split"] for r in pool)))
    counts = collections.Counter((r["split"], r["companies"][0]) for r in rows if r["answerable"])
    print(len(rows), "questions;", dict(collections.Counter(r["split"] for r in rows)),
          dict(collections.Counter((r["split"], r["type"]) for r in rows)))
    for t in sorted({c for _, c in counts}):
        print(f"  {t:5s} dev={counts[('dev', t)]} holdout={counts[('holdout', t)]}")


if __name__ == "__main__":
    main()
