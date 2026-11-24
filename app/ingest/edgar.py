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

    def find_filing(self, cik: int, form: str, report_date: str) -> FilingRef:
        """The filing of type `form` whose period of report is `report_date` (YYYY-MM-DD)."""
        data: dict[str, Any] = json.loads(self.get(SUBMISSIONS_URL.format(cik=cik)))
        recent = data["filings"]["recent"]
        seen: list[str] = []
        for i, f in enumerate(recent["form"]):
            if f != form:
                continue
            seen.append(recent["reportDate"][i])
            if recent["reportDate"][i] == report_date:
                return FilingRef(cik, f, report_date, recent["filingDate"][i], recent["accessionNumber"][i],
                                 recent["primaryDocument"][i])
        raise EdgarError(f"no {form} with report date {report_date} for CIK {cik}; "
                         f"recent {form} report dates: {seen[:12]}")

    def download(self, ref: FilingRef) -> bytes:
        return self.get(ref.url)
