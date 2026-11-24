"""Turn a raw table grid (as a PDF or HTML table extractor returns it) into a
clean Markdown table, and find the unit caption that applies to it.

Filing tables arrive with layout cells, not logical cells: "$" sits in its own
cell, a closing ")" or "%" in another, numbers span two grid columns, and
spacer columns separate periods.  `normalize_grid` merges those back into one
logical column per period without ever merging two numbers together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

Cell = str | None
BBox = tuple[float, float, float, float]          # x0, top, x1, bottom

_CURRENCY = re.compile(r"^[$€£¥]$")
_SUFFIX = re.compile(r"^\)?\s*%?$|^\)$|^pts?\.?$|^bps$", re.IGNORECASE)
_HAS_DIGIT = re.compile(r"\d")
_NUMERIC_CELL = re.compile(r"^[($€£¥\s-]*\d[\d,]*(?:\.\d+)?\s*[)%]*\s*(?:x|pts?\.?|bps)?$", re.IGNORECASE)
_DASH_CELL = re.compile(r"^[($\s]*[—–-]+[)%\s]*$")

# "(In millions, except per share data)", "(Dollars in thousands)", "(Millions)",
# "$ in millions", "in billions of dollars" ...
_UNIT_PAREN = re.compile(
    r"\(\s*(?:[^()\n]{0,60}?\b)?(thousands|millions|billions)\b[^()\n]{0,90}\)", re.IGNORECASE)
_UNIT_BARE = re.compile(
    r"\b(?:(?:U\.?S\.?\s+)?dollars?|amounts?|\$|USD)?\s*in\s+(thousands|millions|billions)\b(?:\s+of\s+(?:U\.?S\.?\s+)?dollars)?"
    r"(?:,?\s+except\s+[^.;()\n]{0,80})?", re.IGNORECASE)


@dataclass(frozen=True)
class Unit:
    scale: str            # "thousands" | "millions" | "billions"
    caption: str          # the matched source text, verbatim


def find_unit(text: str, *, last: bool = False) -> Unit | None:
    """First (or, with last=True, last) unit caption in `text`."""
    hits: list[tuple[int, Unit]] = []
    for rx in (_UNIT_PAREN, _UNIT_BARE):
        for m in rx.finditer(text):
            hits.append((m.start(), Unit(m.group(1).lower(), " ".join(m.group(0).split()))))
    if not hits:
        return None
    # a parenthesised caption contains the bare form: keep the longer of two overlapping hits
    spans = sorted(((pos, pos + len(u.caption), u) for pos, u in hits), key=lambda x: (x[0], -(x[1] - x[0])))
    kept: list[tuple[int, int, Unit]] = []
    for a, b, u in spans:
        if kept and a < kept[-1][1] + 2:
            continue
        kept.append((a, b, u))
    return kept[-1][2] if last else kept[0][2]


def is_numeric(cell: str) -> bool:
    return bool(_NUMERIC_CELL.match(cell.strip()))


_CURRENCY_GAP = re.compile(r"^([($€£¥]+)\s+(?=[\d(—–-])")


def _clean(cell: Cell) -> str:
    if not cell:
        return ""
    return _CURRENCY_GAP.sub(r"\1", " ".join(cell.split()))


_VALUE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def max_abs_value(rows: Sequence[Sequence[str]]) -> float:
    """Largest number written in the numeric cells of a table (0 if none)."""
    best = 0.0
    for row in rows:
        for cell in row:
            if is_numeric(cell):
                m = _VALUE.search(cell)
                if m:
                    best = max(best, float(m.group(0).replace(",", "")))
    return best


@dataclass
class Grid:
    rows: list[list[str]]                       # logical cells, every row the same width
    col_xranges: list[tuple[float, float] | None] = field(default_factory=list)
    n_numeric_cells: int = 0

    @property
    def n_cols(self) -> int:
        return len(self.rows[0]) if self.rows else 0


def normalize_grid(
    raw: Sequence[Sequence[Cell]],
    cell_bboxes: Sequence[Sequence[BBox | None]] | None = None,
    *,
    drop_empty: bool = True,
) -> Grid:
    """Merge layout cells into logical columns.

    Grid columns are unioned when, in some row,
      * a currency sign is followed by a number,
      * a number is followed by a closing ")" / "%" cell, or
      * a number spans several grid columns (the extractor reports the
        continuation cells as None).
    Two cells that both contain digits are never unioned, so two periods can
    not collapse into one column.  Columns empty in every row are dropped
    unless drop_empty=False (a caller that still has to place column heads
    needs them: a head can sit over a column with no values in this table).
    """
    n = max((len(r) for r in raw), default=0)
    rows = [list(r) + [None] * (n - len(r)) for r in raw]
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    def digit_cols_per_row() -> list[list[int]]:
        return [[c for c in range(n) if r[c] and _HAS_DIGIT.search(r[c] or "")] for r in rows]

    proposals: list[tuple[int, int]] = []
    for r in rows:
        c = 0
        while c < n:
            text = _clean(r[c])
            if not text:
                c += 1
                continue
            # numeric cell spanning following grid columns
            if is_numeric(text) or _DASH_CELL.match(text):
                d = c + 1
                while d < n and r[d] is None:
                    proposals.append((c, d))
                    d += 1
            if _CURRENCY.match(text):
                d = c + 1
                while d < n and not _clean(r[d]):
                    d += 1
                if d < n and (is_numeric(_clean(r[d])) or _DASH_CELL.match(_clean(r[d]))):
                    for k in range(c, d):
                        proposals.append((k, k + 1))
            if text in (")", "%", ")%") or (len(text) <= 4 and _SUFFIX.match(text) and text):
                d = c - 1
                while d >= 0 and not _clean(r[d]):
                    d -= 1
                if d >= 0 and _HAS_DIGIT.search(_clean(r[d])):
                    for k in range(d, c):
                        proposals.append((k, k + 1))
            c += 1

    digit_cols = digit_cols_per_row()
    for a, b in proposals:
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        # refuse a union that would put two digit-bearing cells of one row together
        clash = any(
            sum(1 for c in cols if find(c) in (ra, rb)) > 1
            for cols in digit_cols
        )
        if not clash:
            union(a, b)

    groups: dict[int, list[int]] = {}
    for c in range(n):
        groups.setdefault(find(c), []).append(c)
    ordered = [groups[k] for k in sorted(groups)]

    out_rows: list[list[str]] = []
    for r in rows:
        out: list[str] = []
        for members in ordered:
            parts = [_clean(r[c]) for c in members if _clean(r[c])]
            cell = ""
            for p in parts:
                if not cell:
                    cell = p
                elif _CURRENCY.match(cell) or p in (")", "%", ")%"):
                    cell = cell + p
                else:
                    cell = cell + " " + p
            out.append(cell)
        out_rows.append(out)

    keep = [i for i in range(len(ordered)) if not drop_empty or any(row[i] for row in out_rows)]
    out_rows = [[row[i] for i in keep] for row in out_rows]
    out_rows = [row for row in out_rows if any(row)]

    xranges: list[tuple[float, float] | None] = []
    if cell_bboxes is not None:
        for i in keep:
            xs0, xs1 = [], []
            for brow in cell_bboxes:
                for c in ordered[i]:
                    if c < len(brow) and brow[c] is not None:
                        xs0.append(brow[c][0])      # type: ignore[index]
                        xs1.append(brow[c][2])      # type: ignore[index]
            xranges.append((min(xs0), max(xs1)) if xs0 else None)
    n_num = sum(1 for row in out_rows for cell in row if is_numeric(cell))
    return Grid(rows=out_rows, col_xranges=xranges, n_numeric_cells=n_num)


def drop_empty_columns(grid: Grid, header: Sequence[str] | None) -> tuple[Grid, list[str] | None]:
    """Remove columns that are empty in every row and in the header."""
    n = grid.n_cols
    keep = [i for i in range(n)
            if any(row[i] for row in grid.rows) or (header is not None and i < len(header) and header[i])]
    rows = [[row[i] for i in keep] for row in grid.rows]
    xr = [grid.col_xranges[i] for i in keep] if grid.col_xranges else []
    new_header = [header[i] for i in keep] if header is not None else None
    return Grid(rows=rows, col_xranges=xr, n_numeric_cells=grid.n_numeric_cells), new_header


def needs_unit(rows: Sequence[Sequence[str]]) -> bool:
    """False for tables whose numbers are all percentages (or that have no
    numbers): a currency/scale caption does not apply to them."""
    return any(is_numeric(c) and not c.rstrip(") ").endswith("%") for row in rows for c in row)


_MONEY_LIKE = re.compile(r"[$€£¥]|\d,\d{3}|^\(\d")


def money_like(rows: Sequence[Sequence[str]]) -> bool:
    """Does the table hold amounts (a currency sign, a thousands separator or a
    parenthesised negative), as opposed to rates, years, counts of a few units?
    A unit caption found away from the table is only applied to such tables."""
    return any(is_numeric(c) and _MONEY_LIKE.search(c.strip()) for row in rows for c in row)


_CURRENCY_OR_THOUSANDS = re.compile(r"[$€£¥]|\d,\d{3}")


def clearly_money(rows: Sequence[Sequence[str]]) -> bool:
    """Stricter than `money_like`: a currency sign or a thousands separator.
    A parenthesised negative alone also occurs in tables of counts ("stores closed (2)"),
    so it is not enough to hand a table a unit that was stated somewhere earlier in the section."""
    return any(is_numeric(c) and _CURRENCY_OR_THOUSANDS.search(c.strip()) for row in rows for c in row)


def is_layout_grid(grid: Grid) -> bool:
    """A "table" that is page layout rather than data: no numeric cell and at
    most two columns with content (bullet + text, label + text)."""
    filled = sum(1 for i in range(grid.n_cols) if any(row[i] for row in grid.rows))
    return grid.n_numeric_cells == 0 and filled <= 2


def _escape(cell: str) -> str:
    return cell.replace("|", "\\|")


def to_markdown(rows: Sequence[Sequence[str]], header: Sequence[str] | None = None) -> str:
    """Markdown table.  Without a real header the header row is left empty:
    filing tables often carry their column heads outside the ruled area, and
    promoting a data row to "header" would mislabel it."""
    width = max(len(r) for r in rows) if rows else 0
    if header is not None:
        width = max(width, len(header))
    head = list(header) + [""] * (width - len(header)) if header is not None else [""] * width
    lines = ["| " + " | ".join(_escape(c) for c in head) + " |", "|" + "---|" * width]
    for r in rows:
        cells = list(r) + [""] * (width - len(r))
        lines.append("| " + " | ".join(_escape(c) for c in cells) + " |")
    return "\n".join(lines)
