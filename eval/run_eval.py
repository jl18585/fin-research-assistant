"""End-to-end evaluation of a pipeline configuration (plan A5).

    python eval/run_eval.py --config fixed-hybrid-haiku55 --testset eval/testset/v0.jsonl --embedder fastembed

For every question: retrieve, call the model once, validate, store the answer
and its citations, and grade what can be graded automatically:

* unanswerable -> correct iff the system abstained;
* table        -> correct iff the gold figure is written in the answer
                  (as written in the filing, or the same amount at another scale);
* fact         -> left ungraded here (`auto_correct: null`); graded by a person
                  with `eval/apply_grades.py`.

The run is written to `eval_runs` / `eval_results`, the answers to `answers` /
`citations`.  `--budget-usd` stops the run before the model spend exceeds it.
"""

from __future__ import annotations

import re

import argparse
import dataclasses
import json
import sys
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import Database, connect                                  # noqa: E402
from app.llm.client import AnthropicClient, LLMClient                         # noqa: E402
from app.orchestration.fixed_pipeline import PipelineResult, answer_question  # noqa: E402
from app.orchestration.agent import run_agent  # noqa: E402
from app.retrieval.embedder import Embedder                                   # noqa: E402
from app.retrieval.keyword import load_companies                              # noqa: E402
from app.tools.numparse import extract_numbers                                # noqa: E402
from eval.common import (answer_key_rank, corpus_version, covers, evidence_ranks, load_testset,   # noqa: E402
                         make_embedder, passage_ranks, start_run)
from eval.configs import PIPELINES, needs_embedder, pipeline_config   # noqa: E402

_SCALES = {"thousand": Decimal(1000), "million": Decimal(10) ** 6, "billion": Decimal(10) ** 9}


def table_answer_correct(answer: str, gold_value: float | int, gold_unit: str) -> bool:
    gold = abs(Decimal(str(gold_value)))
    scale = next((v for k, v in _SCALES.items() if k in gold_unit.lower()), Decimal(1))
    for n in extract_numbers(answer):
        if abs(n.mantissa) == gold and n.scale in (Decimal(1), scale):
            return True
        if abs(n.value) == gold * scale:
            return True
    return False


NUMERIC_REL_TOL = Decimal("0.01")          # docs/version-plan.md, V2: relative error <= 1%, or equal after rounding


def _numeric_match(written: Decimal, decimals: int, gold: Decimal) -> bool:
    written, gold = abs(written), abs(gold)
    if gold != 0 and abs(written - gold) / gold <= NUMERIC_REL_TOL:
        return True
    return written == gold.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)


def numeric_answer_correct(answer: str, gold_value: str | float | int, gold_unit: str) -> bool:
    """Does the answer state the reference number?  Magnitude only: the sign is often carried by a
    word ("fell by 65.35%"), so direction is left to the person who reviews the grades."""
    gold = Decimal(str(gold_value))
    scale = next((v for k, v in _SCALES.items() if k in gold_unit.lower()), Decimal(1))
    for n in extract_numbers(answer):
        if gold_unit in ("percent", "pp"):
            if n.scale == 1 and _numeric_match(n.mantissa, n.decimals, gold):
                return True
            # a share written as a plain ratio: "1.12" or "0.6821" for 111.56% and 68.21%
            if (gold_unit == "percent" and n.scale == 1 and not n.is_percent and not n.has_currency and n.decimals >= 2
                    and _numeric_match(n.mantissa, n.decimals, gold / 100)):
                return True
        elif gold_unit == "ratio":
            if n.scale == 1 and not n.is_percent and not n.has_currency and _numeric_match(n.mantissa, n.decimals, gold):
                return True
        elif gold_unit == "USD per share":
            if n.scale == 1 and not n.is_percent and _numeric_match(n.mantissa, n.decimals, gold):
                return True
        elif not n.is_percent:
            # an amount: "8,543" and "$8,543 million" for a reference in millions, or "$8.5 billion"
            if n.scale == 1 and _numeric_match(n.mantissa, n.decimals, gold):
                return True
            if n.scale != 1 and _numeric_match(n.mantissa, n.decimals, gold * scale / n.scale):
                return True
    return False


