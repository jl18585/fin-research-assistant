"""EDGAR HTML filing (inline XBRL) -> ordered blocks.

HTML filings have no pages, so blocks carry `page=None`; a chunk is located by
its section and the index of its first and last block (`para_start`,
`para_end`).  Sections are "Part I, Item 2. Management's Discussion ...": a
10-Q repeats item numbers in its two parts, so the part is part of the label.

Tables go through the same grid normalisation as PDF tables.  EDGAR also uses
<table> for page layout (bullets, cover-page boxes); a table with no numeric
cell and at most two logical columns is treated as prose.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.ingest.chunking import Block
from app.ingest.pdf_parser import SECTION_UNIT_MAX_VALUE, ParsedDocument, TableInfo, item_heading
from app.ingest.tables import (Unit, find_unit, is_layout_grid, max_abs_value, money_like, needs_unit,
                               normalize_grid, to_markdown)

PARSER_NAME = "bs4-edgar-html"
PARSER_VERSION = "4"

_BLOCK_TAGS = {"p", "div", "table", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "tr", "td", "th",
               "section", "article", "blockquote", "center", "body", "html", "hr", "pre"}
_PART = re.compile(r"^part\s+(I{1,3}|IV)\b[\s.,:\-–—]*(.{0,80})$", re.IGNORECASE)
_FURNITURE = re.compile(r"^(table\s+of\s+contents|\d{1,3}|[ivxlc]{1,6})$", re.IGNORECASE)
_WS = re.compile(r"\s+")


_SPACE_BEFORE_CLOSE = re.compile(r"(?<=\d)\s+(?=[)%])")
_SPACE_BEFORE_PUNCT = re.compile(r"(?<=[\w%)])\s+(?=[.,;:](?:\s|$))")
# tags that separate words: anything block-level, table cells and line breaks.
# Inline tags (span, font, b, i, a, ix:nonFraction ...) do not: EDGAR HTML
# routinely splits one word across spans ("Unre" + "gistered").
_BREAKING = _BLOCK_TAGS | {"br"}


def _collect(node: Any, out: list[str]) -> None:
    for child in getattr(node, "children", []):
        name = getattr(child, "name", None)
        if name is None:
            out.append(str(child))
        elif name in _BREAKING:
            out.append(" ")
            _collect(child, out)
            out.append(" ")
        else:
            _collect(child, out)


def _text(node: Any) -> str:
    parts: list[str] = []
    _collect(node, parts)
    text = _WS.sub(" ", "".join(parts).replace("\xa0", " ")).strip()
    return _SPACE_BEFORE_PUNCT.sub("", _SPACE_BEFORE_CLOSE.sub("", text))


def _hidden(tag: Any) -> bool:
    style = (tag.get("style") or "").replace(" ", "").lower()
    return "display:none" in style


def _table_grid(table: Any) -> list[list[str | None]]:
    rows: list[list[str | None]] = []
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue                                   # row of a nested table
        row: list[str | None] = []
        for cell in tr.find_all(["td", "th"], recursive=False):
            text = _text(cell)
            try:
                span = max(1, min(int(cell.get("colspan") or 1), 60))
            except ValueError:
                span = 1
            row.append(text)
            # continuation cells of a span: None, like a PDF extractor reports them
            row.extend([None] * (span - 1))
        if any(c for c in row):
            rows.append(row)
    return rows


def parse_html(path: str | Path) -> ParsedDocument:
    from bs4 import BeautifulSoup

    raw = Path(path).read_bytes()
    try:
        soup = BeautifulSoup(raw, "lxml")
    except Exception:                                   # lxml missing or choking: fall back
        soup = BeautifulSoup(raw, "html.parser")
    for tag in soup.find_all(["script", "style", "head", "ix:header", "ix:hidden"]):
        tag.decompose()
    for tag in soup.find_all(True):
        if not tag.decomposed and _hidden(tag):
            tag.decompose()

    blocks: list[Block] = []
    tables: list[TableInfo] = []
    part = ""
    section = ""
    section_unit: Unit | None = None
    recent_text: list[str] = []
    layout_tables = 0
    furniture = 0

    def emit_text(text: str) -> None:
        nonlocal part, section, section_unit, furniture
        if not text:
            return
        if _FURNITURE.match(text):
            furniture += 1
            return
        m = _PART.match(text)
        if m and len(text) <= 90 and not text.rstrip().endswith((".", ",")) or (m and not m.group(2)):
            part = "Part " + m.group(1).upper()         # type: ignore[union-attr]
            section, section_unit = part, None
        heading = item_heading(text)
        if heading:
            section = f"{part}, {heading}" if part else heading
            section_unit = None
        if len(text) <= 250:
            u = find_unit(text)
            if u:
                section_unit = u
        blocks.append(Block("text", text, section=section, page=None))
        recent_text.append(text)
        del recent_text[:-3]

    def emit_table(table: Any) -> None:
        nonlocal layout_tables
        raw_rows = _table_grid(table)
        if not raw_rows:
            return
        grid = normalize_grid(raw_rows)
        if is_layout_grid(grid) or len(grid.rows) < 2 or grid.n_cols < 2:
            layout_tables += 1
            for row in grid.rows:
                emit_text(" ".join(c for c in row if c))
            return
        unit: Unit | None = None
        source: str | None = None
        note = ""
        if needs_unit(grid.rows):
            unit = find_unit("\n".join(" ".join(r) for r in grid.rows[:5]))
            source = "table" if unit else None
            if unit is None:
                caption_text = "\n".join(t for t in recent_text[-2:] if len(t) <= 250)
                unit = find_unit(caption_text, last=True) if money_like(grid.rows) else None
                source = "caption" if unit else None
            if unit is None and section_unit is not None and money_like(grid.rows) \
                    and max_abs_value(grid.rows) < SECTION_UNIT_MAX_VALUE:
                unit, source = section_unit, "section_default"
                note = f"[unit caption stated earlier in this section: {unit.caption}]"
        text = "\n".join(x for x in (note, to_markdown(grid.rows)) if x)
        meta = {"unit": unit.scale if unit else None, "unit_caption": unit.caption if unit else None,
                "unit_source": source, "has_header": False, "n_rows": len(grid.rows), "n_cols": grid.n_cols,
                "numeric": grid.n_numeric_cells > 0}
        blocks.append(Block("table", text, section=section, page=None, meta=meta))
        tables.append(TableInfo(page=0, index_on_page=len(tables), n_rows=len(grid.rows), n_cols=grid.n_cols,
                                n_numeric_cells=grid.n_numeric_cells, unit=unit.scale if unit else None,
                                unit_caption=unit.caption if unit else None, unit_source=source, has_header=False,
                                caption="", bbox=(0.0, 0.0, 0.0, 0.0)))
        recent_text.clear()

    def walk(node: Any) -> None:
        for child in getattr(node, "children", []):
            name = getattr(child, "name", None)
            if name is None:
                continue
            if name == "table":
                emit_table(child)
            elif child.find(lambda t: t.name in _BLOCK_TAGS) is not None:
                walk(child)
            else:
                emit_text(_text(child))

    walk(soup.body or soup)
    stats = {
        "parser": PARSER_NAME, "parser_version": PARSER_VERSION, "n_pages": None,
        "n_blocks": len(blocks), "n_tables": len(tables), "layout_tables_as_text": layout_tables,
        "furniture_lines_dropped": furniture,
        "n_numeric_tables": sum(1 for t in tables if t.n_numeric_cells > 0),
        "n_numeric_tables_with_unit": sum(1 for t in tables if t.n_numeric_cells > 0 and t.unit),
        "unit_sources": {k: sum(1 for t in tables if t.unit_source == k)
                         for k in ("caption", "table", "section_default")},
        "n_tables_with_header": 0,
        "sections": list(dict.fromkeys(b.section for b in blocks if b.section)),
        "n_chars": sum(len(b.text) for b in blocks),
    }
    return ParsedDocument(n_pages=0, blocks=blocks, tables=tables, stats=stats)
