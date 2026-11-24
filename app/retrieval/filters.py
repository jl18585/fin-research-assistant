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
    period_ends: list[str] = field(default_factory=list)       # dates written out in the question, ISO
    doc_keys: list[str] = field(default_factory=list)          # explicit filings (see resolve_scope)
    # "AMD (2022), Best Buy (fiscal 2023) and Boeing (2022)": each company with the years written right
    # after it.  Filled only when every company named has years of its own and they are not all the
    # same; otherwise empty, and every year in the question applies to every company.
    company_years: dict[str, list[int]] = field(default_factory=dict)


@dataclass(frozen=True)
class DocInfo:
    doc_key: str
    ticker: str
    fiscal_year: int
    fiscal_period: str            # "FY", "Q1".."Q3"
    form_type: str                # "10-K", "10-Q"
    report_date: str | None = None   # period end the filing reports on, ISO


_YEAR_MIN, _YEAR_MAX = 1990, 2100
_SENTENCE_END = re.compile(r"[.?!;:]\s")
OWN_YEAR_WINDOW = 30      # characters after a company's name within which a year is read as that company's
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DATE = re.compile(r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
                   r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b",
                   re.IGNORECASE)
_FY4 = re.compile(r"\b(?:FY|fiscal(?:\s+year)?)\s*'?((?:19|20)\d{2})\b", re.IGNORECASE)
_FY2 = re.compile(r"\bFY\s*'?(\d{2})\b", re.IGNORECASE)
_BARE_YEAR = re.compile(r"(?<![\d$.,])((?:19|20)\d{2})(?!\d|,\d|\.\d|\s*(?:million|billion|thousand|shares|employees|%))")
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
    mentions: list[tuple[int, int, str]] = []          # (start, end, ticker)
    for text, ticker, case_sensitive in sorted(candidates, key=lambda x: -len(x[0])):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(text)}(?:'s)?(?![A-Za-z0-9])"
        for m in re.finditer(pattern, question, 0 if case_sensitive else re.IGNORECASE):
            if any(s < m.end() and m.start() < e for s, e in spans):
                continue                                   # inside a longer alias already matched
            spans.append(m.span())
            hits.append((m.start(), ticker))
            mentions.append((m.start(), m.end(), ticker))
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
    years = sorted((pos, y) for pos, y in years if _YEAR_MIN <= y <= _YEAR_MAX)
    f.fiscal_years = _dedupe(y for _, y in years)

    # --- years written right after a company belong to that company
    if len(f.tickers) > 1 and len(f.fiscal_years) > 1:
        mentions.sort()
        own: dict[str, list[int]] = {t: [] for t in f.tickers}
        for i, (_, end, ticker) in enumerate(mentions):
            limit = min(end + OWN_YEAR_WINDOW, mentions[i + 1][0] if i + 1 < len(mentions) else len(question))
            own[ticker] += [y for pos, y in years
                            if end <= pos < limit and not _SENTENCE_END.search(question[end:pos])]
        own = {t: _dedupe(ys) for t, ys in own.items()}
        if all(own.values()) and len({tuple(sorted(ys)) for ys in own.values()}) > 1:
            f.company_years = own

    # --- dates written out ("September 30, 2023"): a filing reports on exactly one such date
    for m in _DATE.finditer(question):
        month = _MONTHS[m.group(1)[:3].lower()]
        day, year = int(m.group(2)), int(m.group(3))
        if 1 <= day <= 31:
            f.period_ends.append(f"{year:04d}-{month:02d}-{day:02d}")
    f.period_ends = _dedupe(f.period_ends)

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


def resolve_scope(parsed: QueryFilters, docs: Iterable[DocInfo], *, across_filings: bool = False) -> list[str] | None:
    """Which filings a question is about, as a list of doc keys.

    None: no restriction can be derived (no company, year or form named).
    []:   the question names a period that no filing in the corpus reports.

    A date written out in the question that is a filing's period end selects that
    filing.  Otherwise: a fiscal year is reported in that year's annual report.  A 10-Q of the same
    fiscal year repeats the statements for a shorter period, so searching both
    doubles the candidates and puts near-duplicates of every table in the list;
    the quarterly filings are used only when the question names a quarter or
    asks for 10-Q.  A year whose annual report is not filed yet (the current
    year) is covered by its quarterly filings plus the previous annual report,
    which is where the outlook for it was written.

    across_filings (V3, questions that need several filings):
    - a year before the earliest annual report in the corpus is still printed as a comparative
      column in the reports of the following two years, so those are searched;
    - a fourth quarter is not reported anywhere: it is the annual figure less the nine months of
      the third-quarter 10-Q, so that 10-Q comes with the annual report (also when the question names
      the nine-month period by its end date).

    Years the question writes right after each company (`QueryFilters.company_years`) apply to that
    company only.
    """
    pool = [d for d in docs if not parsed.tickers or d.ticker in parsed.tickers]
    forms, years, quarters = parsed.form_types, parsed.fiscal_years, parsed.fiscal_periods
    if parsed.period_ends and parsed.tickers:
        # "at September 30, 2023", "the 12 weeks ended June 17, 2023": the filing for the period that ends
        # on that date.  With two dates (a change between two balance sheet dates) the later filing shows
        # both, and the earlier one is kept as well.  A date no filing ends on decides nothing.
        dated = [d for d in pool if d.report_date in parsed.period_ends]
        if dated:
            if across_filings and "Q4" in quarters:
                # "the part of fiscal 2022 after the 36 weeks ended September 3, 2022 (its fourth quarter)":
                # the date names the quarterly filing, the fourth quarter still needs the annual report.
                dated += [a for d in list(dated) if d.form_type == "10-Q" for a in pool
                          if a.ticker == d.ticker and a.fiscal_year == d.fiscal_year and a.form_type == "10-K"]
            return list(dict.fromkeys(d.doc_key for d in dated))
    if not years:
        if not parsed.tickers and not forms:
            return None
        return [d.doc_key for d in pool if not forms or d.form_type in forms]
    picked: list[str] = []
    for ticker in dict.fromkeys(d.ticker for d in pool):
        own = [d for d in pool if d.ticker == ticker]
        for y in parsed.company_years.get(ticker, years):
            in_year = [d for d in own if d.fiscal_year == y]
            annual = [d for d in in_year if d.form_type == "10-K"]
            quarterly = [d for d in in_year if d.form_type == "10-Q"]
            if quarters:
                sel = [d for d in quarterly if d.fiscal_period in quarters]
                if "Q4" in quarters or "10-K" in forms:
                    sel += annual
                if across_filings and "Q4" in quarters:
                    sel += [d for d in quarterly if d.fiscal_period == "Q3" and d not in sel]
            elif forms == ["10-Q"]:
                sel = quarterly
            elif annual:
                sel = annual
            else:
                previous = [d for d in own if d.fiscal_year == y - 1 and d.form_type == "10-K"]
                sel = (quarterly + previous) if quarterly else []        # nothing filed for y: not in the corpus
                if not sel and across_filings:
                    sel = [d for d in own if d.form_type == "10-K" and d.fiscal_year in (y + 1, y + 2)]
            picked += [d.doc_key for d in sel]
    return list(dict.fromkeys(picked))
