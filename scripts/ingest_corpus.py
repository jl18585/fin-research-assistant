"""Ingest every document of a corpus manifest.

    python scripts/ingest_corpus.py --manifest corpus/v0.json --raw data/raw [--report out.json]

Exit code 1 if any document fails.  Running it twice is safe: files already
stored are skipped.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.client import connect          # noqa: E402
from app.db.migrate import migrate          # noqa: E402
from app.ingest.pipeline import DocMeta, ingest_document   # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--raw", required=True)
    ap.add_argument("--report")
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    db = connect()
    mig = migrate(db)
    results = []
    for doc in manifest["documents"]:
        meta = DocMeta(
            doc_key=doc["doc_key"], company=doc["company"], ticker=doc["ticker"],
            form_type=doc["form_type"], fiscal_year=doc["fiscal_year"], fiscal_period=doc["fiscal_period"],
            report_date=doc.get("report_date"), source_format=doc["source_format"],
            source_url=doc.get("source_url"), aliases=tuple(doc.get("aliases", ())),
            match_ticker=doc.get("match_ticker", True))
        path = Path(args.raw) / f"{doc['doc_key']}.{doc['source_format']}"
        if not path.exists():
            results.append({"doc_key": doc["doc_key"], "status": "missing", "required": doc.get("required", True),
                            "error": "raw file was not fetched", "n_chunks": 0, "seconds": 0.0, "stats": {}})
            print(f"{'missing':18s} {doc['doc_key']:28s} (raw file was not fetched)")
            continue
        sidecar = Path(str(path) + ".source.json")
        if sidecar.exists():
            from dataclasses import replace
            meta = replace(meta, source_url=json.loads(sidecar.read_text(encoding="utf-8"))["url"])
        res = ingest_document(db, path, meta)
        results.append(asdict(res))
        print(f"{res.status:18s} {res.doc_key:28s} chunks={res.n_chunks:5d} {res.seconds:6.1f}s"
              + (f"  ERROR {res.error}" if res.error else ""))
    counts = db.query("SELECT (SELECT count(*) FROM documents) AS documents, "
                      "(SELECT count(*) FROM documents WHERE status = 'ready') AS ready, "
                      "(SELECT count(*) FROM documents WHERE status = 'failed') AS failed, "
                      "(SELECT count(*) FROM chunks) AS chunks")[0]
    print("totals:", counts)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(
            {"corpus_version": manifest["corpus_version"], "db_backend": db.backend, "migrations": mig,
             "results": results, "totals": counts}, indent=2, default=str), encoding="utf-8")
    db.close()
    bad = [r for r in results if r["status"] == "failed" or (r["status"] == "missing" and r.get("required", True))]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
