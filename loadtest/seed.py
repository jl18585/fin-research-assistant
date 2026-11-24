"""Put real filings into a running service through its API (standard library only).

    python loadtest/seed.py --base http://127.0.0.1:8000 --key local-dev-key --manifest corpus/v1.json \
        --raw /path/to/corpus-raw-checkout --tickers PEP VZ AMD [--out seed.json]

Reads the filings of the named companies from a checkout of the `corpus-raw` branch (gzip copies of
the EDGAR documents), uploads each with the manifest's metadata, and waits until every ingest job
has ended.  This is the same path a user's upload takes.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.e2e_http import Client    # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default="local-dev-key")
    ap.add_argument("--manifest", default="corpus/v1.json")
    ap.add_argument("--raw", required=True)
    ap.add_argument("--tickers", nargs="+", required=True)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out")
    ap.add_argument("--timeout", type=float, default=1500.0)
    args = ap.parse_args()
    docs = [d for d in json.loads(Path(args.manifest).read_text())["documents"] if d["ticker"] in args.tickers]
    docs = docs[:args.limit] if args.limit else docs
    c = Client(args.base, args.key)
    t0, pending, rows = time.time(), {}, []
    for d in docs:
        content = gzip.decompress((Path(args.raw) / "edgar" / f"{d['doc_key']}.html.gz").read_bytes())
        fields = {"company": d["company"], "ticker": d["ticker"], "form_type": d["form_type"],
                  "fiscal_year": str(d["fiscal_year"]), "fiscal_period": d["fiscal_period"],
                  "report_date": d.get("report_date") or "", "doc_key": d["doc_key"],
                  "source_url": d.get("source_url") or "", "aliases": ",".join(d.get("aliases") or [])}
        status, body = c.upload(content, {k: v for k, v in fields.items() if v}, filename=d["doc_key"] + ".html",
                                idempotency_key="seed-" + d["doc_key"])
        if status != 202:
            print(f"upload of {d['doc_key']} refused: {status} {body}", file=sys.stderr)
            return 1
        pending[body["job_id"]] = {"doc_key": d["doc_key"], "bytes": len(content), "created": body["created"],
                                   "uploaded_at": round(time.time() - t0, 1)}
    deadline = time.time() + args.timeout
    while pending and time.time() < deadline:
        for job_id in list(pending):
            _, job, _ = c.call("GET", f"/v1/jobs/{job_id}")
            if job.get("status") in ("succeeded", "failed"):
                rows.append({**pending.pop(job_id), "job_id": job_id, "status": job["status"], "attempts": job.get("attempts"),
                             "error": job.get("error"), "done_at": round(time.time() - t0, 1)})
        time.sleep(1)
    report = {"documents": len(docs), "succeeded": sum(1 for r in rows if r["status"] == "succeeded"),
              "failed": sum(1 for r in rows if r["status"] == "failed"), "not_finished": len(pending),
              "megabytes": round(sum(r["bytes"] for r in rows) / 1e6, 1), "seconds": round(time.time() - t0, 1), "jobs": rows}
    text = json.dumps(report, indent=1)
    print(json.dumps({k: v for k, v in report.items() if k != "jobs"}))
    if args.out:
        Path(args.out).write_text(text + "\n")
    return 0 if report["succeeded"] == len(docs) else 1


if __name__ == "__main__":
    sys.exit(main())