def loose_numeric_correct(answer: str, gold_value: str | float | int, gold_unit: str) -> bool:
    """For references that come without a unit (FinQA: "18.6", meaning millions because the table
    says so).  The answer is right when one of its numbers has the reference's digits: the printed
    figure as it stands ("$18.6 million", "18.6"), the same amount written out ("18,600,000" for a
    reference in thousands, millions or billions), or, for a percentage, the plain ratio.  Magnitude
    only, like numeric_answer_correct; looser than it, because the unit cannot be checked."""
    gold = Decimal(str(gold_value))
    if gold_unit == "percent":
        return numeric_answer_correct(answer, gold_value, "percent")
    for n in extract_numbers(answer):
        if n.is_percent:
            continue
        if _numeric_match(n.mantissa, n.decimals, gold):
            return True
        # an amount written with its scale and rounded: "$0.45 million" for 454,545 - equal after rounding to
        # the decimals the answer gives, when it gives at least two significant digits
        digits = len(str(abs(n.mantissa)).replace(".", "").lstrip("0"))
        if n.scale != 1 and digits >= 2 and any(_numeric_match(n.mantissa, n.decimals, gold * Decimal(10) ** k / n.scale)
                                                for k in (0, 3, 6, 9)):
            return True
        value = abs(n.mantissa * n.scale)             # the amount written out in full, or the other way round
        for power in (3, 6, 9):
            for ref in (abs(gold) * 10 ** power, abs(gold) / Decimal(10) ** power):
                if ref != 0 and abs(value - ref) / ref <= NUMERIC_REL_TOL:
                    return True
    return False


def yes_no_correct(answer: str, gold: str) -> bool | None:
    """A yes/no reference: decided by the answer's first word; None (a person grades it) when the
    answer does not open with yes or no."""
    first = re.match(r"\W*(yes|no)\b", answer.strip(), re.IGNORECASE)
    return None if first is None else first.group(1).lower() == gold.strip().lower()


def save_answer(db: Database, res: PipelineResult, model_config_id: int) -> int:
    payload = {"answer": res.answer, "claims": res.claims, "abstain_reason": res.abstain_reason,
               "issues": res.issues, "raw_status": res.raw_status, "validated": res.validated,
               "retrieved": res.retrieved, "filters": res.filters}
    answer_id = db.query(
        "INSERT INTO answers (question, answer_json, status, model_config_id, latency_ms, tokens_in, "
        "tokens_out, cost) VALUES (%(q)s::text, %(a)s::jsonb, %(s)s::text, %(c)s::bigint, %(l)s::int, "
        "%(ti)s::int, %(to)s::int, %(cost)s::numeric) RETURNING id",
        {"q": res.question, "a": payload, "s": res.status, "c": model_config_id,
         "l": res.latency_ms.get("total"), "ti": res.tokens_in, "to": res.tokens_out,
         "cost": res.cost_usd})[0]["id"]
    shown = {str(r["chunk_id"]) for r in res.retrieved}
    rows = [[answer_id, int(cid), claim.get("quote", ""), res.validated]
            for claim in res.claims for cid in claim.get("citations", []) if str(cid) in shown]
    if rows:
        db.copy_rows("citations", ["answer_id", "chunk_id", "quote", "verified"], rows)
    return int(answer_id)


