"""Convert FinQA (Chen et al., EMNLP 2021; https://github.com/czyssrs/FinQA, MIT licence) into the
project's test-set format, and write the report pages its questions are about as documents.

    python scripts/build_external_finqa.py --finqa /path/to/FinQA-clone [--docs OUTDIR] [--check]

FinQA has 8,281 questions written by finance professionals, each about one page of an S&P 500
company's annual report (text before a table, the table, text after), with the answer and the
arithmetic program that produces it.  Only the public development and test files are used:

    dataset/dev.json   883 questions  -> development material (split "dev", the rest "reserve-dev")
    dataset/test.json  1,147 questions -> held out (split "holdout", the rest "reserve")

Nothing in this script prints a reference answer, and the held-out part must not be read by the
person developing the system before the run it is meant for.

Screening, fixed here before any question was run and using the dataset's own fields only:

    S1  the written answer is empty: there is nothing to cross-check the program against
    S2  the written answer and the program's result disagree (after rounding to the precision the
        answer is written with, as a figure or as a percentage; the sign has to agree)
    S3  a yes/no program whose written answer is not that yes or no

FinQA is known to contain annotation errors; S2 removes the ones the dataset itself reveals.
Screened questions are listed in eval/testset/ext_finqa_screening.json with their rule, not dropped
silently.

The documents: one HTML file per report page, doc_key FINQA_<TICKER>_<YEAR>_P<page>.  FinQA's text is
tokenised ("$ 536.7", "( 0.3 )", "management 2019s"); the spacing is undone so that numbers and
quotes read as in a filing.  A question is asked with its page as the named scope (`scope_docs`),
as its annotator had it; the question text is FinQA's own.  What this set measures is reading a
page and calculating from it - not finding the page in a long filing.

Selection is by a seeded draw, stratified by the number of program steps, so it does not depend on
anything the system does.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "https://github.com/czyssrs/FinQA"
PINNED = "0f16e2867befa6840783e58be38c9efb9229d742"
SEED = 20261125
N_HOLDOUT, N_DEV = 500, 150
OUT = ROOT / "eval" / "testset" / "ext_finqa.jsonl"
SCREENED = ROOT / "eval" / "testset" / "ext_finqa_screening.json"
MANIFEST = ROOT / "corpus" / "ext_finqa.json"
_ID = re.compile(r"^([A-Z.\-]+)/(\d{4})/page_(\d+)\.pdf-(\d+)$")
_NUM = re.compile(r"-?(?:\d[\d,]*(?:\.\d+)?|\.\d+)")


# ---------------------------------------------------------------- answers

def written_number(answer: str) -> tuple[Decimal, int, bool] | None:
    """(value, decimals as written, is a percentage) of a written answer such as "$ 18.6" or "-21%"."""
    text = answer.replace("$", "").replace(" ", "")
    m = _NUM.search(text)
    if not m:
        return None
    raw = m.group(0).replace(",", "")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    return value, decimals, text.rstrip().endswith("%")


def rounds_to(written: Decimal, decimals: int, computed: Decimal) -> bool:
    if (written < 0) != (computed < 0) and written != 0 and computed != 0:
        return False
    if computed != 0 and abs(written - computed) / abs(computed) <= Decimal("0.01"):
        return True
    return written == computed.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def reference(qa: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """The reference in the project's fields, or (None, screening rule)."""
    answer, exe = str(qa.get("answer", "")).strip(), qa.get("exe_ans")
    if isinstance(exe, str):
        if exe not in ("yes", "no") or answer.lower() != exe:
            return None, "S3"
        return {"gold_answer": exe, "gold_unit": "yesno", "gold_value": None}, None
    if not answer:
        return None, "S1"
    parsed = written_number(answer)
    if parsed is None or exe is None:
        return None, "S2"
    written, decimals, percent = parsed
    computed = Decimal(str(exe))
    if percent and rounds_to(written, decimals, computed * 100):         # "14.1%" and 0.141
        return {"gold_answer": answer, "gold_unit": "percent", "gold_value": float(round(computed * 100, 4))}, None
    if rounds_to(written, decimals, computed):
        return {"gold_answer": answer, "gold_unit": "percent" if percent else "number",
                "gold_value": float(round(computed, 5))}, None
    return None, "S2"


# ---------------------------------------------------------------- documents

