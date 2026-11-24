"""Download filings from SEC EDGAR.

EDGAR requires every request to identify the requester in the User-Agent
header and limits clients to 10 requests per second.  The identity comes from
the environment variable SEC_USER_AGENT (name and contact email); it is never
written to the repository or to result files.  Requests are spaced 0.25 s apart.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SUBMISSIONS_PAGE_URL = "https://data.sec.gov/submissions/{name}"
CONCEPT_URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/{taxonomy}/{concept}.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{document}"
MIN_INTERVAL = 0.25


class EdgarError(RuntimeError):
    pass


@dataclass(frozen=True)
class FilingRef:
    cik: int
    form: str
    report_date: str
    filing_date: str
    accession: str               # with dashes, as EDGAR prints it
    primary_document: str

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(cik=self.cik, accession=self.accession.replace("-", ""),
                                  document=self.primary_document)


Fetch = Callable[[str, dict[str, str]], bytes]


def _http_get(url: str, headers: dict[str, str]) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:        # noqa: S310 - fixed https hosts
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise EdgarError(f"HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise EdgarError(f"cannot reach {url}: {exc.reason}") from exc


class EdgarClient:
    def __init__(self, user_agent: str | None = None, fetch: Fetch = _http_get,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        ua = user_agent if user_agent is not None else os.environ.get("SEC_USER_AGENT", "")
        if "@" not in ua:
            raise EdgarError("SEC_USER_AGENT must be set to a name and contact email (EDGAR fair-access rule)")
        self._headers = {"User-Agent": ua, "Accept-Encoding": "identity"}
        self._fetch, self._sleep, self._clock = fetch, sleep, clock
        self._last = float("-inf")

    def get(self, url: str) -> bytes:
        wait = MIN_INTERVAL - (self._clock() - self._last)
        if wait > 0:
            self._sleep(wait)
        self._last = self._clock()
        return self._fetch(url, self._headers)

    def company(self, cik: int) -> dict[str, Any]:
        """Name and tickers EDGAR has on record for a CIK (to check a hand-entered CIK)."""
        data: dict[str, Any] = json.loads(self.get(SUBMISSIONS_URL.format(cik=cik)))
        return {"cik": cik, "name": data.get("name"), "tickers": data.get("tickers", []),
                "fiscal_year_end": data.get("fiscalYearEnd")}

    def list_filings(self, cik: int, forms: tuple[str, ...]) -> list[FilingRef]:
        """Every filing of the given form types, newest first.  EDGAR returns
        the most recent ~1000 filings inline and older ones in extra pages; a
        company that files many prospectuses needs the pages to reach its
        annual reports of a few years ago."""
        data: dict[str, Any] = json.loads(self.get(SUBMISSIONS_URL.format(cik=cik)))
        pages = [data["filings"]["recent"]]
        for extra in data["filings"].get("files", []):
            pages.append(json.loads(self.get(SUBMISSIONS_PAGE_URL.format(name=extra["name"]))))
        out: list[FilingRef] = []
        for page in pages:
            for i, f in enumerate(page["form"]):
                if f in forms and page["primaryDocument"][i]:
                    out.append(FilingRef(cik, f, page["reportDate"][i], page["filingDate"][i],
                                         page["accessionNumber"][i], page["primaryDocument"][i]))
        out.sort(key=lambda r: (r.report_date, r.filing_date), reverse=True)
        return out

    def find_filing(self, cik: int, form: str, report_date: str) -> FilingRef:
        """The filing of type `form` whose period of report is `report_date` (YYYY-MM-DD)."""
        filings = self.list_filings(cik, (form,))
        for ref in filings:
            if ref.report_date == report_date:
                return ref
        raise EdgarError(f"no {form} with report date {report_date} for CIK {cik}; "
                         f"recent {form} report dates: {[r.report_date for r in filings[:12]]}")

    def concept(self, cik: int, concept: str, taxonomy: str = "us-gaap") -> dict[str, Any] | None:
        """All reported values of one XBRL concept for a company, or None if
        the company never reported it."""
        try:
            return json.loads(self.get(CONCEPT_URL.format(cik=cik, taxonomy=taxonomy, concept=concept)))
        except EdgarError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise

    def download(self, ref: FilingRef) -> bytes:
        return self.get(ref.url)
