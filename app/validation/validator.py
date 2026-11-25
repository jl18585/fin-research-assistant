"""Output validation: the last gate before an answer is returned.

    validate_answer(raw, lookup, ...) -> ValidationResult

Three checks (plan A4):
  1. citations exist and quotes are real            (citations.py)
  2. every number is traceable                      (numbers.py + compute re-run)
  3. abstain when verified evidence is insufficient (abstain.py)

Failing claims are dropped and the answer text is rebuilt from the claims
that survive, so unverified text is never returned as part of an "answered"
result.  With on_failure="fail" any issue fails the whole answer instead.
"""

from __future__ import annotations

import re

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Literal

from pydantic import ValidationError

from app.tools.compute import ComputeError, compute, parse_unit
from app.tools.numparse import ParsedNumber, extract_numbers
from app.validation import numbers as num
from app.validation.abstain import Requested, check_coverage
from app.validation.citations import quote_in_text
from app.validation.schema import Answer, Calculation, ChunkRecord, Issue, ValidationResult

ChunkLookup = Callable[[str], ChunkRecord | None]

# The model's stated result only has to agree with our recomputation to 0.5%:
# it may be rounded.  Numbers shown to the user are checked against the
# recomputed value, never against the model's.
_CALC_REL_TOL = Decimal("0.005")


