"""Search queries written by the model (multi-query retrieval).

A question and the passage that answers it often share no words: a user asks
whether a company "kept its customers", the filing reports "retention"; a user
asks for "the largest liability", the answer is a line of the balance sheet,
which never says "largest".  Neither BM25 nor a small embedding model bridges
that.  Before searching, the model is asked for three extra queries: the
subject in a filing's vocabulary, the statement or table that would hold the
answer, and a sentence shaped like the answer.  Each query is searched like the
question itself and all rankings are fused.

The model sees only the question, never the corpus, and is told not to answer.
Company, period and form filters still come from the question alone.
"""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

EXPAND_PROMPT_VERSION = "x1"
MAX_QUERIES = 3
MAX_QUERY_CHARS = 300

SYSTEM = """You prepare searches over SEC filings (Form 10-K and 10-Q). You are given a question. \
Do not answer it. Write three search queries that would find the passage or table of a filing that holds the answer.

Reply with one JSON object and nothing else: {"queries": ["...", "...", "..."]}

1. The subject of the question in the vocabulary a filing uses, as keywords. Leave out the company name and the year. \
For example, "how many people work there" becomes "number of employees headcount full-time part-time", and \
"did it buy back stock" becomes "repurchases of common stock share repurchase program".
2. The name of the financial statement, note or table where the answer would be printed, with a few of its usual \
line items. For example: "consolidated statements of cash flows purchases of property and equipment capital expenditures".
3. One sentence as it could appear in the filing and answer the question. Use X for any number you do not know."""


class Completer(Protocol):
    def complete(self, system: str, user: str, *, max_tokens: int = 4000) -> Any: ...


def parse_queries(text: str) -> list[str]:
    """The queries in a model reply; [] when the reply is not the expected JSON."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    queries = data.get("queries") if isinstance(data, dict) else None
    if not isinstance(queries, list):
        return []
    out: list[str] = []
    for q in queries:
        if isinstance(q, str) and q.strip():
            out.append(" ".join(q.split())[:MAX_QUERY_CHARS])
    return out[:MAX_QUERIES]


MAX_CACHED = 5000


class QueryExpander:
    """Calls the model once per distinct question and keeps the result.  A failed
    call or an unusable reply gives no extra queries: the search then runs on the
    question alone, and `failures` counts it."""

    def __init__(self, llm: Completer) -> None:
        self.llm = llm
        self.cache: dict[str, list[str]] = {}
        self.calls = 0
        self.failures = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_usd = 0.0

    def __call__(self, question: str) -> list[str]:
        if question in self.cache:
            return self.cache[question]
        queries: list[str] = []
        try:
            resp = self.llm.complete(SYSTEM, question, max_tokens=700)
            self.calls += 1
            self.tokens_in += int(getattr(resp, "tokens_in", 0) or 0)
            self.tokens_out += int(getattr(resp, "tokens_out", 0) or 0)
            self.cost_usd += float(getattr(resp, "cost_usd", 0.0) or 0.0)
            queries = parse_queries(resp.text)
        except Exception:
            queries = []
        if not queries:
            self.failures += 1
        if len(self.cache) >= MAX_CACHED:             # a long-running service sees unlimited distinct questions
            self.cache.clear()
        self.cache[question] = queries
        return queries
