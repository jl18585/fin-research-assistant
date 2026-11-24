"""Check 3 — does the retrieved evidence cover what the question asks about?

If the question names a company or a fiscal year that no retrieved chunk
covers, the system abstains and says what is missing, instead of answering
from the wrong company or period.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from app.validation.schema import ChunkRecord


@dataclass(frozen=True)
class Requested:
    """What the question refers to (output of query parsing)."""

    tickers: tuple[str, ...] = ()
    fiscal_years: tuple[int, ...] = ()
    # years the question gives per company ("AMD (2022), Best Buy (fiscal 2023)"); a company listed
    # here is checked for its own years only (filters.QueryFilters.company_years)
    company_years: tuple[tuple[str, tuple[int, ...]], ...] = ()

    @classmethod
    def from_parsed(cls, parsed: object) -> "Requested":
        return cls(tickers=tuple(getattr(parsed, "tickers", ())), fiscal_years=tuple(getattr(parsed, "fiscal_years", ())),
                   company_years=tuple((t, tuple(ys)) for t, ys in getattr(parsed, "company_years", {}).items()))


@dataclass
class Coverage:
    missing_companies: list[str] = field(default_factory=list)
    missing_periods: list[tuple[str, int]] = field(default_factory=list)   # (ticker or "*", year)

    @property
    def ok(self) -> bool:
        return not self.missing_companies and not self.missing_periods

    def reason(self) -> str:
        parts = []
        if self.missing_companies:
            parts.append("no evidence retrieved for: " + ", ".join(self.missing_companies))
        if self.missing_periods:
            parts.append("no evidence retrieved for period(s): " + ", ".join(
                f"{t} FY{y}" if t != "*" else f"FY{y}" for t, y in self.missing_periods))
        return "; ".join(parts)


COMPARATIVE_YEARS = 2   # a 10-K presents the two prior fiscal years alongside the current one
FORWARD_YEARS = 1       # ... and discusses plans and guidance for the year after it


def _covers_year(chunk: ChunkRecord, year: int, anchors: frozenset[int] = frozenset()) -> bool:
    """A chunk covers a fiscal year if it comes from that year's report, or the
    year is written in it and the report may speak about it:
    - at most COMPARATIVE_YEARS later (prior-year comparative columns);
    - at most FORWARD_YEARS earlier (outlook: the FY2022 report on "production
      rates in 2023");
    - any number of years earlier when the question itself names the report's
      year as well ("as of FY2021, how much did it expect to pay in 2024?": the
      FY2021 report's table of expected payments is the evidence).
    A bare mention is not enough otherwise: "notes due 2029" in a FY2022 report
    says nothing about FY2029 to a question that only asks about 2029."""
    if chunk.fiscal_year == year:
        return True
    mentioned = re.search(rf"(?<!\d){year}(?!\d)", chunk.text) is not None
    if chunk.fiscal_year is None:
        return mentioned
    if mentioned and chunk.fiscal_year in anchors and chunk.fiscal_year < year:
        return True
    return mentioned and -FORWARD_YEARS <= chunk.fiscal_year - year <= COMPARATIVE_YEARS


def check_coverage(requested: Requested, retrieved: Iterable[ChunkRecord]) -> Coverage:
    chunks = list(retrieved)
    cov = Coverage()
    by_ticker: dict[str, list[ChunkRecord]] = {}
    for c in chunks:
        by_ticker.setdefault(c.ticker.upper(), []).append(c)
    for t in requested.tickers:
        if t.upper() not in by_ticker:
            cov.missing_companies.append(t)
    scopes = [t for t in requested.tickers if t.upper() in by_ticker] or (
        ["*"] if not requested.tickers else [])
    own_years = {t.upper(): ys for t, ys in requested.company_years}
    for scope in scopes:
        pool = chunks if scope == "*" else by_ticker[scope.upper()]
        wanted = own_years.get(scope.upper(), requested.fiscal_years)
        anchors = frozenset(wanted)
        for year in wanted:
            if not any(_covers_year(c, year, anchors) for c in pool):
                cov.missing_periods.append((scope, year))
    return cov
