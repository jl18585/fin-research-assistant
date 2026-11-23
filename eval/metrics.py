"""Metric definitions (plan section 6).  Pure functions over per-question
records so the same code scores a notebook experiment and a CI smoke run."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Hashable, Iterable, Literal, Sequence


# ------------------------------------------------------------------ retrieval

def hit_at_k(retrieved: Sequence[Hashable], gold: Iterable[Hashable], k: int,
             mode: Literal["any", "all"] = "any") -> bool:
    """Is the gold evidence in the top k?  "any": at least one gold item;
    "all": every gold item (multi-document questions need all of them)."""
    gold_set = set(gold)
    if not gold_set:
        raise ValueError("question has no gold evidence; exclude it from recall")
    top = set(retrieved[:k])
    return gold_set <= top if mode == "all" else bool(gold_set & top)


def recall_at_k(runs: Sequence[tuple[Sequence[Hashable], Iterable[Hashable]]], ks: Sequence[int],
                mode: Literal["any", "all"] = "any") -> dict[int, float]:
    """Recall@k = share of questions whose gold evidence is in the top k."""
    if not runs:
        raise ValueError("no questions")
    return {k: sum(hit_at_k(r, g, k, mode) for r, g in runs) / len(runs) for k in ks}


# -------------------------------------------------------------- numeric grading

def numeric_correct(pred: Decimal | float | str, gold: Decimal | float | str,
                    rel_tol: float = 0.01) -> bool:
    """Correct if relative error <= 1%, or pred equals gold after rounding pred
    to the number of decimals gold is written with."""
    p, g = Decimal(str(pred)), Decimal(str(gold))
    exponent = g.as_tuple().exponent
    quantum = Decimal(1).scaleb(exponent if isinstance(exponent, int) and exponent < 0 else 0)
    if p.quantize(quantum) == g.quantize(quantum):
        return True
    return g != 0 and abs(p - g) / abs(g) <= Decimal(str(rel_tol))


# ---------------------------------------------------------- answer-level metrics

@dataclass(frozen=True)
class Graded:
    answerable: bool                                   # gold label
    status: Literal["answered", "abstained", "failed"]
    correct: bool | None = None                        # graded only if answered & answerable


def answer_metrics(rows: Sequence[Graded]) -> dict[str, float | int | None]:
    """
    accuracy          = correct / answerable questions
    wrong_answer_rate = answered and wrong / all questions
                        (answering an unanswerable question is wrong; abstaining is not)
    abstain_precision = abstentions on unanswerable / all abstentions
    abstain_recall    = abstentions on unanswerable / unanswerable questions
    failed_rate       = status == failed / all questions
    """
    n = len(rows)
    if n == 0:
        raise ValueError("no rows")
    for r in rows:
        if r.answerable and r.status == "answered" and r.correct is None:
            raise ValueError("answered answerable question has no grade")
    answerable = [r for r in rows if r.answerable]
    unanswerable = [r for r in rows if not r.answerable]
    abstained = [r for r in rows if r.status == "abstained"]
    correct = sum(1 for r in answerable if r.status == "answered" and r.correct)
    wrong = sum(1 for r in rows if r.status == "answered" and (not r.answerable or not r.correct))
    abst_unans = sum(1 for r in unanswerable if r.status == "abstained")

    def div(a: int, b: int) -> float | None:
        return a / b if b else None

    return {
        "n": n, "n_answerable": len(answerable), "n_unanswerable": len(unanswerable),
        "accuracy": div(correct, len(answerable)),
        "wrong_answer_rate": wrong / n,
        "abstain_precision": div(abst_unans, len(abstained)),
        "abstain_recall": div(abst_unans, len(unanswerable)),
        "failed_rate": sum(1 for r in rows if r.status == "failed") / n,
    }