def _to_decimal(x: Any) -> Decimal | None:
    try:
        d = Decimal(str(x).replace(",", "").rstrip("%").strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


class _VerifiedCalc:
    def __init__(self, value: Decimal, is_ratio: bool, inputs: list[tuple[Decimal, Decimal, bool]]):
        self.value = value            # base units, recomputed by us (not the model's number)
        self.is_ratio = is_ratio
        self.inputs = inputs          # (value as written, base value, is percent)

    def _written_scale(self) -> Decimal | None:
        """The scale every input is written in, when they share one: for 782 and 538 from a table in
        millions it is 1e6, and the difference may be written "244" as well as "$244 million"."""
        if self.is_ratio:
            return None
        scales = {base / written for written, base, pct in self.inputs if not pct and written}
        return scales.pop() if len(scales) == 1 and len(self.inputs) > 0 else None

    def states_result(self, n: ParsedNumber) -> bool:
        """Is `n` the result itself (not one of the inputs)?"""
        if num.supported_by_exact(n, self.value, is_ratio=self.is_ratio):
            return True
        scale = self._written_scale()
        return bool(scale and scale > 1 and not n.has_scale and not n.is_percent and num._close(n, self.value / scale))

    def supports(self, n: ParsedNumber) -> bool:
        if self.states_result(n):
            return True
        return any(
            num.supported_by_exact(n, base, is_ratio=pct, written=None if pct else written)
            for written, base, pct in self.inputs
        )


def _verify_calculation(
    idx: int, calc: Calculation, lookup: ChunkLookup, cited: set[str], issues: list[Issue]
) -> _VerifiedCalc | None:
    def bad(code: str, msg: str) -> None:
        issues.append(Issue(code, msg, calc_index=idx))

    ok = True
    for inp in calc.inputs:
        if inp.chunk_id is None or str(inp.chunk_id).strip() == "":
            bad("CALC_INPUT_UNSOURCED", f"calculation input {inp.name!r} has no chunk_id")
            ok = False
            continue
        chunk = lookup(str(inp.chunk_id))
        if chunk is None:
            bad("CALC_INPUT_CHUNK_NOT_FOUND",
                f"calculation input {inp.name!r} cites unknown chunk {inp.chunk_id!r}")
            ok = False
            continue
        if str(inp.chunk_id) not in cited:
            bad("CALC_INPUT_NOT_CITED",
                f"calculation input {inp.name!r} comes from chunk {inp.chunk_id!r}, "
                "which no claim cites")
            ok = False
    if not ok:
        return None
    try:
        result = compute(
            formula=calc.formula, expression=calc.expression,
            inputs=[i.model_dump() for i in calc.inputs], params=dict(calc.params),
            result_unit=calc.unit if calc.formula is None else None,
        )
    except ComputeError as exc:
        bad("CALC_INVALID", f"calculation rejected by compute: {exc}")
        return None

    # Each input value must be written in the chunk it claims to come from.
    pairs: list[tuple[Decimal, Decimal, bool]] = []
    for inp, echoed in zip(calc.inputs, result.inputs):
        written, base = Decimal(echoed["value"]), Decimal(echoed["base_value"])
        chunk = lookup(str(inp.chunk_id))
        assert chunk is not None
        in_chunk = any(
            abs(c.mantissa) == abs(written) or abs(c.value) == abs(base)
            for c in extract_numbers(chunk.text)
        )
        if not in_chunk:
            bad("CALC_INPUT_NOT_IN_CHUNK",
                f"calculation input {inp.name!r}={inp.value!r} is not written in chunk "
                f"{inp.chunk_id!r}")
            ok = False
        pairs.append((written, base, echoed["unit"] == "percent"))
    if not ok:
        return None

    is_ratio = result.unit == "percent" or (
        calc.formula is None and calc.unit is not None and parse_unit(calc.unit).kind in ("percent", "ratio")
    )
    claimed = _to_decimal(calc.result)
    if claimed is None:
        bad("CALC_MISMATCH", f"calculation result {calc.result!r} is not a number")
        return None
    candidates = [result.value]
    if is_ratio:
        candidates.append(result.value * 100)      # model may report 7.79 for 7.79%
    if not any(abs(claimed - c) <= max(abs(c) * _CALC_REL_TOL, Decimal("1e-9")) for c in candidates):
        bad("CALC_MISMATCH",
            f"calculation states result {calc.result!r} but recomputing gives {result.value}")
        return None
    return _VerifiedCalc(result.value, is_ratio, pairs)


def _unsupported_numbers(
    text: str,
    chunks: list[ChunkRecord],
    calcs: list[_VerifiedCalc],
    question_numbers: list[ParsedNumber],
    ignore_terms: Iterable[str],
    claim_texts: list[str] | None = None,
) -> list[tuple[str, str]]:
    """[(code, raw number)] for every number in `text` that cannot be traced.

    claim_texts: given when `text` is the answer summary.  The summary is checked against every
    cited chunk at once, a much larger pool than a claim's own chunk, so a coarse rescaled number
    ("$12 billion") must be stated in a verified claim or be a computed result; it may not be
    matched to just any table cell."""
    source_numbers = [s for c in chunks
                      for s in num.source_numbers(c.text, is_table=c.chunk_type == "table")]
    strict = claim_texts is not None
    claim_numbers = [s for t in (claim_texts or []) for s in num.source_numbers(t, is_table=False)]
    meta_years = {c.fiscal_year for c in chunks if c.fiscal_year} | {
        int(c.report_date[:4]) for c in chunks if c.report_date and c.report_date[:4].isdigit()
    }
    out: list[tuple[str, str]] = []
    for n in num.answer_numbers(text, ignore_terms):
        if any(abs(q.mantissa) == abs(n.mantissa) for q in question_numbers):
            continue                                   # the user supplied this number
        if num.is_year(n):
            if int(abs(n.mantissa)) in meta_years or num.supported_by_numbers(n, source_numbers):
                continue
            out.append(("YEAR_UNSUPPORTED", n.raw))
            continue
        if (num.supported_by_numbers(n, source_numbers, allow_coarse_rescale=not strict)
                or any(c.supports(n) for c in calcs)
                or (strict and num.supported_by_numbers(n, source_numbers)
                    and num.supported_by_numbers(n, claim_numbers))):
            continue
        out.append(("NUMBER_UNSUPPORTED", n.raw))
    return out


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[A-Z0-9$])")


def _without_sentences(text: str, raws: list[str]) -> str:
    """`text` without the sentences in which one of `raws` (numbers as written) occurs."""
    def carries(sentence: str) -> bool:
        return any(re.search(rf"(?<![\d.,]){re.escape(r)}(?!\d|[.,]\d)", sentence) for r in raws)
    return " ".join(x for x in _SENTENCE_END.split(text.strip()) if x and not carries(x))


