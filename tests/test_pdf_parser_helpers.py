"""Layout helpers of the PDF parser, on hand-built lines (no PDF needed)."""

import pytest

from app.ingest.pdf_parser import Line, Word, _column_heads, _group_lines, _join_stacked, _merge_striped, item_heading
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


# ---------------------------------------------------------------- table regions

class _Row:
    def __init__(self, cells):
        self.cells = cells


class _Cand:
    """Stand-in for a pdfplumber Table: bbox, rows[].cells, extract()."""

    def __init__(self, top, rows, edges=(20, 200, 260, 320)):
        self._rows = rows
        h = 10
        self.bbox = (edges[0], top, edges[-1], top + h * len(rows))
        self.rows = [_Row([(edges[n], top + h * i, edges[n + 1], top + h * (i + 1)) for n in range(len(edges) - 1)])
                     for i in range(len(rows))]

    def extract(self):
        return self._rows


def test_stacked_blocks_of_one_table_are_joined():
    upper = _Cand(100, [["Commercial", "$9,560", "$7,527"], ["Government", "7,681", "8,553"],
                        ["Total", "17,241", "16,080"]])
    lower = _Cand(135, [["Revenue recognized at a point in time", "50%", "45%"],
                        ["Revenue from the U.S. government", "33%", "40%"],
                        ["Revenue on fixed-price contracts", "88%", "86%"]])      # gap 5, nothing between
    joined = _merge_striped(None, [upper, lower], lines=[])
    assert len(joined) == 1
    bbox, raw, _ = joined[0]
    assert [r[0] for r in raw][2:4] == ["Total", "Revenue recognized at a point in time"]
    assert bbox[1] == 100 and bbox[3] == 165


def test_tables_with_text_between_or_other_columns_stay_separate():
    upper = ((20, 100, 320, 120), [["a", "1", "2"], ["b", "3", "4"]],
             [[(20, 100, 200, 110), (200, 100, 260, 110), (260, 100, 320, 110)]] * 2)
    lower = ((20, 126, 320, 146), [["c", "5", "6"], ["d", "7", "8"]],
             [[(20, 126, 200, 136), (200, 126, 260, 136), (260, 126, 320, 136)]] * 2)
    caption = _line(121, (20, 150, "Year ended December 31:"))
    caption.words[0].bottom = 125
    assert len(_join_stacked([upper, lower], [caption])) == 2
    assert len(_join_stacked([upper, lower], [])) == 1
    other_cols = (lower[0], lower[1], [[(20, 126, 180, 136), (180, 126, 250, 136), (250, 126, 320, 136)]] * 2)
    assert len(_join_stacked([upper, other_cols], [])) == 2
    far = ((20, 160, 320, 180), lower[1], [[(20, 160, 200, 170), (200, 160, 260, 170), (260, 160, 320, 170)]] * 2)
    assert len(_join_stacked([upper, far], [])) == 2


def test_striped_rows_are_merged_and_a_sentence_above_is_not_absorbed():
    # shaded rows at y=100 and y=120; unshaded rows at 110 and 130; a sentence at 88
    stripes = [_Cand(100, [["Money market funds", "3,017", "3,017"]]),
               _Cand(120, [["U.S. Treasury securities", "471", "466"]])]
    for c in stripes:
        c.bbox = (20, c.bbox[1], 320, c.bbox[1] + 10)
    lines = [
        _line(88, (20, 300, "The maturities as of December 31, 2022 were as follows:")),
        _line(101, (22, 120, "Money market funds"), (230, 255, "3,017"), (290, 315, "3,017")),
        _line(111, (22, 100, "Commercial paper"), (235, 255, "669"), (295, 315, "665")),
        _line(121, (22, 140, "U.S. Treasury securities"), (235, 255, "471"), (295, 315, "466")),
        _line(131, (22, 60, "Total"), (225, 255, "$4,157"), (285, 315, "$4,148")),
    ]
    merged = _merge_striped(None, stripes, lines)
    assert len(merged) == 1
    labels = [r[0] for r in merged[0][1]]
    assert labels == ["Money market funds", "Commercial paper", "U.S. Treasury securities", "Total"]
