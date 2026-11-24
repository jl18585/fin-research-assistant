"""The three primary financial statements of a filing, found by table caption.

A numeric question usually needs a line from the income statement, the balance
sheet or the cash flow statement, and those tables rank poorly in text search:
they are long, every filing has them, and the question's words ("margin",
"quick ratio") are not in them.  `statement_kind` recognises a table chunk as
(part of) one of the three by the caption the parser puts on its first line, so
retrieval can make sure they are in the context (SearchConfig.statements).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.client import Database
    from app.retrieval.keyword import Hit

_LEAD = r"^\W*(?:condensed\s+)?consolidated\s+(?:condensed\s+)?"
_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("cash_flow", re.compile(_LEAD + r"statements?\s+of\s+cash\s+flows?\b", re.IGNORECASE)),
    ("balance_sheet", re.compile(_LEAD + r"(?:balance\s+sheets?|statements?\s+of\s+financial\s+(?:position|condition))\b",
                                 re.IGNORECASE)),
    ("income", re.compile(_LEAD + r"statements?\s+of\s+(?:income|operations|earnings)\b",
                          re.IGNORECASE)),
)
STATEMENT_KINDS = tuple(k for k, _ in _KINDS)


def statement_kind(table_text: str) -> str | None:
    """'income', 'balance_sheet', 'cash_flow', or None.  Looks only at the caption: the lines
    before the first table row."""
    head = table_text.split("|", 1)[0][:400]
    # the title is not always the first caption line: a company name, a date or a page header may precede it
    for line in [x.strip() for x in head.splitlines() if x.strip()][:4]:
        for kind, pattern in _KINDS:
            if pattern.search(line):
                return kind
    return None


STATEMENT_DOCS_MAX = 2          # pin statements only when the question is scoped to at most this many filings

_SQL = """
SELECT c.id AS chunk_id, 0.0::float8 AS score,
       d.doc_key, d.ticker, d.company, d.fiscal_year, d.fiscal_period, d.form_type,
       d.report_date::text AS report_date, c.section, c.page_start, c.page_end,
       c.chunk_type, c.text, c.meta
FROM chunks c JOIN documents d ON d.id = c.document_id
WHERE d.status = 'ready' AND c.chunk_type = 'table' AND d.doc_key = ANY (%(docs)s::text[])
  AND left(c.text, 400) ~* '(balance\\s+sheets?|statements?\\s+of\\s+(income|operations|earnings|cash\\s+flows?|financial\\s+(position|condition)))'
ORDER BY d.report_date DESC NULLS LAST, c.id
"""


def statement_hits(db: "Database", doc_keys: list[str]) -> list["Hit"]:
    """The table chunks of the primary statements of these filings, newest filing first."""
    from app.retrieval.keyword import Hit

    if not doc_keys:
        return []
    rows = db.query(_SQL, {"docs": list(doc_keys)})
    return [Hit(**{**r, "meta": r["meta"] or {}}) for r in rows if statement_kind(r["text"]) is not None]
