"""Check 2 — every number in the answer is traceable.

A number is supported when it appears in a cited chunk (allowing rounding to
the precision the answer states, and conversion between thousands / millions /
billions when the scale is known), or when it is the result or an input of a
verified calculation.

This is a *necessary* condition, not proof that the cited passage supports
the claim: "12" is "supported" by any chunk containing a 12.  Semantic support
is measured separately (citation support rate, plan A5).
"""

from __future__ import annotations

import re
from decimal import Decimal
from dataclasses import dataclass
from typing import Iterable

from app.tools.numparse import SCALE_WORDS, ParsedNumber, extract_numbers

# Tokens that contain digits but are names, not quantities.
DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
    r"\b(?:10-K|10-Q|8-K|20-F|40-F|6-K|S-1|S-3|DEF\s?14A|10-K405)\b",
    r"\bForm\s+\d+\b",
    r"\b(?:Item|Part|Note|Section|Exhibit|Level|Topic|Tier|Schedule|Table|Figure)s?\s+\d+[A-Za-z]?(?:\.\d+)*\b",
    r"\b(?:ASC|ASU|IFRS|IAS|SFAS|Rule|Regulation)\s+[\dA-Za-z][\w.\-()]*",
    r"\bS&P\s?500\b|\bFortune\s?\d+\b|\bRussell\s?\d+\b|\bNasdaq-100\b",
    r"\b401\(k\)|\bCOVID-19\b|\bCO2\b|\b5G\b|\b4G\b|\bWeb\s?3\b",
    # the day of a date: "December 31, 2021", "31 December" (the year is checked as a period, the day is not a quantity)
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?=,|\s|\.|$)(?!\s*(?:million|billion|thousand|percent|%))",
    r"\b\d{1,2}(?=\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\b)",
    # a product or programme designation: "the 787 program", "737 MAX", "787 production from 4 to 5 per month".
    # Only before a noun that makes it a name; "480 aircraft" stays a quantity.
    r"\b\d{3,4}[A-Za-z]?(?=\s+(?:MAX\b|programs?\b|family\b|series\b|production\b))",
    r"\[[^\]\n]{0,60}\]",                       # citation markers: [1], [chunk_12]
    r"(?m)^\s*\(?\d{1,2}[.)]\s",                # list markers: "1. ", "(2) "
)

_UNKNOWN_UNIT_SCALES = [Decimal(10) ** (3 * j) for j in range(0, 5)]


def mask(text: str, ignore_terms: Iterable[str] = ()) -> str:
    """Blank out digit-bearing names so they are not read as quantities."""
    out = text
    for term in ignore_terms:
        if term:
            out = re.sub(re.escape(term), lambda m: " " * len(m.group(0)), out, flags=re.IGNORECASE)
    for pattern in DEFAULT_IGNORE_PATTERNS:
        out = re.sub(pattern, lambda m: " " * len(m.group(0)), out, flags=re.IGNORECASE)
    return out


def answer_numbers(text: str, ignore_terms: Iterable[str] = ()) -> list[ParsedNumber]:
    return extract_numbers(mask(text, ignore_terms))


def is_year(n: ParsedNumber) -> bool:
    """A bare 4-digit integer in 1900..2100 is treated as a period reference."""
    return (
        n.decimals == 0 and not n.is_percent and not n.has_currency and not n.has_scale
        and "," not in n.raw and Decimal(1900) <= abs(n.mantissa) <= Decimal(2100)
        and len(str(abs(n.mantissa))) == 4
    )


def _tolerance(n: ParsedNumber) -> Decimal:
    """Half a unit of the last digit the answer wrote: an answer may round a
    source number, never sharpen it."""
    return Decimal(5) * Decimal(10) ** (-(n.decimals + 1))


def _close(n: ParsedNumber, x: Decimal) -> bool:
    return abs(abs(x) - abs(n.mantissa)) <= _tolerance(n)


_DECLARED_UNIT_RE = re.compile(
    r"\b(?:in|\$\s*in|dollars\s+in|amounts\s+in)\s+(thousands|millions|billions)\b", re.IGNORECASE)