def validate_answer(
    raw: dict[str, Any] | Answer,
    lookup: ChunkLookup,
    *,
    question: str = "",
    requested: Requested | None = None,
    retrieved: Iterable[ChunkRecord] | None = None,
    ignore_terms: Iterable[str] = (),
    on_failure: Literal["drop", "fail"] = "drop",
) -> ValidationResult:
    # ---- schema
    try:
        ans = raw if isinstance(raw, Answer) else Answer.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        return ValidationResult(
            status="failed", answer="",
            issues=[Issue("SCHEMA_INVALID", f"{'.'.join(map(str, first['loc']))}: {first['msg']}")],
        )

    # ---- the model itself abstained: pass through, never upgrade to an answer
    if ans.status != "answered":
        return ValidationResult(
            status="abstained" if ans.status == "abstained" else "failed",
            answer=ans.answer, abstain_reason=ans.abstain_reason or "model abstained",
        )

    # ---- check 3a: does retrieval cover the company / period asked about?
    if requested is not None and retrieved is not None:
        cov = check_coverage(requested, retrieved)
        if not cov.ok:
            gaps = [Issue("MISSING_COMPANY", f"no evidence for {t}") for t in cov.missing_companies]
            gaps += [Issue("MISSING_PERIOD", f"no evidence for {t} FY{y}") for t, y in cov.missing_periods]
            return ValidationResult(status="abstained", answer="", issues=gaps,
                                    abstain_reason=cov.reason())

    issues: list[Issue] = []
    ignore_terms = tuple(ignore_terms)
    question_numbers = extract_numbers(question)

    # ---- check 1: citations exist, quotes are real
    claim_chunks: dict[int, list[ChunkRecord]] = {}
    for i, claim in enumerate(ans.claims):
        if not claim.citations:
            issues.append(Issue("CITATION_MISSING", "claim has no citation", claim_index=i))
            continue
        found = [lookup(cid) for cid in claim.citations]
        missing = [cid for cid, c in zip(claim.citations, found) if c is None]
        if missing:
            issues.append(Issue("CHUNK_NOT_FOUND", f"cited chunk(s) do not exist: {missing}",
                                claim_index=i))
            continue
        chunks = [c for c in found if c is not None]
        results = [quote_in_text(claim.quote, c.text) for c in chunks]
        if not any(ok for ok, _ in results):
            reason = results[0][1]
            code = "QUOTE_TOO_SHORT" if "shorter" in reason or "empty" in reason else "QUOTE_NOT_FOUND"
            issues.append(Issue(code, reason, claim_index=i))
            continue
        claim_chunks[i] = chunks

    cited_ok = {c.chunk_id for chunks in claim_chunks.values() for c in chunks}

    # ---- check 2a: calculations re-run and their inputs traced
    verified_calcs: list[_VerifiedCalc] = []
    kept_calcs: list[dict[str, Any]] = []
    for j, calc in enumerate(ans.calculations):
        vc = _verify_calculation(j, calc, lookup, cited_ok, issues)
        if vc is not None:
            verified_calcs.append(vc)
            kept_calcs.append(calc.model_dump())

    # ---- check 2a': an answer built on calculations, none of which could be verified
    # The claims that survive are then the incidental ones ("amounts are in thousands"), and an answer
    # rebuilt from them does not answer the question: 7 of 150 FinQA development questions came out
    # "answered" this way, all wrong.  Abstaining says what happened.
    if ans.calculations and not verified_calcs:
        return ValidationResult(
            status="failed" if on_failure == "fail" else "abstained", answer="",
            issues=issues + [Issue("NO_VERIFIED_CALCULATION", "no calculation passed the input and result checks")],
            dropped_claims=list(range(len(ans.claims))),
            abstain_reason="the calculation behind the answer could not be verified against the cited excerpts",
        )

    # ---- check 2b: numbers in each claim
    surviving: list[int] = []
    for i in sorted(claim_chunks):
        bad = _unsupported_numbers(ans.claims[i].text, claim_chunks[i], verified_calcs,
                                   question_numbers, ignore_terms)
        if bad:
            for code, raw_num in bad:
                issues.append(Issue(code, f"{raw_num!r} is not in the cited chunk(s) and is not "
                                          "a verified calculation", claim_index=i))
            continue
        surviving.append(i)

    dropped = [i for i in range(len(ans.claims)) if i not in surviving]

    # ---- check 3b: nothing verified -> abstain
    if not surviving:
        return ValidationResult(
            status="failed" if on_failure == "fail" and issues else "abstained",
            answer="", issues=issues + [Issue("NO_VERIFIED_EVIDENCE",
                                              "no claim passed citation and number checks")],
            dropped_claims=dropped, abstain_reason="no verified evidence supports an answer",
        )

    # ---- check 2c: numbers in the free-text answer
    all_chunks = list({c.chunk_id: c for i in surviving for c in claim_chunks[i]}.values())
    answer_text, rewritten = ans.answer, False
    surviving_texts = [ans.claims[i].text for i in surviving]
    bad_answer = _unsupported_numbers(ans.answer, all_chunks, verified_calcs,
                                      question_numbers, ignore_terms, claim_texts=surviving_texts)
    for code, raw_num in bad_answer:
        issues.append(Issue("ANSWER_" + code, f"{raw_num!r} in the answer text is not traceable"))
    # A dropped claim normally means the summary may lean on something unverified, so the answer is
    # rebuilt from the claims that stand.  One case is harmless: a claim that only restates figures
    # (its quote was miscopied, say) which are written in a chunk another verified claim quotes.
    verified_ids = {c.chunk_id for c in all_chunks}

    def restates_verified_figures(i: int) -> bool:
        claim = ans.claims[i]
        if not claim.citations or not set(claim.citations) <= verified_ids:
            return False
        if not num.answer_numbers(claim.text, ignore_terms):
            return False                               # words only: nothing to check it by
        return not _unsupported_numbers(claim.text, [c for c in all_chunks if c.chunk_id in claim.citations],
                                        verified_calcs, question_numbers, ignore_terms)

    unverified_drops = [i for i in dropped if not restates_verified_figures(i)]
    if bad_answer and not unverified_drops:
        # the claims stand; only the summary has a number nobody can trace.  Take out the
        # sentences that carry it and keep the rest, so the conclusion is not lost.
        answer_text = _without_sentences(ans.answer, [raw for _, raw in bad_answer])
        rewritten = True
        if answer_text and _unsupported_numbers(answer_text, all_chunks, verified_calcs,
                                                question_numbers, ignore_terms, claim_texts=surviving_texts):
            answer_text = ""
    # the results the program computed and the validator re-ran, as sentences that can be added to an answer
    def labelled(c: dict[str, Any]) -> bool:          # a label with a year or figure nobody can trace is left out
        return bool(c.get("label")) and not _unsupported_numbers(c["label"], all_chunks, verified_calcs,
                                                                 question_numbers, ignore_terms)

    computed = [(f"{c['label'].strip().rstrip('.:')}: " if labelled(c) else "") + f"{c['display'].strip()}."
                for c, vc in zip(kept_calcs, verified_calcs)
                if c.get("display") and all(vc.supports(n) for n in num.answer_numbers(c["display"], ignore_terms))]
    if unverified_drops or not answer_text.strip():
        answer_text = " ".join(ans.claims[i].text.strip() for i in surviving)
        if computed:                                   # a rebuilt answer keeps them
            answer_text = (answer_text + " Computed: " + " ".join(computed)).strip()
        rewritten = True
    elif computed and not any(vc.states_result(n) for vc in verified_calcs
                              for n in num.answer_numbers(answer_text, ignore_terms)):
        # The answer went through a calculation and states none of its results - the sentence that carried
        # the result was taken out with an untraceable year, or the rewrite left it out (FinQA development
        # questions, twice).  The verified result is the answer; put it back.
        answer_text = (answer_text + " Computed: " + " ".join(computed)).strip()
        rewritten = True

    if on_failure == "fail" and issues:
        return ValidationResult(status="failed", answer="", issues=issues, dropped_claims=dropped)

    return ValidationResult(
        status="answered", answer=answer_text,
        claims=[ans.claims[i].model_dump() for i in surviving],
        calculations=kept_calcs, issues=issues, dropped_claims=dropped,
        answer_rewritten=rewritten,
    )