def detok(text: str) -> str:
    """Undo FinQA's tokenisation where it changes how numbers and quotes read."""
    t = re.sub(r"(?<=[a-z]) 2019s\b", "'s", text)                       # a mis-decoded apostrophe
    t = re.sub(r"\b201[cd]\b", '"', t)
    t = re.sub(r"\$\s+(?=[\d(.])", "$", t)
    t = re.sub(r"\(\s+", "(", t)
    t = re.sub(r"\s+\)", ")", t)
    t = re.sub(r"(?<=\d)\s+%", "%", t)
    t = re.sub(r"\s+([,;:])", r"\1", t)
    t = re.sub(r"\s+\.(?=\s|$)", ".", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def page_html(ticker: str, year: str, page: str, item: dict[str, Any]) -> str:
    out = ["<html><head><meta charset=\"utf-8\"></head><body>",
           f"<p>{ticker} annual report {year}, page {page} (text as distributed with FinQA).</p>"]
    out += [f"<p>{html.escape(detok(s))}</p>" for s in item["pre_text"] if s.strip() and s.strip() != "."]
    out.append("<table>")
    for row in item["table"]:
        out.append("<tr>" + "".join(f"<td>{html.escape(detok(c))}</td>" for c in row) + "</tr>")
    out.append("</table>")
    out += [f"<p>{html.escape(detok(s))}</p>" for s in item["post_text"] if s.strip() and s.strip() != "."]
    out.append("</body></html>")
    return "\n".join(out) + "\n"


def doc_key(ticker: str, year: str, page: str) -> str:
    return f"FINQA_{ticker}_{year}_P{page}"


# ---------------------------------------------------------------- build

def stratified(rows: list[dict[str, Any]], n: int, rng: random.Random) -> set[str]:
    """n ids, drawn within strata (program steps 1 / 2 / 3+; yes/no apart) in proportion to their size."""
    strata: dict[str, list[str]] = defaultdict(list)
    for r in sorted(rows, key=lambda r: r["id"]):
        strata["yesno" if r["gold_unit"] == "yesno" else f"steps{min(r['steps'], 3)}"].append(r["id"])
    total = len(rows)
    quota = {k: n * len(v) / total for k, v in strata.items()}
    take = {k: int(q) for k, q in quota.items()}
    for k in sorted(quota, key=lambda k: quota[k] - take[k], reverse=True)[: n - sum(take.values())]:
        take[k] += 1
    chosen: set[str] = set()
    for k in sorted(strata):
        chosen.update(rng.sample(strata[k], take[k]))
    return chosen


def convert(items: list[dict[str, Any]], upstream_split: str) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    rows, screened = [], []
    seen: set[tuple[str, str]] = set()
    for item in items:
        m = _ID.match(item["id"])
        if not m:
            screened.append({"source_id": item["id"], "rule": "id"})
            continue
        ticker, year, page, k = m.groups()
        qa = item["qa"]
        ref, rule = reference(qa)
        key = (doc_key(ticker, year, page), qa["question"].strip().lower())
        if ref is None or key in seen:
            screened.append({"source_id": item["id"], "rule": rule or "duplicate"})
            continue
        seen.add(key)
        ops = re.findall(r"([a-z_]+)\(", qa["program"])
        rows.append({
            "id": f"fq-{ticker}-{year}-p{page}-{k}", "question": qa["question"].strip(), "type": "calculation",
            "companies": [ticker], "answerable": True, "source": "finqa", "source_id": item["id"],
            "source_split": upstream_split, "scope_docs": [key[0]], **ref,
            "gold_formula": qa["program"], "steps": len(ops),
            # the page is the document, so any chunk of it counts as the evidence page; FinQA's own row and
            # sentence pointers are kept as published
            "gold_evidence": [{"doc": key[0], "whole_document": True}], "finqa_gold_inds": sorted(qa.get("gold_inds", {})),
            "ops": sorted(set(ops)),
        })
    return rows, screened


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--finqa", required=True, help="a clone of github.com/czyssrs/FinQA")
    ap.add_argument("--docs", help="write the report pages of the selected questions here as <doc_key>.html")
    ap.add_argument("--all-docs", action="store_true", help="with --docs: pages of every converted question, not only dev and holdout")
    ap.add_argument("--check", action="store_true", help="fail if the files in the repository differ from what would be written")
    args = ap.parse_args()
    clone = Path(args.finqa)
    head = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != PINNED:
        print(f"FinQA clone is at {head or 'unknown'}, expected {PINNED}", file=sys.stderr)
        return 2

    def load(name: str) -> list[dict[str, Any]]:
        blob = subprocess.run(["git", "-C", str(clone), "show", f"{PINNED}:dataset/{name}.json"], capture_output=True)
        return json.loads(blob.stdout)

    upstream = {"dev": load("dev"), "test": load("test")}
    by_id = {item["id"]: item for items in upstream.values() for item in items}
    rows_dev, screened_dev = convert(upstream["dev"], "dev")
    rows_test, screened_test = convert(upstream["test"], "test")
    rng = random.Random(SEED)
    holdout = stratified(rows_test, N_HOLDOUT, rng)
    dev = stratified(rows_dev, N_DEV, rng)
    for r in rows_test:
        r["split"] = "holdout" if r["id"] in holdout else "reserve"
    for r in rows_dev:
        r["split"] = "dev" if r["id"] in dev else "reserve-dev"
    rows = sorted(rows_dev + rows_test, key=lambda r: (r["split"], r["id"]))
    testset = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    screening = {
        "source": UPSTREAM, "commit": PINNED, "licence": "MIT",
        "rules": {"S1": "written answer empty", "S2": "written answer and program result disagree",
                  "S3": "yes/no program with another written answer", "duplicate": "same question on the same page",
                  "id": "id not of the form TICKER/YEAR/page_N.pdf-K"},
        "counts": {"dev": {"upstream": len(upstream["dev"]), "kept": len(rows_dev), **Counter(s["rule"] for s in screened_dev)},
                   "test": {"upstream": len(upstream["test"]), "kept": len(rows_test), **Counter(s["rule"] for s in screened_test)}},
        "screened": sorted(screened_dev + screened_test, key=lambda s: s["source_id"]),
    }

    # documents: the pages of the questions that will be run (dev and holdout), or of all of them
    wanted = [r for r in rows if args.all_docs or r["split"] in ("dev", "holdout")]
    docs: dict[str, dict[str, Any]] = {}
    for r in wanted:
        ticker, year, page, _ = _ID.match(r["source_id"]).groups()      # type: ignore[union-attr]
        key = r["scope_docs"][0]
        if key in docs:
            continue
        text = page_html(ticker, year, page, by_id[r["source_id"]])
        docs[key] = {"doc_key": key, "company": f"{ticker} (FinQA page {page}, {year})", "ticker": ticker, "aliases": [],
                     "match_ticker": False, "form_type": "10-K", "fiscal_year": int(year), "fiscal_period": "FY",
                     "source_format": "html", "source": "finqa", "source_id": f"{ticker}/{year}/page_{page}.pdf",
                     "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "bytes": len(text.encode("utf-8")),
                     "_html": text}
    manifest = {
        "corpus_version": "ext-finqa-1.0",
        "note": "Report pages of the FinQA questions in eval/testset/ext_finqa.jsonl (splits dev and holdout), generated by "
                "scripts/build_external_finqa.py --docs from the FinQA repository at the pinned commit. One document per page.",
        "sources": {"finqa": {"site": UPSTREAM, "commit": PINNED, "licence": "MIT"}},
        "documents": [{k: v for k, v in d.items() if k != "_html"} for d in sorted(docs.values(), key=lambda d: d["doc_key"])],
    }
    manifest_text = json.dumps(manifest, indent=1, ensure_ascii=False) + "\n"
    screening_text = json.dumps(screening, indent=1, ensure_ascii=False) + "\n"

    splits = Counter(r["split"] for r in rows)
    print(f"upstream dev {len(upstream['dev'])} -> kept {len(rows_dev)}; test {len(upstream['test'])} -> kept {len(rows_test)}")
    print("screened:", dict(Counter(s["rule"] for s in screened_dev + screened_test)))
    print("splits:", dict(splits), "| documents:", len(docs))
    for split in ("dev", "holdout"):
        part = [r for r in rows if r["split"] == split]
        print(f"  {split}: steps {dict(sorted(Counter(min(r['steps'], 3) for r in part).items()))} "
              f"units {dict(Counter(r['gold_unit'] for r in part))} tickers {len({r['companies'][0] for r in part})}")

    if args.check:
        same = (OUT.read_text(encoding="utf-8") == testset and SCREENED.read_text(encoding="utf-8") == screening_text
                and (args.all_docs or MANIFEST.read_text(encoding="utf-8") == manifest_text))
        print("check:", "identical" if same else "DIFFERENT")
        return 0 if same else 1
    OUT.write_text(testset, encoding="utf-8")
    SCREENED.write_text(screening_text, encoding="utf-8")
    if not args.all_docs:
        MANIFEST.write_text(manifest_text, encoding="utf-8")
    if args.docs:
        out = Path(args.docs)
        out.mkdir(parents=True, exist_ok=True)
        for d in docs.values():
            (out / f"{d['doc_key']}.html").write_text(d["_html"], encoding="utf-8")
        print(f"wrote {len(docs)} pages to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