def run(db: Database, llm: LLMClient, testset_path: Path, config_name: str, corpus: str,
        embedder: Embedder | None, budget_usd: float | None, limit: int | None,
        split: str | None = None) -> dict[str, Any]:
    cfg = pipeline_config(config_name)
    spec = PIPELINES[config_name]
    questions, testset_sha = load_testset(testset_path, split)
    if limit:
        questions = questions[:limit]
    companies = load_companies(db)
    emb_name = embedder.name if (embedder is not None and needs_embedder(spec["retrieval"])) else None
    cfg_id, run_id, sha, dirty = start_run(
        db, config_name=config_name, retrieval_mode=cfg.search.mode, k=cfg.search.k,
        params={"search": dataclasses.asdict(cfg.search), "validate": cfg.validate,
                "max_context_tokens": cfg.max_context_tokens}, llm=spec["llm"], embedding_model=emb_name,
        prompt_version=cfg.prompt_version, orchestration=spec.get("orchestration", "fixed"), testset_name=testset_path.name,
        testset_sha=testset_sha, corpus=corpus, summary={"state": "running"})

    rows: list[dict[str, Any]] = []
    spent = 0.0
    stopped_for_budget = False
    aborted: str | None = None
    for q in questions:
        if budget_usd is not None and spent >= budget_usd:
            stopped_for_budget = True
            break
        # a question asked about named filings (external sets whose questions were written with one
        # report open, e.g. FinQA): search those filings instead of deriving the scope from the wording
        q_cfg = (dataclasses.replace(cfg, search=dataclasses.replace(cfg.search, docs=tuple(q["scope_docs"])))
                 if q.get("scope_docs") else cfg)
        if spec.get("orchestration") == "agent":
            res = run_agent(db, llm, q["question"], q_cfg, companies, embedder)
        else:
            res = answer_question(db, llm, q["question"], q_cfg, companies, embedder)
        if res.status == "failed" and any(i["code"] == "MODEL_CALL_FAILED" and "client:" in i["message"]
                                          for i in res.issues):
            # the request itself is rejected (bad key, bad parameter): every further call would fail the same way
            aborted = res.issues[0]["message"]
            print(f"aborting: {aborted}", flush=True)
            break
        spent += res.cost_usd or 0.0
        answer_id = save_answer(db, res, cfg_id)
        gold = q.get("gold_evidence", [])
        shown = [(r["doc"], r["page_start"], r["page_end"]) for r in res.retrieved]
        ids = [int(r["chunk_id"]) for r in res.retrieved]
        texts = ({row["id"]: row["text"] for row in db.query(
            "SELECT id, text FROM chunks WHERE id = ANY (%(ids)s::bigint[])", {"ids": ids})} if ids else {})
        cited_ids = {str(c) for claim in res.claims for c in claim.get("citations", [])}
        cited = [(r["doc"], r["page_start"], r["page_end"]) for r in res.retrieved if str(r["chunk_id"]) in cited_ids]
        auto: bool | None
        if not q["answerable"]:
            auto = res.status == "abstained"
        elif res.status != "answered":
            auto = False
        elif q["type"] == "table":
            auto = table_answer_correct(res.answer, q["gold_value"], q["gold_unit"])
        elif q["type"] == "calculation" and q.get("gold_unit") == "yesno":
            auto = yes_no_correct(res.answer, q["gold_answer"])
        elif q["type"] == "calculation" and q.get("gold_value") is not None:
            check = loose_numeric_correct if q["gold_unit"] == "number" else numeric_answer_correct
            auto = check(res.answer, q["gold_value"], q["gold_unit"])
        elif q["type"] == "multidoc":
            # every key value of the reference is stated; order and direction are read by a person
            auto = all(numeric_answer_correct(res.answer, g["value"], g["unit"]) for g in q["gold_values"] if g["key"])
        else:
            auto = None
        row = {
            "question_id": q["id"], "type": q["type"], "answerable": q["answerable"],
            "question": q["question"], "gold_answer": q.get("gold_answer"),
            "status": res.status, "raw_status": res.raw_status, "answer": res.answer, "claims": res.claims,
            "abstain_reason": res.abstain_reason, "issues": res.issues, "auto_correct": auto,
            "calculations": res.calculations, "raw_calc_plan": res.raw_calc_plan, "model_calls": res.model_calls,
            "evidence_ranks_in_context": evidence_ranks(shown, gold),
            "passage_ranks_in_context": passage_ranks(
                [(r["doc"], r["page_start"], r["page_end"], texts.get(r["chunk_id"], "")) for r in res.retrieved], gold),
            "answer_key_rank_in_context": answer_key_rank(
                [(r["doc"], texts.get(r["chunk_id"], "")) for r in res.retrieved], q),
            "cites_gold_page": (any(covers(d, a, b, e) for d, a, b in cited for e in gold) if gold and cited else None),
            "n_context_chunks": len(res.retrieved), "retrieved": res.retrieved, "filters": res.filters,
            "tokens_in": res.tokens_in, "tokens_out": res.tokens_out, "cost_usd": res.cost_usd,
            "cache_read_tokens": res.cache_read_tokens, "cache_write_tokens": res.cache_write_tokens,
            "latency_ms": res.latency_ms, "model_calls": res.model_calls, "answer_id": answer_id,
            "raw_model_output": res.raw_model_output,
        }
        rows.append(row)
        print(f"{q['id']:8s} {res.status:9s} auto={str(auto):5s} in={res.tokens_in:6d} out={res.tokens_out:5d} "
              f"{res.latency_ms.get('total', 0):6d}ms  {res.answer[:90]!r}", flush=True)

    def med(values: list[float]) -> float | None:
        values = sorted(values)
        return values[len(values) // 2] if values else None

    called = [r for r in rows if r["model_calls"]]
    unans = [r for r in rows if not r["answerable"]]
    summary: dict[str, Any] = {
        "state": "aborted_model_rejects_requests" if aborted else (
            "stopped_for_budget" if stopped_for_budget else "complete"),
        "abort_reason": aborted,
        "n_questions": len(rows), "n_planned": len(questions),
        "status_counts": {s: sum(1 for r in rows if r["status"] == s) for s in ("answered", "abstained", "failed")},
        "by_type": {t: {"n": sum(1 for r in rows if r["type"] == t),
                        "answered": sum(1 for r in rows if r["type"] == t and r["status"] == "answered"),
                        "abstained": sum(1 for r in rows if r["type"] == t and r["status"] == "abstained"),
                        "failed": sum(1 for r in rows if r["type"] == t and r["status"] == "failed"),
                        "auto_correct": sum(1 for r in rows if r["type"] == t and r["auto_correct"] is True),
                        "auto_ungraded": sum(1 for r in rows if r["type"] == t and r["auto_correct"] is None)}
                    for t in sorted({r["type"] for r in rows})},
        "abstain_recall_unanswerable": (sum(1 for r in unans if r["status"] == "abstained") / len(unans)) if unans else None,
        "model_abstained_then_validator": {
            "model_answered_validator_blocked": sum(1 for r in rows if r["raw_status"] == "answered" and r["status"] != "answered"),
            "model_abstained": sum(1 for r in rows if r["raw_status"] == "abstained")},
        "tokens_in": sum(r["tokens_in"] for r in rows), "tokens_out": sum(r["tokens_out"] for r in rows),
        "cache_read_tokens": sum(r["cache_read_tokens"] for r in rows),
        "cache_write_tokens": sum(r["cache_write_tokens"] for r in rows),
        "cost_usd": round(spent, 6),
        "median_latency_ms_total": med([r["latency_ms"].get("total", 0) for r in called]),
        "median_latency_ms_model": med([r["latency_ms"].get("model", 0) for r in called]),
        "median_tokens_in": med([r["tokens_in"] for r in called]),
    }
    db.execute("UPDATE eval_runs SET summary = %(s)s::jsonb WHERE id = %(id)s::bigint", {"s": summary, "id": run_id})
    db.copy_rows("eval_results", ["run_id", "question_id", "metrics"],
                 ([run_id, r["question_id"], {k: v for k, v in r.items() if k != "raw_model_output"}] for r in rows))
    return {"run_id": run_id, "config": config_name, "pipeline": spec, "search": dataclasses.asdict(cfg.search),
            "prompt_version": cfg.prompt_version, "llm": getattr(llm, "model", None), "embedding_model": emb_name,
            "git_sha": sha, "git_dirty": dirty, "testset": testset_path.name, "testset_sha256": testset_sha,
            "corpus_version": corpus, "db_backend": db.backend, "summary": summary, "per_question": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, choices=sorted(PIPELINES))
    ap.add_argument("--testset", default=str(ROOT / "eval" / "testset" / "v0.jsonl"))
    ap.add_argument("--embedder", default="none", choices=["none", "fastembed", "hashing"])
    ap.add_argument("--corpus-manifest", default=str(ROOT / "corpus" / "v0.json"))
    ap.add_argument("--budget-usd", type=float, default=1.0)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--split", help="run only questions of this split (dev | holdout)")
    ap.add_argument("--tag", default="", help="suffix for the output file, e.g. r2 for a repeat run")
    ap.add_argument("--out-dir")
    args = ap.parse_args()
    db = connect()
    llm = AnthropicClient(PIPELINES[args.config]["llm"], cache=bool(PIPELINES[args.config].get("cache")))
    result = run(db, llm, Path(args.testset), args.config, corpus_version(Path(args.corpus_manifest)),
                 make_embedder(args.embedder), args.budget_usd, args.limit, args.split)
    result["split"] = args.split
    print(json.dumps(result["summary"], indent=2))
    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        suffix = f"_{args.tag}" if args.tag else ""
        result["tag"] = args.tag
        (out / f"answers_{Path(args.testset).stem}_{args.config}{suffix}.json").write_text(
            json.dumps(result, indent=2, default=str), encoding="utf-8")
    db.close()
    return 0 if result["summary"]["state"] == "complete" else 2


if __name__ == "__main__":
    sys.exit(main())
