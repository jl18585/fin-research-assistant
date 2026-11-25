"""Convert the FinanceBench questions this project has not used yet into the test-set format.

    python scripts/build_external_financebench.py --financebench /path/to/financebench-clone [--check]

FinanceBench (Islam et al., 2023; https://github.com/patronus-ai/financebench) publishes 150 of its
questions with answers, evidence pages and the source PDFs.  Its open sample is for non-commercial
use (CC BY-NC 4.0, as stated by its authors); the PDFs are not copied into this repository.
55 of the 150 were used in V0 to V2 (or sat in a V2 pool); the other 95 are written to
eval/testset/ext_financebench.jsonl, all with split "holdout": none of their answers has been read
or printed while developing the system, and this script prints none.

The documents they need are listed in corpus/ext_financebench.json with the PDF's path in the
upstream repository.  Questions about 8-K filings and earnings releases are kept and marked
`in_scope: false`: the system is built for 10-K and 10-Q reports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "https://github.com/patronus-ai/financebench"
PINNED = "cc39aeb4afdf33909ee1412188bf89035950c2eb"
OUT = ROOT / "eval" / "testset" / "ext_financebench.jsonl"
MANIFEST = ROOT / "corpus" / "ext_financebench.json"
USED_IN = ("v0.jsonl", "v1.jsonl", "v2.jsonl", "v2_calculation_pool.jsonl")
FORMS = {"10k": "10-K", "10k_annualreport": "10-K", "10q": "10-Q", "8k": "8-K", "earnings": "earnings release"}


# Questions whose reference was displayed while this set was being prepared.  They are kept, with
# split "exposed", and are not part of the held-out figures.
EXPOSED = {"financebench_id_00005"}       # its justification was printed by a field check on 2026-11-25


def used_ids() -> set[int]:
    found: set[int] = set()
    for name in USED_IN:
        for line in (ROOT / "eval" / "testset" / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                found.update(int(n) for n in re.findall(r"fb-(\d+)", row["id"]))
                found.update(int(n) for n in re.findall(r"financebench_id_(\d+)", str(row.get("source_id", ""))))
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--financebench", required=True, help="a clone of github.com/patronus-ai/financebench")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    clone = str(args.financebench)
    head = subprocess.run(["git", "-C", clone, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != PINNED:
        print(f"financebench clone is at {head or 'unknown'}, expected {PINNED}", file=sys.stderr)
        return 2

    def lines(path: str) -> list[dict[str, Any]]:
        blob = subprocess.run(["git", "-C", clone, "show", f"{PINNED}:{path}"], capture_output=True).stdout
        return [json.loads(ln) for ln in blob.decode("utf-8").splitlines() if ln.strip()]

    questions = lines("data/financebench_open_source.jsonl")
    info = {d["doc_name"]: d for d in lines("data/financebench_document_information.jsonl")}
    used = used_ids()
    rows, docs = [], {}
    for q in sorted(questions, key=lambda q: q["financebench_id"]):
        n = int(re.search(r"(\d+)$", q["financebench_id"]).group(1))       # type: ignore[union-attr]
        if n in used:
            continue
        d = info[q["doc_name"]]
        form = FORMS.get(str(d["doc_type"]).lower(), str(d["doc_type"]))
        reasoning = q.get("question_reasoning") or ""
        rows.append({
            "id": f"fbx-{n:05d}", "question": q["question"],
            "type": "calculation" if ("Numerical" in reasoning or q["question_type"] == "metrics-generated") else "fact",
            "companies": [q["company"]], "answerable": True, "source": "financebench", "source_id": q["financebench_id"],
            # questions about earnings releases and 8-Ks are kept for reference under their own split, so that a
            # run of split "holdout" takes exactly the 10-K / 10-Q questions
            "split": ("exposed" if q["financebench_id"] in EXPOSED else "holdout" if form in ("10-K", "10-Q") else "out-of-scope"),
            "in_scope": form in ("10-K", "10-Q"), "doc": q["doc_name"], "form_type": form,
            "fb_question_type": q["question_type"], "fb_reasoning": q.get("question_reasoning"),
            "gold_answer": q["answer"], "gold_justification": q.get("justification"),
            # the same form as the FinanceBench rows of v0: our pages count from 1, FinanceBench's from 0
            "gold_evidence": [{"doc": e.get("doc_name", q["doc_name"]),
                               "page": None if e.get("evidence_page_num") is None else int(e["evidence_page_num"]) + 1,
                               "quote": "", "evidence_text": e.get("evidence_text")} for e in q.get("evidence", [])],
        })
        period = re.search(r"_(\d{4})(Q[1-4])?_", q["doc_name"])
        docs[q["doc_name"]] = {
            "doc_key": q["doc_name"], "company": d["company"], "ticker": q["doc_name"].split("_")[0].upper(),
            "aliases": [d["company"]], "match_ticker": False, "form_type": form, "in_scope": form in ("10-K", "10-Q"),
            "fiscal_year": int(d["doc_period"]) if str(d["doc_period"]).isdigit() else (int(period.group(1)) if period else None),
            "fiscal_period": (period.group(2) if period and period.group(2) else "FY"), "source_format": "pdf",
            "report_date": None, "source": "financebench", "source_path": f"pdfs/{q['doc_name']}.pdf",
            "source_url": d.get("doc_link"), "gics_sector": d.get("gics_sector")}
    for key, doc in sorted(docs.items()):      # the fetch step compares each file with this (fetches the blob if absent)
        blob = subprocess.run(["git", "-C", clone, "-c", "gc.auto=0", "cat-file", "blob", f"{PINNED}:{doc['source_path']}"],
                              capture_output=True)
        if blob.returncode != 0 or not blob.stdout.startswith(b"%PDF"):
            print(f"cannot read {doc['source_path']} from the clone", file=sys.stderr)
            return 2
        doc["sha256"] = hashlib.sha256(blob.stdout).hexdigest()
        doc["bytes"] = len(blob.stdout)
    testset = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    manifest = json.dumps({
        "corpus_version": "ext-financebench-1.0",
        "note": "Source documents of the FinanceBench questions in eval/testset/ext_financebench.jsonl. The PDFs are in the "
                "FinanceBench repository at the pinned commit (source_path); they are not stored here.",
        "sources": {"financebench": {"repo": UPSTREAM, "commit": PINNED, "licence": "CC BY-NC 4.0 (open sample)"}},
        "documents": sorted(docs.values(), key=lambda d: d["doc_key"])}, indent=1, ensure_ascii=False) + "\n"
    print(f"upstream {len(questions)}; used before {len(questions) - len(rows)}; written {len(rows)} "
          f"(in scope {sum(r['in_scope'] for r in rows)}); documents {len(docs)} (in scope {sum(d['in_scope'] for d in docs.values())})")
    print("types:", dict(Counter(r["type"] for r in rows)), "| forms:", dict(Counter(r["form_type"] for r in rows)),
          "| companies:", len({r["companies"][0] for r in rows}))
    if args.check:
        same = OUT.read_text(encoding="utf-8") == testset and MANIFEST.read_text(encoding="utf-8") == manifest
        print("check:", "identical" if same else "DIFFERENT")
        return 0 if same else 1
    OUT.write_text(testset, encoding="utf-8")
    MANIFEST.write_text(manifest, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
