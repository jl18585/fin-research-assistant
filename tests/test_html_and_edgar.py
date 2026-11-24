import json

import pytest

from app.ingest.edgar import EdgarClient, EdgarError
from app.ingest.html_parser import parse_html
from tests.fixtures_edgar import HTML


@pytest.fixture
def parsed(tmp_path):
    f = tmp_path / "acme.html"
    f.write_text(HTML, encoding="utf-8")
    return parse_html(f)


def test_sections_carry_the_part_because_item_numbers_repeat(parsed):
    sections = parsed.stats["sections"]
    assert "Part I, Item 1. FINANCIAL STATEMENTS" in sections
    assert "Part II, Item 1. LEGAL PROCEEDINGS" in sections
    legal = [b for b in parsed.blocks if "legal proceedings, see Note 12" in b.text][0]
    assert legal.section == "Part II, Item 1. LEGAL PROCEEDINGS" and legal.page is None


def test_table_of_contents_rows_do_not_start_sections(parsed):
    first_item = next(i for i, b in enumerate(parsed.blocks) if b.section.startswith("Part I, Item 1"))
    assert all(not b.section.startswith("Item") for b in parsed.blocks[:first_item])


def test_statement_table_is_one_block_with_merged_cells_and_unit(parsed):
    tables = [b for b in parsed.blocks if b.type == "table" and "Net revenue" in b.text]
    assert len(tables) == 1                                  # (the contents table is a table too)
    t = tables[0]
    assert "| Net revenue | $5,353 | $5,887 |" in t.text
    assert "| Cost of sales | 2,689 | 2,883 |" in t.text
    assert "| Operating income (loss) | $(145) | $951 |" in t.text
    assert "| Accumulated depreciation | (1,593) | (1,507) |" in t.text     # no "(1,593 )"
    assert "April 1, 2023" in t.text and "March 26, 2022" in t.text
    assert t.meta["unit"] == "millions" and t.meta["unit_source"] == "table"
    assert t.section == "Part I, Item 1. FINANCIAL STATEMENTS"


def test_layout_tables_become_prose_and_furniture_is_dropped(parsed):
    texts = [b.text for b in parsed.blocks if b.type == "text"]
    assert any("lower processor shipments;" in t for t in texts)
    assert parsed.stats["layout_tables_as_text"] >= 2
    assert "4" not in texts and "Table of Contents" not in texts
    assert not any("0001234567" in t for t in texts), "hidden XBRL header leaked into the text"
    para = [t for t in texts if t.startswith("Net revenue for the three months")][0]
    assert para.endswith("lower Client segment revenue.") and "a decrease of 9%." in para


# ----------------------------------------------------------------------- EDGAR

SUBMISSIONS = {"filings": {"recent": {
    "form": ["8-K", "10-Q", "10-K", "10-Q"],
    "reportDate": ["2023-05-02", "2023-04-01", "2022-12-31", "2022-09-24"],
    "filingDate": ["2023-05-02", "2023-05-03", "2023-02-27", "2022-11-02"],
    "accessionNumber": ["0000002488-23-000070", "0000002488-23-000076", "0000002488-23-000047", "0000002488-22-000170"],
    "primaryDocument": ["a8k.htm", "amd-20230401.htm", "amd-20221231.htm", "amd-20220924.htm"],
}}}


OLDER_PAGE = {"form": ["10-K", "424B2"], "reportDate": ["2020-12-26", ""], "filingDate": ["2021-01-29", "2020-06-01"],
              "accessionNumber": ["0000002488-21-000014", "0000002488-20-000099"],
              "primaryDocument": ["amd-20201226.htm", "p.htm"]}
ASSETS = {"units": {"USD": [
    {"end": "2023-04-01", "val": 67634000000, "accn": "0000002488-23-000076", "fy": 2023, "fp": "Q1", "form": "10-Q", "filed": "2023-05-03"},
    {"end": "2022-12-31", "val": 67580000000, "accn": "0000002488-23-000076", "fy": 2023, "fp": "Q1", "form": "10-Q", "filed": "2023-05-03"},
    {"end": "2022-12-31", "val": 67580000000, "accn": "0000002488-23-000047", "fy": 2022, "fp": "FY", "form": "10-K", "filed": "2023-02-27"},
]}}


