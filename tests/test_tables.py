"""Table grid normalisation and unit captions.  Row patterns below are copied
from what pdfplumber returns for real 10-K tables (AMD, American Express,
Boeing FY2022), reduced to a few rows."""

from app.ingest.tables import (Grid, drop_empty_columns, find_unit, is_layout_grid, is_numeric, max_abs_value,
                               money_like, needs_unit, normalize_grid, to_markdown)


def test_currency_sign_and_spanning_numbers_share_a_column():
    raw = [
        ["ASSETS", "", None, "", "", None],
        ["Cash and cash equivalents", "$", "4,835", "", "$", "2,535"],
        ["Short-term investments", "1,020", None, "", "1,073", None],
        ["Total assets", "$", "67,580", "", "$", "12,419"],
    ]
    g = normalize_grid(raw)
    assert g.rows == [
        ["ASSETS", "", ""],
        ["Cash and cash equivalents", "$4,835", "$2,535"],
        ["Short-term investments", "1,020", "1,073"],
        ["Total assets", "$67,580", "$12,419"],
    ]
    assert g.n_numeric_cells == 6


def test_two_periods_never_collapse_into_one_column():
    # the 2022 value "spans" into the grid column where another row holds 2021
    raw = [
        ["Revenue", "100", None, "90"],
        ["Costs", "60", "55", None],
    ]
    g = normalize_grid(raw)
    for row in g.rows:
        for cell in row[1:]:
            assert " " not in cell, f"two numbers merged into one cell: {cell!r}"
    assert g.rows[0][0] == "Revenue" and "100" in g.rows[0] and "90" in g.rows[0]
    assert "60" in g.rows[1] and "55" in g.rows[1]


def test_percent_and_closing_paren_cells_attach_to_their_number():
    raw = [
        ["Total revenues", "$", "10,482", "25", "%"],
        ["Pretax income", "(1,104", ")", "(10", ")%"],
    ]
    g = normalize_grid(raw)
    assert g.rows == [["Total revenues", "$10,482", "25%"], ["Pretax income", "(1,104)", "(10)%"]]


def test_label_spanning_all_columns_does_not_merge_them():
    raw = [
        ["Current assets:", None, None, None],
        ["Inventories", "3,771", "", "1,955"],
    ]
    g = normalize_grid(raw)
    assert g.rows == [["Current assets:", "", ""], ["Inventories", "3,771", "1,955"]]


def test_label_with_digits_is_not_merged_into_values():
    raw = [["Common stock, par value $0.01; shares issued: 1,645 and 1,232", "16", "", "12"]]
    g = normalize_grid(raw)
    assert g.rows == [["Common stock, par value $0.01; shares issued: 1,645 and 1,232", "16", "12"]]


def test_empty_columns_are_kept_on_request_and_dropped_with_header():
    raw = [["Notes receivable, net", "$412", "", "$485", ""], ["Debt", "(57,921)", "", "(65,724)", ""]]
    g = normalize_grid(raw, drop_empty=False)
    assert g.n_cols == 5
    header = ["", "Carrying Amount", "Level 1", "Level 2", ""]
    g2, h2 = drop_empty_columns(g, header)
    assert h2 == ["", "Carrying Amount", "Level 1", "Level 2"]
    assert g2.rows[0] == ["Notes receivable, net", "$412", "", "$485"]


def test_currency_with_space_inside_one_cell():
    g = normalize_grid([["Total", "$ 289", "$ (289)", "$ —"], ["Xilinx", "—", "22,794", "1"]])
    assert g.rows[0] == ["Total", "$289", "$(289)", "$—"]


def test_find_unit_variants():
    assert find_unit("(In millions, except par value amounts)").scale == "millions"
    assert find_unit("December 31 (Millions, except share data) 2022 2021").scale == "millions"
    assert find_unit("(Dollars in thousands)").scale == "thousands"
    assert find_unit("Amounts in billions of dollars").scale == "billions"
    assert find_unit("$ in millions").scale == "millions"
    assert find_unit("Consolidated Balance Sheets") is None
    assert find_unit("We invested millions of hours in training.") is None


def test_find_unit_keeps_the_full_parenthesised_caption():
    u = find_unit("(Shares in millions)", last=True)
    assert u.caption == "(Shares in millions)"
    u = find_unit("(In millions)\nMore text (in thousands, except per share data)", last=True)
    assert u.scale == "thousands"
    assert find_unit("(In millions)\nMore text (in thousands)").scale == "millions"


def test_needs_unit_is_false_for_percentage_only_tables():
    assert not needs_unit([["Consumer", "0.9%", "1.2%"], ["Small Business", "0.7%", "(0.8)%"]])
    assert needs_unit([["Revenue", "$52,862", "25%"]])
    assert not needs_unit([["Union", "Represented"], ["IAM", "Expires 2024."]])


def test_is_numeric_and_max_abs_value():
    for ok in ["4,835", "$4,835", "(3,099)", "($8.30)", "25%", "(10)%", "1,552.8", "$(0.17)"]:
        assert is_numeric(ok), ok
    for bad in ["", "—", "Level 1", "2022, $5; 2021, $11", "(a)"]:
        assert not is_numeric(bad), bad
    assert max_abs_value([["Common", "1,012,261,159"], ["Issued", "(19,986,868)"]]) == 1012261159
    assert max_abs_value([["a", "b"]]) == 0


def test_markdown_has_empty_header_unless_given_and_escapes_pipes():
    md = to_markdown([["a|b", "1"], ["c", "2"]])
    assert md.splitlines()[0] == "|  |  |"
    assert md.splitlines()[1] == "|---|---|"
    assert "a\\|b" in md
    md = to_markdown([["Revenue", "1"]], header=["", "2022"])
    assert md.splitlines()[0] == "|  | 2022 |"


def test_money_like_separates_amounts_from_rates_years_and_small_counts():
    assert money_like([["Card Member Loans", "14", "$81"]])
    assert money_like([["Inventories", "3,771", "1,955"]])
    assert money_like([["Net loss", "(118)", "(88)"]])
    # AMD FY2022 p.83: valuation assumptions - no unit applies
    assert not money_like([["Expected volatility", "57.75%", "55.74%"], ["Expected term (in years)", "3.00", "2.48"]])
    assert not money_like([["2023", "5"], ["2024", "7"]])


def test_bullet_lists_drawn_as_tables_are_layout_not_data():
    # AMD FY2022 p.44: bullet in one cell, sentence in the other
    bullets = normalize_grid([["", "We announced the availability of the AMD Instinct ecosystem."],
                              ["", "We introduced the AMD Ryzen Embedded R2000 Series."]], drop_empty=False)
    assert is_layout_grid(bullets)
    assert not is_layout_grid(normalize_grid([["Union", "Represented", "Status"], ["IAM", "22%", "Expires 2024"]]))
    assert not is_layout_grid(normalize_grid([["Fiscal Year", "(In millions)"], ["2024", "750"]]))
    assert not is_layout_grid(Grid(rows=[["a", "b", "c"], ["d", "e", "f"]]))       # three text columns: keep
