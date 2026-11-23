"""Query parsing: pull company, fiscal period and report type out of a question
so they can become SQL WHERE conditions (plan A2, step 4).

Rule-based on purpose: deterministic, free, and easy to unit-test.  The
company table is data (it will be generated from the `documents` table once
the corpus is ingested), not code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    aliases: tuple[str, ...] = ()
    match_ticker: bool = True     # False for tickers that are ordinary words (e.g. "ALL", "A")


@dataclass
class QueryFilters:
    tickers: list[str] = field(default_factory=list)
    fiscal_years: list[int] = field(default_factory=list)
    fiscal_periods: list[str] = field(default_factory=list)    # "FY", "Q1".."Q4"
    form_types: list[str] = field(default_factory=list)        # "10-K", "10-Q"


_YEAR_MIN, _YEAR_MAX = 1990, 2100
_FY4 = re.compile(r"\b(?:FY|fiscal(?:\s+year)?)\s*'?((?:19|20)\d{2})\b", re.IGNORECASE)
_FY2 = re.compile(r"\bFY\s*'?(\d{2})\b", re.IGNORECASE)
_BARE_YEAR = re.compile(r"(?<![\d$.,])((?:19|20)\d{2})(?![\d,]|\.\d|\s*(?:million|billion|thousand|shares|employees|%))")
_QUARTER = re.compile(
    r"\b(?:Q([1-4])|([1-4])Q|(first|second|third|fourth)\s+(?:fiscal\s+)?quarter)\b", re.IGNORECASE)
_ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_FORM_10K = re.compile(r"\b10-?K\b|\bannual\s+report\b", re.IGNORECASE)
_FORM_10Q = re.compile(r"\b10-?Q\b|\bquarterly\s+report\b", re.IGNORECASE)


def _dedupe(items: Iterable) -> list:
    return list(dict.fromkeys(items))


def parse_query(question: str, companies: Iterable[Company] = ()) -> QueryFilters:
    f = QueryFilters()

    # --- companies: longest alias first so "American Express" beats "American"
    spans: list[tuple[int, int]] = []
    candidates: list[tuple[str, str, bool]] = []       # (pattern text, ticker, case_sensitive)
    for c in companies:
        for alias in (c.name, *c.aliases):
            candidates.append((alias, c.ticker, False))
        if c.match_ticker and len(c.ticker) >= 2:
            candidates.append((c.ticker, c.ticker, True))
    hits: list[tuple[int, str]] = []
    for text, ticker, case_sensitive in sorted(candidates, key=lambda x: -len(x[0])):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(text)}(?:'s)?(?![A-Za-z0-9])"
        for m in re.finditer(pattern, question, 0 if case_sensitive else re.IGNORECASE):
            if any(s < m.end() and m.start() < e for s, e in spans):
                continue                                   # inside a longer alias already matched
            spans.append(m.span())
            hits.append((m.start(), ticker))
    f.tickers = _dedupe(t for _, t in sorted(hits))

    # --- fiscal years
    years: list[tuple[int, int]] = []
    for m in _FY4.finditer(question):
        years.append((m.start(1), int(m.group(1))))
    for m in _FY2.finditer(question):
        yy = int(m.group(1))
        years.append((m.start(1), 2000 + yy if yy < 70 else 1900 + yy))
    taken = {pos for pos, _ in years}
    for m in _BARE_YEAR.finditer(question):
        if m.start(1) not in taken:
            years.append((m.start(1), int(m.group(1))))
    f.fiscal_years = _dedupe(y for _, y in sorted(years) if _YEAR_MIN <= y <= _YEAR_MAX)

    # --- quarter / form type
    quarters = []
    for m in _QUARTER.finditer(question):
        q = m.group(1) or m.group(2) or _ORDINAL[m.group(3).lower()]
        quarters.append(f"Q{q}")
    f.fiscal_periods = _dedupe(quarters)
    if _FORM_10K.search(question):
        f.form_types.append("10-K")
    # Q1-Q3 are reported on 10-Q; fourth-quarter figures live in the 10-K.
    if _FORM_10Q.search(question) or any(q != "Q4" for q in quarters):
        f.form_types.append("10-Q")
    f.form_types = _dedupe(f.form_types)
    return f