def _client(now=None, paged=False):
    calls, sleeps = [], []
    clock = iter(now or [float(i) for i in range(40)])
    subs = json.loads(json.dumps(SUBMISSIONS))
    subs.update({"name": "ADVANCED MICRO DEVICES INC", "tickers": ["AMD"], "fiscalYearEnd": "1231"})
    if paged:
        subs["filings"]["files"] = [{"name": "CIK0000002488-submissions-001.json"}]

    def fetch(url, headers):
        calls.append((url, headers))
        if "submissions-001" in url:
            return json.dumps(OLDER_PAGE).encode()
        if "submissions" in url:
            return json.dumps(subs).encode()
        if "companyconcept" in url:
            if url.endswith("/Assets.json"):
                return json.dumps(ASSETS).encode()
            raise EdgarError(f"HTTP 404 for {url}")
        return b"<html>filing</html>"
    c = EdgarClient("Test User test@example.edu", fetch=fetch, sleep=sleeps.append, clock=lambda: next(clock))
    return c, calls, sleeps


def test_list_filings_reads_older_pages_and_sorts_newest_first():
    c, calls, _ = _client(paged=True)
    refs = c.list_filings(2488, ("10-K", "10-Q"))
    assert [r.report_date for r in refs] == ["2023-04-01", "2022-12-31", "2022-09-24", "2020-12-26"]
    assert refs[-1].primary_document == "amd-20201226.htm"
    assert any("submissions-001" in u for u, _ in calls)


def test_company_and_concept_lookups():
    c, _, _ = _client()
    assert c.company(2488)["tickers"] == ["AMD"]
    assert c.concept(2488, "Assets")["units"]["USD"][0]["fp"] == "Q1"
    assert c.concept(2488, "NoSuchConcept") is None


def test_find_and_download_a_filing_with_identity_and_spacing():
    c, calls, sleeps = _client(now=[0.0, 0.0, 0.1, 0.1, 5.0, 5.0])
    ref = c.find_filing(2488, "10-Q", "2023-04-01")
    assert ref.url == "https://www.sec.gov/Archives/edgar/data/2488/000000248823000076/amd-20230401.htm"
    assert c.download(ref) == b"<html>filing</html>"
    assert calls[0][0] == "https://data.sec.gov/submissions/CIK0000002488.json"
    assert all(h["User-Agent"] == "Test User test@example.edu" for _, h in calls)
    assert sleeps and abs(sleeps[0] - 0.15) < 1e-9          # second request came 0.1 s after the first


def test_unknown_period_lists_what_exists():
    c, _, _ = _client()
    with pytest.raises(EdgarError) as e:
        c.find_filing(2488, "10-Q", "2023-07-01")
    assert "2023-04-01" in str(e.value)


def test_identity_is_required(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    with pytest.raises(EdgarError):
        EdgarClient()


def test_annual_fiscal_year_label_follows_the_period_end():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from build_corpus import annual_fiscal_year
    assert annual_fiscal_year("2022-12-31") == 2022
    assert annual_fiscal_year("2023-01-01") == 2022          # Johnson & Johnson fiscal 2022
    assert annual_fiscal_year("2021-01-03") == 2020
    assert annual_fiscal_year("2021-01-30") == 2021          # Best Buy fiscal 2021
    assert annual_fiscal_year("2022-12-02") == 2022          # Adobe


def test_words_split_across_inline_tags_are_rejoined_and_blocks_still_separate(parsed):
    assert "Part II, Item 2. UNREGISTERED SALES OF EQUITY SECURITIES" in parsed.stats["sections"]
    text = [b.text for b in parsed.blocks if b.text.startswith("We repurchased")][0]
    assert text == "We repurchased 1.2 million shares. No shares were sold."
    # cells and block children are still separate words
    assert any("Item 1. Financial Statements 4" in b.text or "| Item 1. | Financial Statements | 4 |" in b.text
               for b in parsed.blocks)
