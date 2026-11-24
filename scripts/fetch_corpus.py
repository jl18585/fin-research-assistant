"""Materialise the raw files of a corpus manifest and verify their sha256.

    python scripts/fetch_corpus.py --manifest corpus/v0.json --out data/raw \
        [--financebench /path/to/local/clone]

FinanceBench files are read from a local clone when one is given (git object
at the pinned commit), otherwise downloaded from raw.githubusercontent.com at
the pinned commit.  Nothing is trusted until the sha256 matches the manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _from_clone(clone: Path, commit: str, rel: str) -> bytes:
    return subprocess.run(["git", "-C", str(clone), "show", f"{commit}:{rel}"],
                          check=True, capture_output=True).stdout


def _from_github(repo_url: str, commit: str, rel: str) -> bytes:
    owner_repo = repo_url.rstrip("/").split("github.com/")[1]
    url = f"https://raw.githubusercontent.com/{owner_repo}/{commit}/{rel}"
    with urllib.request.urlopen(url, timeout=120) as resp:      # noqa: S310 - fixed https host
        return resp.read()


def _fetch_edgar(doc: dict, target: Path, cache: Path | None = None) -> bool:
    """Get one EDGAR filing: from a local copy of the `corpus-raw` branch if
    given, else from EDGAR (directly by URL when the manifest has one, otherwise
    resolved by CIK, form and period).  Checks the sha256 when the manifest pins
    one and writes `<file>.source.json` with where the file came from."""
    import gzip

    from app.ingest.edgar import EdgarClient, EdgarError

    meta = {"url": doc.get("source_url"), "accession": doc.get("accession"), "filing_date": doc.get("filing_date")}
    origin = "edgar"
    try:
        cached = cache / "edgar" / f"{doc['doc_key']}.html.gz" if cache else None
        if cached is not None and cached.exists():
            data = gzip.decompress(cached.read_bytes())
            origin = "corpus-raw"
        elif doc.get("source_url"):
            data = EdgarClient().get(doc["source_url"])
        else:
            client = EdgarClient()
            ref = client.find_filing(int(doc["cik"]), doc["form_type"], doc["report_date"])
            data = client.download(ref)
            meta = {"url": ref.url, "accession": ref.accession, "filing_date": ref.filing_date}
    except EdgarError as exc:
        print(f"EDGAR FAILED   {doc['doc_key']}: {exc}")
        return False
    digest = hashlib.sha256(data).hexdigest()
    if doc.get("sha256") and digest != doc["sha256"]:
        print(f"SHA MISMATCH   {doc['doc_key']}: got {digest}, manifest says {doc['sha256']}")
        return False
    target.write_bytes(data)
    Path(str(target) + ".source.json").write_text(json.dumps({**meta, "sha256": digest}, indent=2))
    pinned = "matches manifest" if doc.get("sha256") else "NOT PINNED YET - record it in the manifest"
    print(f"ok ({origin:10s}) {target.name}  {len(data):,} bytes  sha256 {pinned}")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out")
    ap.add_argument("--financebench", help="path to a local clone of the FinanceBench repository")
    ap.add_argument("--edgar-cache", help="path to a checkout of the corpus-raw branch (gzip copies of EDGAR filings)")
    ap.add_argument("--financebench-questions", metavar="FILE",
                    help="instead of documents, write FinanceBench's question file (pinned commit) to FILE")
    args = ap.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if args.financebench_questions:
        src = manifest["sources"]["financebench"]
        rel = "data/financebench_open_source.jsonl"
        data = (_from_clone(Path(args.financebench), src["commit"], rel) if args.financebench
                else _from_github(src["repo"], src["commit"], rel))
        Path(args.financebench_questions).write_bytes(data)
        print(f"ok (fetched)   {rel}  {len(data):,} bytes")
        return 0
    if not args.out:
        ap.error("--out is required")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for doc in manifest["documents"]:
        target = out / f"{doc['doc_key']}.{doc['source_format']}"
        if target.exists() and doc.get("sha256") and hashlib.sha256(target.read_bytes()).hexdigest() == doc["sha256"]:
            print(f"ok (present)   {target.name}")
            continue
        if doc["source"] == "edgar":
            ok = _fetch_edgar(doc, target, Path(args.edgar_cache) if args.edgar_cache else None)
            if not ok and doc.get("required", True):
                failures += 1
            continue
        if doc["source"] != "financebench":
            print(f"SKIP           {doc['doc_key']}: source {doc['source']!r} not implemented")
            failures += 1
            continue
        src = manifest["sources"][doc["source"]]
        data = (_from_clone(Path(args.financebench), src["commit"], doc["source_path"]) if args.financebench
                else _from_github(src["repo"], src["commit"], doc["source_path"]))
        digest = hashlib.sha256(data).hexdigest()
        if digest != doc["sha256"]:
            print(f"SHA MISMATCH   {doc['doc_key']}: got {digest}, manifest says {doc['sha256']}")
            failures += 1
            continue
        target.write_bytes(data)
        print(f"ok (fetched)   {target.name}  {len(data):,} bytes")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
