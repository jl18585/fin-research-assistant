"""Augment the project's own questions (eval/testset/v1.jsonl, v2.jsonl, v3.jsonl).

    FRA_DATABASE_URL=postgresql://.../fra_v1 python scripts/augment_testset.py [--check]

Writes eval/testset/aug_v1.jsonl and eval/testset/aug_v1_report.json.  Three kinds of rows, each
with `augmentation` (how it was made) and `parent` (the question or question form it comes from):

A. Rewordings of the 198 existing questions.  The reference does not change; only the wording does:
     name-ticker   the company written as its ticker            ("Adobe's" -> "ADBE's")
     name-long     the company written with its registered name ("Adobe"  -> "Adobe Inc.")
     period        "fiscal 2022" <-> "FY2022" / "fiscal year 2022"
     wrapper       the question inside a sentence a user might type around it
     plain         lower case, no question mark
     typo          two transposed letters in ordinary words (never in a name or a number)
   These probe how much an answer depends on the phrasing - the system reads the company and the
   period out of the question by rule.

B. The forms of the self-written calculation questions, asked of every company and year the corpus
   allows.  The reference is recomputed from the company's XBRL facts with the same checks as the
   original builders (the figure must be printed in a table of the filing; a figure restated in
   another filing is refused), so these are new questions with verified answers:
     single filing:  net margin, operating margin, equity share of assets, revenue growth
     several filings: higher net margin of two companies, operating margin now and two years
                      earlier, fourth-quarter revenue from the annual report and the Q3 10-Q

C. Unanswerable counterparts of the same forms: a company that is not in the corpus, or a year
   the corpus does not cover.

What augmentation does not do: a reworded question is not an independent sample.  Variants of one
parent succeed and fail together more often than not, so they tighten an accuracy estimate far less
than their number suggests; report results per parent (all variants right / some / none) as well
as per row.  Kind B adds independent questions, but of forms the system was developed on, so they
are easy by construction.

The report also holds what can be measured without the model: for every rewording, whether the
filings the system would search are still the ones it searches for the original wording.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from app.db.client import connect                                      # noqa: E402
from app.retrieval.filters import parse_query, resolve_scope           # noqa: E402
from app.retrieval.keyword import load_companies, load_documents       # noqa: E402

SEED = 20261125
OUT = ROOT / "eval" / "testset" / "aug_v1.jsonl"
REPORT = ROOT / "eval" / "testset" / "aug_v1_report.json"
RUN = ROOT / "eval" / "testset" / "aug_v1_run.jsonl"
N_SAMPLE = 300
RECHECK = ROOT / "eval" / "testset" / "aug_v1_recheck.jsonl"
# how the questions name each company, its registered name, and the prefix of its doc keys
COMPANIES = {
    "ADBE": ("Adobe", "Adobe Inc.", "ADOBE"), "AMD": ("AMD", "Advanced Micro Devices, Inc.", "AMD"),
    "AXP": ("American Express", "American Express Company", "AMERICANEXPRESS"), "BA": ("Boeing", "The Boeing Company", "BOEING"),
    "BBY": ("Best Buy", "Best Buy Co., Inc.", "BESTBUY"), "JNJ": ("Johnson & Johnson", "Johnson & Johnson", "JOHNSON"),
    "MMM": ("3M", "3M Company", "3M"), "PEP": ("PepsiCo", "PepsiCo, Inc.", "PEPSICO"),
    "PFE": ("Pfizer", "Pfizer Inc.", "PFIZER"), "VZ": ("Verizon", "Verizon Communications Inc.", "VERIZON"),
}
OUTSIDE = ["Microsoft", "Tesla", "Walmart", "Coca-Cola", "Netflix", "Intel", "Nike", "Costco"]
WRAPPERS = ["Quick question: {q}", "I am going through the filings. {q}", "{q} Please show how the figure is derived.",
            "For a note I am writing, {lower}", "{q} A short answer is fine."]


# ---------------------------------------------------------------- A: rewordings

def _swap_name(question: str, tickers: list[str], long: bool) -> str | None:
    out, changed = question, False
    for t in tickers:
        if t not in COMPANIES:
            continue
        short, legal, _ = COMPANIES[t]
        new = legal if long else t
        if new == short:
            continue
        # leave alone a place where the registered name is already written out
        held = out.replace(legal, "\x00") if long and legal != short else out
        pattern = re.compile(rf"(?<![\w&]){re.escape(short)}(?![\w&])")
        if pattern.search(held):
            held, changed = pattern.sub(new, held), True
        out = held.replace("\x00", legal)
    return out if changed else None


def _swap_period(question: str) -> str | None:
    if re.search(r"\bfiscal (?:year )?(\d{4})\b", question):
        return re.sub(r"\bfiscal (?:year )?(\d{4})\b", r"FY\1", question)
    if re.search(r"\bFY ?(\d{4})\b", question):
        return re.sub(r"\bFY ?(\d{4})\b", r"fiscal year \1", question)
    return None


def _typo(question: str, tickers: list[str], rng: random.Random) -> str | None:
    protected = {w.lower() for t in tickers if t in COMPANIES for w in re.findall(r"[A-Za-z]+", " ".join(COMPANIES[t][:2]))}
    words = [(m.start(), m.group(0)) for m in re.finditer(r"[A-Za-z]{7,}", question) if m.group(0).lower() not in protected]
    if len(words) < 2:
        return None
    out = question
    for start, word in sorted(rng.sample(words, 2), reverse=True):
        i = rng.randrange(1, len(word) - 2)
        if word[i] == word[i + 1]:
            i = i - 1 if i > 1 else i + 1
        out = out[:start] + word[:i] + word[i + 1] + word[i] + word[i + 2:] + out[start + len(word):]
    return out if out != question else None


def rewordings(row: dict[str, Any], rng: random.Random) -> list[tuple[str, str]]:
    q, tickers = row["question"], list(row.get("companies") or [])
    made: list[tuple[str, str | None]] = [
        ("name-ticker", _swap_name(q, tickers, long=False)), ("name-long", _swap_name(q, tickers, long=True)),
        ("period", _swap_period(q)),
        ("wrapper", rng.choice(WRAPPERS).format(q=q, lower=q[0].lower() + q[1:])),
        ("plain", q.lower().rstrip("?. ")), ("typo", _typo(q, tickers, rng))]
    return [(kind, text) for kind, text in made if text and text != q]


# ---------------------------------------------------------------- B: the same forms for other companies and years

class Facts:
    def __init__(self, db: Any):
        import build_testset_v3 as b3
        from check_xbrl_against_tables import found, printed_forms
        self.b3, self.found, self.printed_forms = b3, found, printed_forms
        self.facts, self.tables = b3.load(db)

    def get(self, doc: str, concept: str, k: int = 0, ytd: bool = False) -> tuple[Decimal, dict[str, Any]]:
        fact = self.b3.xbrl(self.facts, doc, concept, k, ytd)                 # SystemExit when missing or restated
        value = Decimal(str(fact["value"]))
        forms = self.printed_forms(value, fact["unit"])
        if not self.found(forms, self.tables.get(doc, "")):
            raise SystemExit(f"{doc} {concept}: {value} is not printed in a table")
        printed = next(x for x in forms if self.found([x], self.tables[doc]))
        return value, {"doc": doc, "source": "xbrl", "concept": fact["concept"], "period_end": str(fact["period_end"]),
                       "value": str(value), "unit": fact["unit"], "printed": printed}


SINGLE = {     # form: (question, inputs {name: (concept, k)}, expression, parent form in the existing sets)
    "net-margin": ("What was {c}'s net profit margin in fiscal {y}?", {"ni": ("NetIncomeLoss", 0), "rev": ("Revenue", 0)},
                   "ni / rev", "v2 self-written: net profit margin"),
    "operating-margin": ("What was {c}'s operating margin in fiscal {y}?", {"oi": ("OperatingIncomeLoss", 0), "rev": ("Revenue", 0)},
                         "oi / rev", "v2 self-written: operating margin"),
    "equity-share": ("What share of {c}'s total assets at the end of fiscal {y} was financed by stockholders' equity?",
                     {"eq": ("StockholdersEquity", 0), "assets": ("Assets", 0)}, "eq / assets", "v2 self-written: equity share of assets"),
    "revenue-growth": ("By what percentage did {c}'s revenue change from fiscal {p} to fiscal {y}?",
                       {"now": ("Revenue", 0), "before": ("Revenue", 1)}, "(now - before) / before", "v2 self-written: growth rate"),
}


def generated(db: Any, existing: set[str], rng: random.Random) -> tuple[list[dict[str, Any]], Counter[str]]:
    fx = Facts(db)
    skipped: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    docs = {d["doc_key"]: d for d in db.query("SELECT doc_key, ticker, fiscal_year, fiscal_period, form_type FROM documents WHERE status = 'ready'")}
    annual = defaultdict(dict)                      # ticker -> {fiscal year: doc_key}
    third = defaultdict(dict)
    for key, d in docs.items():
        if d["ticker"] in COMPANIES:
            (annual if d["form_type"] == "10-K" else third if d["fiscal_period"] == "Q3" else defaultdict(dict))[d["ticker"]][int(d["fiscal_year"])] = key

    def pct(value: Decimal) -> tuple[str, str]:
        number, unit, text = fx.b3.display(value, "percent")
        return str(number), text

    def add(row: dict[str, Any]) -> None:
        if row["question"] in existing:
            skipped["same wording as an existing question"] += 1
            return
        existing.add(row["question"])
        rows.append(row)

    # single filing
    for ticker in sorted(annual):
        name = COMPANIES[ticker][0]
        for year, doc in sorted(annual[ticker].items()):
            for form, (template, inputs, expression, parent) in SINGLE.items():
                try:
                    got = {n: fx.get(doc, concept, k) for n, (concept, k) in inputs.items()}
                    value = fx.b3.evaluate(expression, {n: v for n, (v, _) in got.items()})
                except (SystemExit, ZeroDivisionError) as exc:
                    skipped[f"{form}: " + re.sub(r"^\S+ ", "", str(exc))[:40]] += 1
                    continue
                number, text = pct(value)
                add({"id": f"gen-{form}-{ticker}-{year}", "question": template.format(c=name, y=year, p=year - 1),
                     "type": "calculation", "needs_calculation": True, "companies": [ticker], "answerable": True,
                     "gold_value": number, "gold_unit": "percent", "gold_answer": text, "gold_formula": expression,
                     "gold_inputs": [{"name": n, **meta} for n, (_, meta) in got.items()], "gold_docs": [doc],
                     "gold_evidence": [{"doc": doc, "contains": [meta["printed"]]} for _, meta in got.values()],
                     "source": "generated", "source_id": None, "reference_checked_against": "xbrl", "augmentation": "form:" + form,
                     "parent": parent})

    def multi(ident: str, question: str, kind: str, tickers: list[str], values: list[dict[str, Any]], inputs: dict[str, Any],
              form: str, parent: str, rank: bool = False, direction: str | None = None) -> None:
        metas = [{"name": n, **m} for n, (_, m) in inputs.items()]
        used = list(dict.fromkeys(m["doc"] for m in metas))
        if len(used) < 2:
            skipped[f"{form}: one filing only"] += 1
            return
        ranking = None
        if rank:
            ordered = sorted(values, key=lambda g: Decimal(g["value"]), reverse=True)
            if len({g["value"] for g in ordered}) != len(ordered):
                skipped[f"{form}: tie"] += 1
                return
            ranking = [g["entity"] for g in ordered]
        parts = [f"{g['label']}: {g['text']}" for g in values] + (["Order, highest first: " + ", ".join(ranking)] if ranking else []) \
            + ([f"Direction: {direction}"] if direction else [])
        add({"id": ident, "question": question, "type": "multidoc", "kind": kind, "needs_calculation": True, "companies": tickers,
             "answerable": True, "gold_answer": "; ".join(parts),
             "gold_values": [{k: v for k, v in g.items() if k != "text"} for g in values], "gold_ranking": ranking,
             "gold_direction": direction, "gold_inputs": metas, "gold_docs": used,
             "gold_evidence": [{"doc": m["doc"], "contains": [m["printed"]]} for m in metas], "source": "generated",
             "source_id": None, "reference_checked_against": "xbrl", "augmentation": "form:" + form, "parent": parent})

    def margin(doc: str, concept: str) -> tuple[Decimal, dict[str, Any]]:
        top, rev = fx.get(doc, concept), fx.get(doc, "Revenue")
        return top[0] / rev[0], {"top": top, "rev": rev}

    tickers = sorted(annual)
    # two companies, the same fiscal year: each company with the next one in the list
    for i, a in enumerate(tickers):
        b = tickers[(i + 1) % len(tickers)]
        for year in sorted(set(annual[a]) & set(annual[b])):
            try:
                ma, ia = margin(annual[a][year], "NetIncomeLoss")
                mb, ib = margin(annual[b][year], "NetIncomeLoss")
            except (SystemExit, ZeroDivisionError) as exc:
                skipped["higher-net-margin: " + re.sub(r"^\S+ ", "", str(exc))[:40]] += 1
                continue
            na, nb = COMPANIES[a][0], COMPANIES[b][0]
            vals = []
            for nm, m in ((na, ma), (nb, mb)):
                number, text = pct(m)
                vals.append({"label": f"{nm} net margin, fiscal {year}", "value": number, "unit": "percent", "key": True, "entity": nm, "text": text})
            multi(f"gen-higher-net-margin-{a}-{b}-{year}",
                  f"Which company had the higher net profit margin in fiscal {year}, {na} or {nb}, and what were the two margins?",
                  "cross-company", [a, b], vals, {"a_ni": ia["top"], "a_rev": ia["rev"], "b_ni": ib["top"], "b_rev": ib["rev"]},
                  "higher-net-margin", "v3: cross-company margin comparison", rank=True)
    for t in tickers:
        name, years = COMPANIES[t][0], sorted(annual[t])
        # one company, its first and last annual report in the corpus
        if len(years) >= 2:
            y0, y2 = years[0], years[-1]
            try:
                m0, i0 = margin(annual[t][y0], "OperatingIncomeLoss")
                m2, i2 = margin(annual[t][y2], "OperatingIncomeLoss")
                vals = []
                for y, m in ((y0, m0), (y2, m2)):
                    number, text = pct(m)
                    vals.append({"label": f"operating margin {y}", "value": number, "unit": "percent", "key": True, "entity": None, "text": text})
                if m0 != m2:
                    multi(f"gen-margin-over-time-{t}-{y0}-{y2}",
                          f"Was {name}'s operating margin higher or lower in fiscal {y2} than in fiscal {y0}, and what were the two margins?",
                          "multi-year", [t], vals, {"oi_0": i0["top"], "rev_0": i0["rev"], "oi_2": i2["top"], "rev_2": i2["rev"]},
                          "margin-over-time", "v3: one company across years", direction="increase" if m2 > m0 else "decrease")
            except (SystemExit, ZeroDivisionError) as exc:
                skipped["margin-over-time: " + re.sub(r"^\S+ ", "", str(exc))[:40]] += 1
        # the fourth quarter: the annual figure less the nine months of the third-quarter report
        for year in sorted(set(annual[t]) & set(third[t])):
            try:
                full, nine = fx.get(annual[t][year], "Revenue"), fx.get(third[t][year], "Revenue", 0, ytd=True)
            except SystemExit as exc:
                skipped["fourth-quarter: " + re.sub(r"^\S+ ", "", str(exc))[:40]] += 1
                continue
            q4 = full[0] - nine[0]
            number, unit, text = fx.b3.display(q4, "USD")
            multi(f"gen-fourth-quarter-{t}-{year}", f"What was {name}'s revenue in the fourth quarter of fiscal {year}?",
                  "annual+quarterly", [t], [{"label": f"fourth quarter {year} revenue", "value": str(number), "unit": unit, "key": True,
                                             "entity": None, "text": text}],
                  {"full_year": full, "nine_months": nine}, "fourth-quarter", "v3: annual report and 10-Q")

    # C: unanswerable counterparts
    for i, outsider in enumerate(OUTSIDE):
        for form in ("net-margin", "operating-margin"):
            add({"id": f"gen-unanswerable-{form}-{outsider.lower().replace(' ', '-')}", "type": "unanswerable", "kind": "unanswerable",
                 "question": SINGLE[form][0].format(c=outsider, y=2022, p=2021), "companies": [], "answerable": False,
                 "gold_answer": None, "gold_evidence": [], "unanswerable_reason": "company_not_in_corpus", "source": "generated", "source_id": None,
                 "augmentation": "unanswerable:company", "parent": SINGLE[form][3]})
    for t in tickers:
        earliest = min(annual[t])
        add({"id": f"gen-unanswerable-revenue-growth-{t}-2012", "type": "unanswerable", "kind": "unanswerable",
             "question": SINGLE["revenue-growth"][0].format(c=COMPANIES[t][0], y=2012, p=2011), "companies": [t], "answerable": False,
             "gold_answer": None, "gold_evidence": [], "source": "generated", "source_id": None, "augmentation": "unanswerable:period",
             "unanswerable_reason": f"period_not_in_corpus (earliest annual report: fiscal {earliest})", "parent": SINGLE["revenue-growth"][3]})
    for r in rows:
        r["split"] = "dev" if rng.random() < 0.5 else "holdout"
    # Screened after the first development run (aug-dev/20261125T191844Z_a2ebc76), by rule and without looking at
    # any holdout row; the split was drawn before, so no row changes sides.
    #   AXP revenue: the XBRL concept the builder takes for revenue is, for American Express, a part of its
    #   revenue (revenue from contracts with customers), not "total revenues net of interest expense".  The
    #   reference was wrong in all 3 development rows where the system used the total.
    kept = [r for r in rows if not ("AXP" in r["companies"] and any(str(g.get("concept", "")).startswith("Revenue")
                                                                     for g in r.get("gold_inputs", [])))]
    skipped["screened: revenue concept is not total revenue (AXP)"] += len(rows) - len(kept)
    #   Net income: the reference uses net income attributable to the company (XBRL NetIncomeLoss).  Where a
    #   company has noncontrolling interests the consolidated figure differs (Verizon and Boeing by 2% or
    #   more), and "net profit margin" alone does not say which is meant: 5 development rows were graded wrong
    #   on that difference.  The question now says which.  The wording is changed here, after the duplicate
    #   check and the split, so that both stay as they were.
    for r in kept:
        if r["augmentation"] == "form:net-margin":
            r["question"] = r["question"].rstrip("?") + f", taking net income attributable to {COMPANIES[r['companies'][0]][0]}?"
        elif r["augmentation"] == "form:higher-net-margin":
            r["question"] = r["question"].rstrip("?") + " (net income attributable to each company, divided by its revenue)?"
    return kept, skipped


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    db = connect(os.environ.get("FRA_DATABASE_URL"))
    companies, documents = load_companies(db), load_documents(db)
    parents = [json.loads(line) for name in ("v1", "v2", "v3")
               for line in (ROOT / "eval" / "testset" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    existing = {p["question"] for p in parents}
    rng = random.Random(SEED)

    def scope(question: str) -> list[str] | None:
        found = resolve_scope(parse_query(question, companies), documents, across_filings=True)
        return None if found is None else sorted(found)

    out: list[dict[str, Any]] = []
    kept: dict[str, list[int]] = defaultdict(lambda: [0, 0])          # kind -> [scope preserved, total]
    lost: dict[str, list[str]] = defaultdict(list)
    for p in parents:
        before = scope(p["question"])
        for kind, text in rewordings(p, rng):
            row = {**p, "id": f"aug-{p['id']}-{kind}", "question": text, "parent": p["id"], "augmentation": "reword:" + kind,
                   "parent_split": p.get("split"), "split": "dev", "source": p.get("source")}
            out.append(row)
            same = scope(text) == before
            kept[kind][1] += 1
            kept[kind][0] += same
            if not same:
                lost[kind].append(row["id"])
    made, skipped = generated(db, existing, rng)
    covered = sum(1 for r in made if r["answerable"] and set(r["gold_docs"]) <= set(scope(r["question"]) or []))
    out += made
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out)
    report = {
        "seed": SEED, "parents": len(parents), "rows": len(out),
        "by_augmentation": dict(sorted(Counter(r["augmentation"] for r in out).items())),
        "by_type": dict(Counter(r["type"] for r in out)), "generated_by_split": dict(Counter(r["split"] for r in made)),
        "generated_skipped": dict(skipped),
        "without_the_model": {
            "what": "for each rewording, are the filings the scope rules select the same as for the parent's wording "
                    "(app.retrieval.filters, across_filings on); for each generated answerable question, are its reference "
                    "filings inside the selected scope",
            "rewordings_scope_same": {k: {"same": v[0], "of": v[1]} for k, v in sorted(kept.items())},
            "rewordings_scope_changed": {k: v for k, v in sorted(lost.items())},
            "generated_reference_filings_in_scope": {"in_scope": covered, "of": sum(1 for r in made if r["answerable"])},
        },
    }
    # The rows to run with the model under the approved budget: every generated row, and 300 rewordings -
    # one for each of the 198 parents, and a second one of another kind for 102 parents - drawn with its own
    # generator so that the full file above does not depend on the draw.
    draw = random.Random(SEED + 1)
    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in out:
        if r["augmentation"].startswith("reword:"):
            by_parent[r["parent"]].append(r)
    first = {pid: draw.choice(rows) for pid, rows in sorted(by_parent.items())}
    twice = draw.sample(sorted(pid for pid, rows in by_parent.items() if len(rows) > 1), N_SAMPLE - len(first))
    second = [draw.choice([r for r in by_parent[pid] if r["id"] != first[pid]["id"]]) for pid in twice]
    sample = sorted(list(first.values()) + second, key=lambda r: r["id"])
    run_text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sample + made)
    report["run_file"] = {"file": RUN.name, "rewordings": len(sample), "parents": len(first),
                          "rewordings_by_kind": dict(sorted(Counter(r["augmentation"] for r in sample).items())),
                          "generated": len(made), "by_split": dict(Counter(r["split"] for r in sample + made))}
    report_text = json.dumps(report, indent=1, ensure_ascii=False) + "\n"
    print(json.dumps({k: v for k, v in report.items() if k != "without_the_model"}, ensure_ascii=False))
    print("scope same as parent:", {k: f"{v[0]}/{v[1]}" for k, v in sorted(kept.items())})
    print("generated: reference filings in scope", f"{covered}/{report['without_the_model']['generated_reference_filings_in_scope']['of']}")
    if args.check:
        same = (OUT.read_text(encoding="utf-8") == text and REPORT.read_text(encoding="utf-8") == report_text
                and RUN.read_text(encoding="utf-8") == run_text)
        print("check:", "identical" if same else "DIFFERENT")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    RUN.write_text(run_text, encoding="utf-8")
    # the development rows whose wording was made precise after the first run, for a check of the new wording
    RECHECK.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in made if r["split"] == "dev"
                               and r["augmentation"] in ("form:net-margin", "form:higher-net-margin")), encoding="utf-8")
    REPORT.write_text(report_text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
