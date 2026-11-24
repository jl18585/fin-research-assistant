"""Build a corpus manifest from SEC EDGAR.

For every company in the companies file: check the CIK, pick the most recent
annual and quarterly reports up to the configured period-end dates, download
each filing's primary HTML document, and record where it came from, its
sha256, and the fiscal year / period EDGAR's XBRL data assigns to it.

    python scripts/build_corpus.py --companies corpus/companies_v1.json --out <dir> --version v1.0

Writes <dir>/manifest.json, <dir>/build_report.json, <dir>/edgar/<doc_key>.html.gz and
<dir>/xbrl/<TICKER>_<concept>.json.gz.  Needs SEC_USER_AGENT.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ingest.edgar import EdgarClient, EdgarError, FilingRef    # noqa: E402


def fiscal_labels(assets: dict[str, Any] | None) -> dict[str, tuple[int | None, str | None]]:
    """accession number -> (fiscal year, fiscal period) as EDGAR's XBRL API reports them."""
    out: dict[str, tuple[int | None, str | None]] = {}
    for unit_rows in (assets or {}).get("units", {}).values():
        for r in unit_rows:
            if r.get("accn") and r.get("fy") and r["accn"] not in out:
                out[r["accn"]] = (r.get("fy"), r.get("fp"))
    return out


def annual_fiscal_year(period_end: str) -> int:
    """Fiscal-year label of an annual report from its period end: the calendar
    year the period ends in, except that a year ending in the first week of
    January belongs to the year before (52/53-week calendars: Johnson &
    Johnson's fiscal 2022 ended 2023-01-01).  A retailer's year ending in late
    January keeps the year it ends in (Best Buy's fiscal 2023 ended 2023-01-28).
    EDGAR's own label is not used for annual reports: for Best Buy it says 2020
    for the year ended 2021-01-30 but 2022 and 2023 for the next two."""
    year, month, day = (int(x) for x in period_end.split("-"))
    return year - 1 if (month == 1 and day <= 7) else year


def pick(filings: list[FilingRef], form: str, n: int, cutoff: str) -> list[FilingRef]:
    """The n newest filings of `form` whose period ended on or before `cutoff`."""
    seen: set[str] = set()
    out = []
    for f in filings:                                  # newest first
        if f.form != form or not f.report_date or f.report_date > cutoff or f.report_date in seen:
            continue
        seen.add(f.report_date)
        out.append(f)
        if len(out) == n:
            break
    return out


def build(client: EdgarClient, spec: dict[str, Any], out: Path, version: str) -> tuple[dict[str, Any], dict[str, Any]]:
    sel = spec["selection"]
    (out / "edgar").mkdir(parents=True, exist_ok=True)
    (out / "xbrl").mkdir(parents=True, exist_ok=True)
    documents: list[dict[str, Any]] = []
    report: dict[str, Any] = {"companies": [], "errors": []}
    for co in spec["companies"]:
        entry: dict[str, Any] = {"ticker": co["ticker"], "cik": co["cik"]}
        try:
            info = client.company(co["cik"])
            entry.update({"edgar_name": info["name"], "edgar_tickers": info["tickers"],
                          "fiscal_year_end": info["fiscal_year_end"]})
            if co["ticker"] not in info["tickers"]:
                raise EdgarError(f"CIK {co['cik']} belongs to {info['name']} {info['tickers']}, not {co['ticker']}")
            filings = client.list_filings(co["cik"], ("10-K", "10-Q"))
            labels = fiscal_labels(client.concept(co["cik"], "Assets"))
            chosen = (pick(filings, "10-K", sel["n_10k"], sel["tenk_period_end_on_or_before"])
                      + pick(filings, "10-Q", sel["n_10q"], sel["tenq_period_end_on_or_before"]))
            entry["filings"] = []
            for ref in chosen:
                fy, fp = labels.get(ref.accession, (None, None))
                labelled = fy is not None and fp is not None
                if not labelled:                          # fall back to the calendar year of the period end
                    fy, fp = int(ref.report_date[:4]), ("FY" if ref.form == "10-K" else "Q?")
                xbrl_fy = fy
                if ref.form == "10-K":
                    fp = "FY"
                    fy = annual_fiscal_year(ref.report_date)
                doc_key = (f"{co['prefix']}_{fy}_10K" if ref.form == "10-K"
                           else f"{co['prefix']}_{fy}{fp}_10Q")
                data = client.download(ref)
                digest = hashlib.sha256(data).hexdigest()
                with gzip.open(out / "edgar" / f"{doc_key}.html.gz", "wb", compresslevel=9) as f:
                    f.write(data)
                documents.append({
                    "doc_key": doc_key, "company": co["name"], "ticker": co["ticker"], "aliases": co["aliases"],
                    "match_ticker": co["match_ticker"], "cik": co["cik"], "form_type": ref.form,
                    "fiscal_year": fy, "fiscal_period": fp, "report_date": ref.report_date,
                    "filing_date": ref.filing_date, "accession": ref.accession, "source_format": "html",
                    "source": "edgar", "source_url": ref.url, "sha256": digest, "bytes": len(data),
                    "fiscal_labels_from_xbrl": labelled, "xbrl_fiscal_year": xbrl_fy if labelled else None,
                })
                entry["filings"].append({"doc_key": doc_key, "form": ref.form, "report_date": ref.report_date,
                                         "fy": fy, "fp": fp, "labelled": labelled, "bytes": len(data)})
                print(f"ok  {doc_key:28s} {ref.form:5s} period {ref.report_date} filed {ref.filing_date} "
                      f"{len(data):>10,} bytes  labelled={labelled}"
                      + (f"  NOTE xbrl says fy={xbrl_fy}" if labelled and xbrl_fy != fy else ""), flush=True)
            entry["xbrl_concepts"] = {}
            for concept in spec.get("xbrl_concepts", []):
                data_c = client.concept(co["cik"], concept)
                entry["xbrl_concepts"][concept] = (
                    None if data_c is None else sum(len(v) for v in data_c.get("units", {}).values()))
                if data_c is not None:
                    with gzip.open(out / "xbrl" / f"{co['ticker']}_{concept}.json.gz", "wt", encoding="utf-8") as f:
                        json.dump(data_c, f)
        except EdgarError as exc:
            entry["error"] = str(exc)
            report["errors"].append(f"{co['ticker']}: {exc}")
            print(f"FAILED {co['ticker']}: {exc}", flush=True)
        report["companies"].append(entry)
    keys = [d["doc_key"] for d in documents]
    dupes = sorted({k for k in keys if keys.count(k) > 1})
    if dupes:
        report["errors"].append(f"duplicate doc keys: {dupes}")
    manifest = {
        "corpus_version": version,
        "note": "Built by scripts/build_corpus.py from SEC EDGAR: primary HTML documents of annual and quarterly "
                "reports. fiscal_year and fiscal_period are the labels EDGAR's XBRL API attaches to each filing.",
        "sources": {"edgar": {"site": "https://www.sec.gov/edgar"}},
        "selection": sel, "documents": documents,
    }
    report["n_documents"] = len(documents)
    report["bytes"] = sum(d["bytes"] for d in documents)
    return manifest, report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--companies", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--version", required=True)
    args = ap.parse_args()
    spec = json.loads(Path(args.companies).read_text(encoding="utf-8"))
    out = Path(args.out)
    manifest, report = build(EdgarClient(), spec, out, args.version)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (out / "build_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(f"{report['n_documents']} documents, {report['bytes']:,} bytes, {len(report['errors'])} errors")
    for e in report["errors"]:
        print("ERROR", e)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
