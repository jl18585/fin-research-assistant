"""Shared fixtures.

The chunks below are SYNTHETIC: two fictional companies written to look like
10-K excerpts.  They exercise the validator's logic; they are not real filing
data and say nothing about behaviour on the real corpus.
"""

import pytest

from app.validation.schema import ChunkRecord

CHUNKS = {
    "c1": ChunkRecord(
        chunk_id="c1", chunk_type="table", ticker="ACME", company="Acme Corp", fiscal_year=2022, fiscal_period="FY",
        form_type="10-K", report_date="2022-12-31",
        text=(
            "CONSOLIDATED STATEMENTS OF OPERATIONS (In millions, except per share amounts)\n"
            "| | 2022 | 2021 | 2020 |\n|---|---|---|---|\n"
            "| Revenue | 12,500 | 11,600 | 10,000 |\n"
            "| Cost of revenue | 7,500 | 7,100 | 6,300 |\n"
            "| Net income | 1,250 | 1,044 | 800 |\n"
            "| Diluted earnings per share | 6.11 | 5.02 | 3.80 |"
        ),
    ),
    "c2": ChunkRecord(
        chunk_id="c2", ticker="ACME", company="Acme Corp", fiscal_year=2022, fiscal_period="FY",
        form_type="10-K", report_date="2022-12-31",
        text=(
            "Revenue increased 7.8% to $12.5 billion in fiscal 2022, driven primarily by higher "
            "subscription volume in North America. Operating margin was 18.4%, compared with "
            "17.9% in the prior year."
        ),
    ),
    "c3": ChunkRecord(
        chunk_id="c3", ticker="ACME", company="Acme Corp", fiscal_year=2022, fiscal_period="FY",
        form_type="10-K", report_date="2022-12-31",
        text=(
            "We depend on a limited number of suppliers for key components. A disruption at any "
            "of these suppliers could materially harm our business, results of operations and "
            "financial condition."
        ),
    ),
    "c4": ChunkRecord(
        chunk_id="c4", ticker="GLBX", company="Globex Inc", fiscal_year=2022, fiscal_period="FY",
        form_type="10-K", report_date="2022-12-31",
        text=(
            "Globex employed approximately 4,200 full-time employees as of December 31, 2022. "
            "Total revenue was $3.1 billion, of which international markets contributed 35%."
        ),
    ),
}


@pytest.fixture
def lookup():
    return CHUNKS.get


@pytest.fixture
def chunks():
    return CHUNKS