def declared_scale(chunk_text: str) -> Decimal | None:
    """Scale a table declares for its cells: "(In millions, except per share
    amounts)" -> 1e6.  None when the chunk declares nothing."""
    m = _DECLARED_UNIT_RE.search(chunk_text)
    return SCALE_WORDS[m.group(1).lower()] if m else None


@dataclass(frozen=True)
class SourceNumber:
    number: ParsedNumber
    declared: Decimal | None      # scale declared by the chunk the number sits in
    in_table: bool = False


def source_numbers(chunk_text: str, *, is_table: bool = False) -> list[SourceNumber]:
    declared = declared_scale(chunk_text)
    return [SourceNumber(n, declared, is_table) for n in extract_numbers(chunk_text)]


def significant_digits(n: ParsedNumber) -> int:
    """Digits that carry information: "12" and "120" have two, "4.6" two, "37.8" three."""
    digits = str(abs(n.mantissa).normalize() if n.decimals == 0 else abs(n.mantissa)).replace(".", "").lstrip("0")
    if n.decimals == 0:
        digits = digits.split("E")[0]              # 1.2E+2 for 120
    return len(digits)


COARSE_DIGITS = 3      # below this, a rescaled number matches too many unrelated table cells


def supported_by_source(n: ParsedNumber, src: SourceNumber, *, allow_coarse_rescale: bool = True) -> bool:
    """Is answer number `n` a faithful rendering of source number `src`?

    Scale is part of the claim: "$12.5 million" is not supported by
    "$12.5 billion", nor by a cell "12,500" in a table declared "in millions".

    allow_coarse_rescale=False: a number that restates a table cell in another scale with fewer
    than three significant digits ("$12 billion" for a cell 11,512 in millions) is not accepted.
    Its rounding tolerance spans hundreds of millions, so some cell of a long statement nearly
    always fits; the V2 acceptance run let an amount the model had estimated through this way.
    """
    c = src.number
    if n.is_percent:
        return not c.has_scale and _close(n, c.mantissa)
    if n.has_scale:
        if c.is_percent:
            return False
        rescaled = False
        if c.has_scale:
            true_values = [c.value]
        elif src.declared is not None:
            # a cell in a table with declared units; per-share cells are unscaled
            true_values = [c.mantissa * src.declared, c.mantissa]
            rescaled = n.scale != src.declared
        elif src.in_table:
            # table cell whose unit caption is not in the chunk: any power of 1000
            true_values = [c.mantissa * k for k in _UNKNOWN_UNIT_SCALES]
            rescaled = True
        else:
            # bare number in prose ("December 31", "4,200 employees") is what it says
            true_values = [c.mantissa]
        if rescaled and not allow_coarse_rescale and significant_digits(n) < COARSE_DIGITS:
            return False
        return any(_close(n, v / n.scale) for v in true_values)
    # the answer wrote a bare number
    if c.has_scale:
        return _close(n, c.value)                 # only the fully written-out value
    candidates = [c.mantissa]                     # copied as written
    if src.declared is not None and not c.is_percent:
        candidates.append(c.mantissa * src.declared)
    return any(_close(n, v) for v in candidates)


def supported_by_numbers(n: ParsedNumber, sources: Iterable[SourceNumber], *,
                         allow_coarse_rescale: bool = True) -> bool:
    return any(supported_by_source(n, s, allow_coarse_rescale=allow_coarse_rescale) for s in sources)


def supported_by_exact(n: ParsedNumber, base_value: Decimal, *, is_ratio: bool,
                       written: Decimal | None = None) -> bool:
    """Is `n` a rendering of an exact value in base units (a calculation
    result, or a calculation input whose as-written magnitude is `written`)?"""
    if is_ratio:
        # 0.0779 may be written "7.79%" or "0.078" (or "7.79" next to "percent").
        if n.has_scale:
            return False
        return _close(n, base_value * 100) or (not n.is_percent and _close(n, base_value))
    if n.is_percent:
        return False
    if n.has_scale:
        return _close(n, base_value / n.scale)
    return _close(n, base_value) or (written is not None and _close(n, written))
