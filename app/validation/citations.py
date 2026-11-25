"""Check 1 — citations exist and quotes really come from the cited chunk."""

from __future__ import annotations

import re
import unicodedata

MIN_QUOTE_TOKENS = 3

_TOKEN_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|[^\W\d_]+")
_ELLIPSIS_RE = re.compile(r"\.{3,}|…|\[\s*\.{3}\s*\]")


def tokens(text: str) -> list[str]:
    """Case-folded word/number tokens.  Whitespace and punctuation differences
    disappear; digits keep their separators so 1.5 never equals 15."""
    return _TOKEN_RE.findall(unicodedata.normalize("NFKC", text).casefold())


def _find(haystack: str, needle: list[str], start: int) -> int:
    """Index just past `needle` in the padded token string, or -1."""
    probe = " " + " ".join(needle) + " "
    pos = haystack.find(probe, start)
    return -1 if pos < 0 else pos + len(probe) - 1


def quote_in_text(quote: str, text: str, *, min_tokens: int = MIN_QUOTE_TOKENS) -> tuple[bool, str]:
    """True if `quote` is a contiguous token subsequence of `text`.

    An ellipsis in the quote splits it into segments that must all appear in
    the same text, in order; each segment must be long enough to be evidence.
    Returns (ok, reason-if-not-ok).
    """
    segments = [tokens(part) for part in _ELLIPSIS_RE.split(quote)]
    segments = [s for s in segments if s]
    if not segments:
        return False, "empty quote"
    short = [s for s in segments if len(s) < min_tokens]
    if short:
        # A table row with a label and one figure ("| 2010 | 3160 |") has two tokens.  Quoted whole it is
        # as exact as evidence gets, so it is accepted; a shorter or partial fragment is still refused.
        rows = {tuple(tokens(line)) for line in text.splitlines() if "|" in line}
        if not all(len(s) >= 2 and tuple(s) in rows for s in short):
            return False, f"quote segment shorter than {min_tokens} tokens"
    haystack = " " + " ".join(tokens(text)) + " "
    cursor = 0
    for seg in segments:
        cursor = _find(haystack, seg, cursor)
        if cursor < 0:
            return False, "quote not found in cited chunk"
    return True, ""
