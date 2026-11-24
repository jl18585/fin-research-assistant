"""PDF filing -> ordered blocks (prose paragraphs and tables) with page numbers.

Pages are numbered from 1 = first physical page of the PDF file (not the
number printed on the page).  Tables are found from the ruling/shading
rectangles the PDF draws (pdfplumber's "lines" strategy); everything outside a
table's bounding box is prose.

For every table we also recover what the ruled area usually leaves out:
  * the caption lines directly above it (statement title, "Years ended ...");
  * the column heads, by placing the words above the table over the table's
    logical columns;
  * the unit caption ("In millions, except per share data"), searched in the
    caption, then the table itself, then the page text above the table, then
    the rest of the page - `unit_source` records where it was found.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.ingest.chunking import Block
from app.ingest.tables import (Grid, Unit, drop_empty_columns, find_unit, is_layout_grid, max_abs_value,
                               money_like, needs_unit, normalize_grid, to_markdown)

PARSER_NAME = "pdfplumber-lattice"
PARSER_VERSION = "6"

# A section-level unit ("Dollars in millions") is not applied to a table that
# contains a number this large: in millions that would be a trillion dollars,
# so the table is counting something else (shares, units, accounts).
SECTION_UNIT_MAX_VALUE = 1_000_000

_ITEM = re.compile(
    r"^items?\s+(\d{1,2}[A-C]?(?:\s*(?:,|and|&|,\s*and)\s*\d{1,2}[A-C]?)*)\s*[.:\-–—]?\s*(.{0,140})$",
    re.IGNORECASE)
_PART = re.compile(r"^part\s+(I{1,3}|IV)\b\.?\s*$", re.IGNORECASE)
_PAGE_NO = re.compile(r"^(?:page\s+)?(\d{1,4}|[A-Z]-\d{1,3})$", re.IGNORECASE)
_TOC_LINE = re.compile(r"^table\s+of\s+contents$", re.IGNORECASE)
_ENDS_WITH_PAGE = re.compile(r"\s\d{1,3}$")
# Characters PostgreSQL text cannot hold (NUL) or that are never meaningful in
# a filing.  PDFs emit them for glyphs with no Unicode mapping, typically
# ligatures ("ti", "fi") in embedded fonts.
_UNMAPPED = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
REPLACEMENT = "\ufffd"


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float


@dataclass
class Line:
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words)

    @property
    def bottom(self) -> float:
        return max(w.bottom for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    def segments(self, gap: float) -> list[list[Word]]:
        """Runs of words separated by a horizontal gap wider than `gap`."""
        segs: list[list[Word]] = [[self.words[0]]]
        for prev, cur in zip(self.words, self.words[1:]):
            if cur.x0 - prev.x1 > gap:
                segs.append([cur])
            else:
                segs[-1].append(cur)
        return segs


@dataclass
class TableInfo:
    page: int
    index_on_page: int
    n_rows: int
    n_cols: int
    n_numeric_cells: int
    unit: str | None
    unit_caption: str | None
    unit_source: str | None          # caption | table | page_above | page_below | None
    has_header: bool
    caption: str
    bbox: tuple[float, float, float, float]


@dataclass
class ParsedDocument:
    n_pages: int
    blocks: list[Block]
    tables: list[TableInfo]
    stats: dict[str, Any] = field(default_factory=dict)


def _group_lines(words: list[dict[str, Any]], y_tol: float = 3.0) -> list[Line]:
    ws = sorted((Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"]) for w in words),
                key=lambda w: (round(w.top, 1), w.x0))
    lines: list[list[Word]] = []
    for w in ws:
        mid = (w.top + w.bottom) / 2
        if lines:
            last = lines[-1]
            ltop = min(x.top for x in last)
            lbot = max(x.bottom for x in last)
            if ltop - y_tol / 2 <= mid <= lbot + y_tol / 2:
                last.append(w)
                continue
        lines.append([w])
    return [Line(sorted(l, key=lambda w: w.x0)) for l in lines]


def _is_caption_like(text: str) -> bool:
    if len(text) > 130:
        return False
    return not (text.endswith(".") and len(text) > 70)


def _column_heads(lines: list[Line], grid: Grid) -> tuple[list[str] | None, list[Line]]:
    """Place the words of the lines above a table over its logical columns.

    A line contributes to the header when every segment of it (run of words
    without a wide gap) sits over one column and at least one sits over a
    data column rather than the label column.  A segment is matched to a
    column that holds values first; a column with no values in this table is
    used only when no other column is under the segment.
    Returns (header cells or None, lines that were NOT used as header).
    """
    ranges = grid.col_xranges
    if not ranges or len(ranges) < 2 or any(r is None for r in ranges):
        return None, lines
    spans = [r for r in ranges if r is not None]
    filled = [any(row[i] for row in grid.rows) for i in range(len(spans))]
    header = [""] * len(spans)
    used: list[Line] = []
    rest: list[Line] = []

    def match(center: float, want_filled: bool) -> int | None:
        best, best_d = None, 1e9
        for i, (c0, c1) in enumerate(spans):
            if filled[i] != want_filled or (not want_filled and c1 - c0 < 20):
                continue
            if c0 - 8 <= center <= c1 + 8:
                d = abs(center - (c0 + c1) / 2)
                if d < best_d:
                    best, best_d = i, d
        return best

    for line in lines:
        placed: list[tuple[int, str]] = []
        ok = True
        for seg in line.segments(gap=9.0):
            x0, x1 = seg[0].x0, seg[-1].x1
            center = (x0 + x1) / 2
            best = match(center, True)
            if best is None:
                best = match(center, False)
            if best is None:
                ok = False
                break
            c0, c1 = spans[best]
            if best != 0 and (x1 - x0) > 1.6 * (c1 - c0) + 12:
                ok = False                      # one segment spanning several data columns
                break
            placed.append((best, " ".join(w.text for w in seg)))
        data_cols = {i for i, _ in placed if i != 0}
        if ok and data_cols and (len(placed) >= 2 or sum(filled) == 2):
            for i, text in placed:
                header[i] = (header[i] + " " + text).strip()
            used.append(line)
        else:
            rest.append(line)
    if not used:
        return None, lines
    return header, rest


_NUM_TOKEN = re.compile(r"^[($]*\d[\d,]*(?:\.\d+)?[)%]*$|^[—–-]$")


def _merge_striped(page: Any, cands: list[Any], lines: list["Line"]) -> list[tuple[tuple[float, float, float, float], list[list[str | None]], list[list[Any]]]]:
    """Table candidates -> (bbox, raw rows, cell bboxes).

    Filings often shade every other row instead of ruling the table.  The
    rectangle-based finder then reports each shaded row as its own one-row
    table and misses the rows in between.  Consecutive candidates with the
    same horizontal extent are merged into one region, the region is grown
    over adjacent unshaded rows, and the rows are re-read from the text lines
    using the column edges of the shaded rows.
    """
    out = []
    cands = sorted(cands, key=lambda t: t.bbox[1])
    i = 0
    while i < len(cands):
        t = cands[i]
        group = [t]
        j = i + 1
        while j < len(cands):
            prev, nxt = group[-1], cands[j]
            same_x = abs(prev.bbox[0] - nxt.bbox[0]) < 3 and abs(prev.bbox[2] - nxt.bbox[2]) < 3
            pitch = max(prev.bbox[3] - prev.bbox[1], 8.0)
            if same_x and len(prev.rows) <= 2 and len(nxt.rows) <= 2 and 0 <= nxt.bbox[1] - prev.bbox[3] <= 2.6 * pitch:
                group.append(nxt)
                j += 1
            else:
                break
        if len(group) == 1 and len(t.rows) > 1:
            out.append((tuple(t.bbox), t.extract(), [list(r.cells) for r in t.rows]))
            i += 1
            continue
        if len(group) == 1:
            # a lone shaded row: only a table if unshaded rows surround it; handled below
            pass
        x0, x1 = group[0].bbox[0], group[0].bbox[2]
        top, bottom = group[0].bbox[1], group[-1].bbox[3]
        row_h = max(group[0].bbox[3] - group[0].bbox[1], 8.0)

        label_right = min((c[2] for g in group for r in g.rows for c in r.cells[:1] if c), default=x0)

        def is_row(line: "Line") -> bool:
            """An unshaded table row: sits inside the table's width and what it
            has to the right of the label column is mostly numbers.  A sentence
            that merely contains a year is not a row."""
            if line.x0 < x0 - 3 or line.x1 > x1 + 3:
                return False
            data = [w for w in line.words if (w.x0 + w.x1) / 2 > label_right - 2]
            nums = [w for w in data if _NUM_TOKEN.match(w.text) or w.text in "$€£"]
            if not nums or len(nums) < 0.6 * len(data):
                return False
            return not line.text.rstrip().endswith((":", "."))

        grew = True
        while grew:
            grew = False
            for line in lines:
                mid = (line.top + line.bottom) / 2
                if top - 1.6 * row_h <= mid < top and is_row(line):
                    top, grew = line.top - 1, True
                elif bottom < mid <= bottom + 1.6 * row_h and is_row(line):
                    bottom, grew = line.bottom + 1, True
        edges = sorted({round(c[0], 1) for g in group for r in g.rows for c in r.cells if c} |
                       {round(c[2], 1) for g in group for r in g.rows for c in r.cells if c})
        rows_txt = [l for l in lines if top - 1 <= (l.top + l.bottom) / 2 <= bottom + 1
                    and l.x1 > x0 - 3 and l.x0 < x1 + 3]
        if len(rows_txt) < 2 or len(edges) < 3:
            i = j
            continue
        raw: list[list[str | None]] = []
        boxes: list[list[Any]] = []
        for line in rows_txt:
            cells: list[str | None] = [""] * (len(edges) - 1)
            for w in line.words:
                c = (w.x0 + w.x1) / 2
                k = max(0, min(len(edges) - 2, next((n for n in range(len(edges) - 1) if edges[n] <= c < edges[n + 1]), 0 if c < edges[0] else len(edges) - 2)))
                cells[k] = ((cells[k] or "") + " " + w.text).strip()
            raw.append(cells)
            boxes.append([(edges[n], line.top, edges[n + 1], line.bottom) for n in range(len(edges) - 1)])
        out.append(((x0, top, x1, bottom), raw, boxes))
        i = j
    return _join_stacked(out, lines)


def _edges(boxes: list[list[Any]]) -> list[float]:
    return sorted({round(c[0]) for row in boxes for c in row if c} | {round(c[2]) for row in boxes for c in row if c})


def _join_stacked(tables: list[Any], lines: list["Line"], max_gap: float = 12.0) -> list[Any]:
    """Join tables that are one table drawn in two blocks: same width, same
    column edges, a small vertical gap and no text in the gap (so the lower
    block has no caption or column heads of its own)."""
    tables = sorted(tables, key=lambda t: t[0][1])
    out: list[Any] = []
    for bbox, raw, boxes in tables:
        if out:
            pb, praw, pboxes = out[-1]
            gap = bbox[1] - pb[3]
            same_width = abs(pb[0] - bbox[0]) < 3 and abs(pb[2] - bbox[2]) < 3
            same_cols = bool(raw) and bool(praw) and len(raw[0]) == len(praw[0]) and _edges(boxes) == _edges(pboxes)
            text_between = any(pb[3] - 1 < (l.top + l.bottom) / 2 < bbox[1] + 1
                               and l.x1 > bbox[0] and l.x0 < bbox[2] for l in lines)
            if same_width and same_cols and -1 <= gap <= max_gap and not text_between:
                out[-1] = ((pb[0], pb[1], pb[2], bbox[3]), list(praw) + list(raw), list(pboxes) + list(boxes))
                continue
        out.append((bbox, raw, boxes))
    return out


def item_heading(line: str) -> str | None:
    """Normalised section label if `line` is a 10-K/10-Q Item heading
    ("ITEM 7. MANAGEMENT'S DISCUSSION ...", "Items 10, 11, 12 and 13. ..."),
    else None."""
    first = line.strip()
    m = _ITEM.match(first)
    if not m or len(first) > 150:
        return None
    title = m.group(2).strip()
    # a table-of-contents entry ends with its page number; a heading does not
    if _ENDS_WITH_PAGE.search(first) and not title.endswith((".", ")")):
        return None
    if title and not (title[0].isupper() or title[0].isdigit() or title[0] in "[("):
        return None                              # "item 7 of this report ..." inside prose
    if title and title[0].isupper() and len(title.split()) > 3 and title.endswith(".") \
            and sum(w[0].islower() for w in title.split() if w[0].isalpha()) > len(title.split()) / 2:
        return None                              # a sentence that happens to start with "Item 7. ..."
    plural = "," in m.group(1) or "and" in m.group(1).lower() or "&" in m.group(1)
    label = ("Items " if plural else "Item ") + " ".join(m.group(1).upper().replace("AND", "and").split())
    title = re.sub(r"\s*\(continued\)\s*$", "", title, flags=re.IGNORECASE).rstrip(".")
    return f"{label}. {title}" if title else label


def parse_pdf(path: str | Path, *, max_pages: int | None = None) -> ParsedDocument:
    import pdfplumber                      # imported here so the module loads without it

    blocks: list[Block] = []
    tables: list[TableInfo] = []
    section = ""
    section_unit: tuple[Unit, int] | None = None      # (unit caption stated in prose, page) for this section
    n_text_pages = 0
    empty_pages: list[int] = []
    unmapped_pages: list[int] = []        # pages where some glyphs had no Unicode mapping
    rejected_tables = 0
    layout_tables = 0
    with pdfplumber.open(str(path)) as pdf:
        n_pages = len(pdf.pages)
        for pno, page in enumerate(pdf.pages[:max_pages], start=1):
            words = page.extract_words(x_tolerance=2, y_tolerance=3, keep_blank_chars=False)
            if not words:
                empty_pages.append(pno)
                continue
            n_text_pages += 1
            if any(_UNMAPPED.search(w["text"]) for w in words):
                unmapped_pages.append(pno)
                for w in words:
                    w["text"] = _UNMAPPED.sub(REPLACEMENT, w["text"])
            lines = _group_lines(words)
            height = float(page.height)

            # ---- tables -------------------------------------------------------
            found = []
            for bbox, raw0, bboxes in _merge_striped(page, page.find_tables(), lines):
                raw = [[_UNMAPPED.sub(REPLACEMENT, c) if c else c for c in row] for row in raw0]
                grid = normalize_grid(raw, bboxes, drop_empty=False)
                if drop_empty_columns(grid, None)[0].n_cols < 2 or len(grid.rows) < 2:
                    rejected_tables += 1
                    continue
                if is_layout_grid(grid):          # bullet lists and boxed text stay in the prose flow
                    layout_tables += 1
                    continue
                found.append((bbox, grid))
            found.sort(key=lambda x: x[0][1])

            def in_table(line: Line) -> int | None:
                mid = (line.top + line.bottom) / 2
                for i, (bb, _) in enumerate(found):
                    if bb[1] - 1 <= mid <= bb[3] + 1 and line.x1 > bb[0] - 2 and line.x0 < bb[2] + 2:
                        return i
                return None

            free = [l for l in lines if in_table(l) is None]
            # header / footer furniture
            body: list[Line] = []
            for l in free:
                t = l.text.strip()
                if _TOC_LINE.match(t) and l.top < 0.08 * height:
                    continue
                if _PAGE_NO.match(t) and l is free[-1]:
                    continue
                body.append(l)

            # ---- paragraphs (prose outside tables) --------------------------------
            n_toc = sum(1 for l in body if _ITEM.match(l.text.strip()) and _ENDS_WITH_PAGE.search(l.text))
            toc_page = n_toc >= 3
            paras: list[list[Line]] = []
            cur: list[Line] = []
            for l in body:
                if cur:
                    prev = cur[-1]
                    h = max(prev.bottom - prev.top, 1.0)
                    gap = l.top - prev.bottom
                    table_between = any(prev.bottom <= bb[1] and bb[3] <= l.top + 2 for bb, _ in found)
                    heading = (not toc_page) and (item_heading(l.text) or item_heading(prev.text))
                    # column heads set over the right-hand columns directly under a sentence
                    # are not a continuation of that sentence
                    shifted = l.x0 - prev.x0 > 60 and prev.text.rstrip().endswith((".", ":"))
                    if gap > 0.45 * h or gap < -h or table_between or heading or shifted:
                        paras.append(cur)
                        cur = []
                cur.append(l)
            if cur:
                paras.append(cur)

            # ---- caption, column heads, unit for each table -----------------------
            consumed: set[int] = set()
            table_items: list[tuple[float, dict[str, Any]]] = []
            for ti, (bb, grid) in enumerate(found):
                prev_bottom = found[ti - 1][0][3] if ti else 0.0
                above = [pa for pa in paras if pa[-1].bottom <= bb[1] + 2 and pa[0].top >= prev_bottom - 2]
                cap_paras: list[list[Line]] = []
                limit_y = bb[1]
                for pa in reversed(above):
                    text = " ".join(l.text for l in pa)
                    caption_like = (
                        (len(pa) <= 3 and len(text) <= 260 and all(len(l.text) <= 130 for l in pa)
                         and not (text.endswith(".") and len(text) > 70))
                        # stacked column heads: several short lines, none of them a sentence
                        or (len(pa) <= 7 and len(text) <= 420 and all(len(l.text) <= 95 for l in pa)
                            and not any(l.text.endswith(".") for l in pa)))
                    if len(cap_paras) >= 5 or limit_y - pa[-1].bottom > 30 or not caption_like:
                        break
                    cap_paras.insert(0, pa)
                    limit_y = pa[0].top
                cap = [l for pa in cap_paras for l in pa]
                header, cap_rest = _column_heads(cap, grid)
                grid, header = drop_empty_columns(grid, header)
                for pa in cap_paras:
                    consumed.add(id(pa))
                caption_text = "\n".join(l.text for l in cap_rest)
                header_text = " ".join(header) if header else ""
                table_text = "\n".join(" ".join(r) for r in grid.rows[:4])
                page_text_above = "\n".join(l.text for l in lines if l.bottom <= bb[1] + 2)
                page_text_below = "\n".join(l.text for l in lines if l.top >= bb[3] - 2)

                unit: Unit | None = None
                unit_source: str | None = None
                if needs_unit(grid.rows):
                    inheritable = money_like(grid.rows)
                    for src, text, last in (
                        ("caption", caption_text + "\n" + header_text, True),
                        ("table", table_text, False),
                        ("page_above", page_text_above, True),
                        ("page_below", page_text_below, False),
                    ):
                        if src.startswith("page_") and not inheritable:
                            continue                # rates, years, counts: a caption elsewhere is not theirs
                        unit = find_unit(text, last=last)
                        if unit:
                            unit_source = src
                            break
                table_items.append((bb[1], {
                    "grid": grid, "header": header, "caption": caption_text, "unit": unit,
                    "unit_source": unit_source, "bbox": tuple(bb), "index": ti,
                }))

            # ---- merge in reading order, tracking section and section-level unit ----
            items: list[tuple[float, list[Line] | None, dict[str, Any] | None]] = [
                (pa[0].top, pa, None) for pa in paras if id(pa) not in consumed]
            items += [(y, None, t) for y, t in table_items]
            items.sort(key=lambda x: x[0])
            for _, para, tab in items:
                if para is not None:
                    text = " ".join(l.text for l in para)
                    if _PART.match(text.strip()):
                        continue
                    new_section = None if toc_page else item_heading(text)
                    if new_section and new_section != section:
                        section = new_section
                        section_unit = None
                    if len(text) <= 250:
                        u = find_unit(text)
                        if u:
                            section_unit = (u, pno)
                    blocks.append(Block("text", text, section=section, page=pno))
                    continue
                assert tab is not None
                grid, unit, unit_source = tab["grid"], tab["unit"], tab["unit_source"]
                note = ""
                if unit and unit_source in ("page_above", "page_below"):
                    note = f"[unit caption found elsewhere on this page: {unit.caption}]"
                elif unit is None and needs_unit(grid.rows) and money_like(grid.rows) and section_unit is not None \
                        and max_abs_value(grid.rows) < SECTION_UNIT_MAX_VALUE:
                    unit, unit_source = section_unit[0], "section_default"
                    note = (f"[unit caption stated for this section on page {section_unit[1]}: "
                            f"{unit.caption}]")
                parts = [x for x in (tab["caption"], note, to_markdown(grid.rows, tab["header"])) if x]
                meta = {
                    "unit": unit.scale if unit else None,
                    "unit_caption": unit.caption if unit else None,
                    "unit_source": unit_source,
                    "has_header": tab["header"] is not None,
                    "n_rows": len(grid.rows), "n_cols": grid.n_cols,
                    "numeric": grid.n_numeric_cells > 0,
                }
                blocks.append(Block("table", "\n".join(parts), section=section, page=pno, meta=meta))
                tables.append(TableInfo(
                    page=pno, index_on_page=tab["index"], n_rows=len(grid.rows), n_cols=grid.n_cols,
                    n_numeric_cells=grid.n_numeric_cells, unit=unit.scale if unit else None,
                    unit_caption=unit.caption if unit else None, unit_source=unit_source,
                    has_header=tab["header"] is not None, caption=tab["caption"], bbox=tab["bbox"],
                ))

    stats = {
        "parser": PARSER_NAME, "parser_version": PARSER_VERSION,
        "n_pages": n_pages, "n_text_pages": n_text_pages, "empty_pages": empty_pages,
        "pages_with_unmapped_glyphs": unmapped_pages,
        "n_blocks": len(blocks), "n_tables": len(tables), "rejected_table_candidates": rejected_tables,
        "layout_tables_as_text": layout_tables,
        "n_numeric_tables": sum(1 for t in tables if t.n_numeric_cells > 0),
        "n_numeric_tables_with_unit": sum(1 for t in tables if t.n_numeric_cells > 0 and t.unit),
        "unit_sources": {k: sum(1 for t in tables if t.unit_source == k)
                         for k in ("caption", "table", "page_above", "page_below", "section_default")},
        "n_tables_with_header": sum(1 for t in tables if t.has_header),
        "sections": list(dict.fromkeys(b.section for b in blocks if b.section)),
    }
    return ParsedDocument(n_pages=n_pages, blocks=blocks, tables=tables, stats=stats)
