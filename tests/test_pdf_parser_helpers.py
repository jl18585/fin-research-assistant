"""Layout helpers of the PDF parser, on hand-built lines (no PDF needed)."""

import pytest

from app.ingest.pdf_parser import Line, Word, _column_heads, _group_lines, item_heading
from app.ingest.tables import Grid


@pytest.mark.parametrize("line,expected", [
    ("ITEM 1A. RISK FACTORS", "Item 1A. RISK FACTORS"),
    ("Item 7. Management’s Discussion and Analysis", "Item 7. Management’s Discussion and Analysis"),
    ("ITEM 6. [RESERVED]", "Item 6. [RESERVED]"),
    ("Item 8.", "Item 8"),
    ("ITEMS 10, 11, 12 and 13. DIRECTORS AND EXECUTIVE OFFICERS", "Items 10, 11, 12 and 13. DIRECTORS AND EXECUTIVE OFFICERS"),
])
def test_item_headings(line, expected):
    assert item_heading(line) == expected


@pytest.mark.parametrize("line", [
    "Item 1A. Risk Factors 22",                                  # table-of-contents entry
    "Item 7 of this Annual Report describes our results.",       # prose
    "item 8 below for more detail",
    "Items of other comprehensive income are shown net of tax",
    "The following item is excluded",
])
def test_not_item_headings(line):
    assert item_heading(line) is None


def _line(y, *segments):
    """segments: (x0, x1, text) - each becomes one word."""
    return Line([Word(t, x0, x1, y, y + 8) for x0, x1, t in segments])


def test_group_lines_orders_words_and_splits_rows():
    words = [
        {"text": "2021", "x0": 300, "x1": 320, "top": 10.2, "bottom": 18},
        {"text": "Revenue", "x0": 20, "x1": 60, "top": 30, "bottom": 38},
        {"text": "2022", "x0": 200, "x1": 220, "top": 10, "bottom": 18},
    ]
    lines = _group_lines(words)
    assert [l.text for l in lines] == ["2022 2021", "Revenue"]


def test_column_heads_are_placed_over_columns_and_stacked():
    grid = Grid(rows=[["Cash", "$4,835", "$2,535"]], col_xranges=[(20, 180), (190, 260), (290, 360)])
    lines = [
        _line(0, (40, 160, "Consolidated"), (165, 250, "Balance"), (252, 300, "Sheets")),   # a centred title
        _line(10, (200, 255, "December 31,"), (300, 355, "December 25,")),
        _line(20, (215, 240, "2022"), (315, 340, "2021")),
    ]
    header, rest = _column_heads(lines, grid)
    assert header == ["", "December 31, 2022", "December 25, 2021"]
    assert [l.text for l in rest] == ["Consolidated Balance Sheets"]


def test_column_heads_use_empty_columns_only_as_a_fallback():
    # "Level 1" sits over a column that has no values in this table
    grid = Grid(rows=[["Notes", "$412", "", "$485"]],
                col_xranges=[(20, 180), (190, 250), (260, 320), (330, 390)])
    lines = [_line(0, (200, 240, "Amount"), (270, 310, "Level 1"), (340, 380, "Level 2"))]
    header, rest = _column_heads(lines, grid)
    assert header == ["", "Amount", "Level 1", "Level 2"] and rest == []


def test_no_header_when_nothing_sits_over_a_data_column():
    grid = Grid(rows=[["Cash", "1", "2"]], col_xranges=[(20, 180), (190, 260), (290, 360)])
    lines = [_line(0, (20, 150, "Accounts receivable consisted of the following:"))]
    header, rest = _column_heads(lines, grid)
    assert header is None and rest == lines
