"""Load XBRL facts (SEC company-concept files) for the filings in the corpus.

A company-concept file lists every value a company ever tagged with one concept,
each with the accession number of the filing that reported it.  A value is kept
when that filing is in the corpus, and is linked to it.  The fiscal year / period
fields of the API describe the filing, not the value's own period, so they are
not stored; `period_start` / `period_end` say what the value covers.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Iterator

from app.db.client import Database

COLUMNS = ["document_id", "ticker", "taxonomy", "concept", "unit", "period_start", "period_end", "value",
           "accession", "frame"]


def read_concept(path: Path) -> Iterator[dict[str, Any]]:
    """One dict per reported value: cik, taxonomy, concept, unit, start, end, val, accn, frame."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    for unit, rows in (data.get("units") or {}).items():
        for r in rows:
            if r.get("val") is None or not r.get("end") or not r.get("accn"):
                continue
            yield {"cik": int(data["cik"]), "taxonomy": data["taxonomy"], "concept": data["tag"], "unit": unit,
                   "start": r.get("start"), "end": r["end"], "val": r["val"], "accn": r["accn"],
                   "frame": r.get("frame")}


def load_facts(db: Database, xbrl_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Replace the facts of the corpus filings with what the files in `xbrl_dir` say.
    Returns counts; idempotent."""
    by_accession = {d["accession"]: d for d in manifest["documents"] if d.get("accession")}
    doc_ids = {r["doc_key"]: r["id"] for r in db.query("SELECT id, doc_key FROM documents WHERE status = 'ready'")}
    seen: set[tuple[Any, ...]] = set()
    rows: list[list[Any]] = []
    files = sorted(p for p in Path(xbrl_dir).iterdir() if p.name.endswith((".json", ".json.gz")))
    read = outside = 0
    for path in files:
        for fact in read_concept(path):
            read += 1
            doc = by_accession.get(fact["accn"])
            if doc is None or doc["doc_key"] not in doc_ids or int(doc.get("cik", fact["cik"])) != fact["cik"]:
                outside += 1
                continue
            key = (doc["doc_key"], fact["concept"], fact["unit"], fact["end"], fact["start"] or fact["end"])
            if key in seen:               # the API repeats a value once per calendar frame
                continue
            seen.add(key)
            rows.append([doc_ids[doc["doc_key"]], doc["ticker"], fact["taxonomy"], fact["concept"], fact["unit"],
                         fact["start"], fact["end"], fact["val"], fact["accn"], fact["frame"]])
    db.execute("DELETE FROM financial_facts WHERE document_id = ANY (%(ids)s::bigint[])",
               {"ids": sorted(doc_ids.values())})
    n = db.copy_rows("financial_facts", COLUMNS, rows)
    return {"files": len(files), "values_read": read, "values_outside_corpus": outside, "facts_loaded": n,
            "documents_with_facts": len({r[0] for r in rows}), "documents_in_corpus": len(by_accession)}
