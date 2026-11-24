"""Section-aware chunking.

Input: a document already parsed into ordered blocks (text paragraphs and
tables), each tagged with its section and, for PDFs, its page.
Output: chunks of roughly 300-500 tokens that
  * never cross a section boundary,
  * carry a small overlap with the previous text chunk of the same section,
  * keep every table whole (a table is one chunk, however long; only tables
    beyond `table_hard_max` tokens are split, on row boundaries, with the
    header rows repeated in every part).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

BlockType = Literal["text", "table"]

_TOKEN = re.compile(r"\w+|[^\w\s]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'“])")


def approx_tokens(text: str) -> int:
    """Tokenizer-free estimate (words + punctuation marks).  For English
    financial prose this over-counts BPE tokens slightly, which errs on the
    side of smaller chunks.  Swap in a real tokenizer via `count_tokens`."""
    return len(_TOKEN.findall(text))


@dataclass(frozen=True)
class Block:
    type: BlockType
    text: str
    section: str = ""
    page: int | None = None
    meta: dict[str, Any] | None = field(default=None, compare=False, hash=False)   # table facts: unit, header ...


@dataclass
class Chunk:
    text: str
    chunk_type: BlockType
    section: str
    page_start: int | None
    page_end: int | None
    seq: int = 0                      # order within the document
    para_start: int | None = None     # index of first source block (HTML has no pages)
    para_end: int | None = None
    table_part: int | None = None     # set only when an oversized table was split
    n_tokens: int = 0
    meta: dict[str, object] = field(default_factory=dict)


def split_sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_END.split(text.strip()) if s]


def _split_long_text(text: str, max_tokens: int, count: Callable[[str], int]) -> list[str]:
    """Break a paragraph longer than max_tokens on sentence boundaries (and,
    for a single enormous sentence, on word boundaries)."""
    pieces: list[str] = []
    buf: list[str] = []
    for sent in split_sentences(text):
        if count(sent) > max_tokens:
            if buf:
                pieces.append(" ".join(buf))
                buf = []
            words = sent.split()
            cur: list[str] = []
            for w in words:
                cur.append(w)
                if count(" ".join(cur)) >= max_tokens:
                    pieces.append(" ".join(cur))
                    cur = []
            if cur:
                pieces.append(" ".join(cur))
            continue
        if buf and count(" ".join(buf + [sent])) > max_tokens:
            pieces.append(" ".join(buf))
            buf = []
        buf.append(sent)
    if buf:
        pieces.append(" ".join(buf))
    return pieces


def _overlap_tail(text: str, overlap_tokens: int, count: Callable[[str], int]) -> str:
    """Trailing whole sentences of `text` totalling at most overlap_tokens."""
    if overlap_tokens <= 0:
        return ""
    tail: list[str] = []
    for sent in reversed(split_sentences(text)):
        if count(" ".join([sent] + tail)) > overlap_tokens:
            break
        tail.insert(0, sent)
    return " ".join(tail)


def _split_table(text: str, hard_max: int, count: Callable[[str], int]) -> list[str]:
    """Split a Markdown table on row boundaries, repeating the header."""
    lines = text.strip().splitlines()
    sep = next((i for i, ln in enumerate(lines) if re.fullmatch(r"\s*\|?[\s:|-]+\|?\s*", ln) and "-" in ln), None)
    header = lines[: sep + 1] if sep is not None else lines[:1]
    body = lines[len(header):]
    parts: list[str] = []
    cur: list[str] = []
    for row in body:
        if cur and count("\n".join(header + cur + [row])) > hard_max:
            parts.append("\n".join(header + cur))
            cur = []
        cur.append(row)
    if cur or not parts:
        parts.append("\n".join(header + cur))
    return parts


def chunk_blocks(
    blocks: list[Block],
    *,
    target_tokens: int = 400,
    max_tokens: int = 500,
    overlap_tokens: int = 50,
    table_hard_max: int = 3000,
    count_tokens: Callable[[str], int] = approx_tokens,
) -> list[Chunk]:
    if not (0 <= overlap_tokens < target_tokens <= max_tokens):
        raise ValueError("need 0 <= overlap_tokens < target_tokens <= max_tokens")
    chunks: list[Chunk] = []

    buf: list[str] = []          # paragraphs of the text chunk being built
    buf_pages: list[int] = []
    buf_paras: list[int] = []
    buf_section = ""
    carry = ""                   # overlap text from the previous chunk of this section

    def emit_text() -> None:
        nonlocal buf, buf_pages, buf_paras, carry
        if not buf:
            return
        body = "\n\n".join(buf)
        text = (carry + "\n\n" + body) if carry else body
        chunks.append(Chunk(
            text=text, chunk_type="text", section=buf_section,
            page_start=min(buf_pages) if buf_pages else None,
            page_end=max(buf_pages) if buf_pages else None,
            para_start=buf_paras[0], para_end=buf_paras[-1],
            n_tokens=count_tokens(text), meta={"overlap_tokens": count_tokens(carry) if carry else 0},
        ))
        carry = _overlap_tail(body, overlap_tokens, count_tokens)
        buf, buf_pages, buf_paras = [], [], []

    for idx, block in enumerate(blocks):
        text = block.text.strip()
        if not text:
            continue
        if block.section != buf_section:
            emit_text()
            buf_section, carry = block.section, ""      # no overlap across sections
        if block.type == "table":
            emit_text()
            carry = ""                                   # do not smear prose into the next chunk across a table
            parts = [text] if count_tokens(text) <= table_hard_max else _split_table(
                text, table_hard_max, count_tokens)
            for p_i, part in enumerate(parts):
                chunks.append(Chunk(
                    text=part, chunk_type="table", section=block.section,
                    page_start=block.page, page_end=block.page, para_start=idx, para_end=idx,
                    table_part=p_i if len(parts) > 1 else None, n_tokens=count_tokens(part),
                    meta=dict(block.meta) if block.meta else {},
                ))
            continue
        budget = max_tokens - count_tokens(carry) if carry else max_tokens
        pieces = [text] if count_tokens(text) <= budget else _split_long_text(
            text, max(target_tokens - overlap_tokens, 1), count_tokens)
        for piece in pieces:
            current = count_tokens("\n\n".join(buf)) if buf else 0
            carry_cost = count_tokens(carry) if carry else 0
            if buf and current + count_tokens(piece) + carry_cost > max_tokens:
                emit_text()
            buf.append(piece)
            buf_paras.append(idx)
            if block.page is not None:
                buf_pages.append(block.page)
            if count_tokens("\n\n".join(buf)) >= target_tokens:
                emit_text()
    emit_text()
    for i, c in enumerate(chunks):
        c.seq = i
    return chunks


WINDOW_SENTENCES = 3
WINDOW_STRIDE = 2
WINDOW_MAX_WORDS = 120


def sentence_windows(text: str, size: int = WINDOW_SENTENCES, stride: int = WINDOW_STRIDE,
                     max_words: int = WINDOW_MAX_WORDS) -> list[str]:
    """Overlapping runs of `size` sentences, `stride` apart, for the finer embeddings
    (migration 0004).  Paragraph breaks count as sentence ends; a sentence longer
    than `max_words` is cut into pieces of that length.  A text of one window or
    less gives no windows: the chunk's own embedding already is that window."""
    units: list[str] = []
    for para in text.split("\n"):
        for sent in split_sentences(para):
            words = sent.split()
            for i in range(0, len(words), max_words):
                units.append(" ".join(words[i:i + max_words]))
    if len(units) <= size:
        return []
    out = [" ".join(units[i:i + size]) for i in range(0, len(units) - size + stride, stride)]
    return [w for w in out if w]
