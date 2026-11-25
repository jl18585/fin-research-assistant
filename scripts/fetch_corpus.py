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


class _FinqaPages:
    """Report pages of FinQA, rebuilt from the dataset at the pinned commit (scripts/build_external_finqa.py)."""

    def __init__(self, src: dict, clone: Path | None):
        self.src, self.clone = src, clone
        self.items: dict[str, list[dict]] | None = None

    def page(self, doc: dict) -> bytes | None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_external_finqa import page_html
        if self.items is None:
            items: dict[str, list[dict]] = {}
            for name in ("dev", "test"):
                rel = f"dataset/{name}.json"
                blob = _from_clone(self.clone, self.src["commit"], rel) if self.clone else _from_github(self.src["site"], self.src["commit"], rel)
                for item in json.loads(blob):
                    items.setdefault(item["id"].rsplit("-", 1)[0], []).append(item)
            self.items = items
        ticker, year, page = doc["source_id"].split("/")
        for item in self.items.get(doc["source_id"], []):
            data = page_html(ticker, year, page.removeprefix("page_").removesuffix(".pdf"), item).encode("utf-8")
            if hashlib.sha256(data).hexdigest() == doc["sha256"]:
                return data
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--finqa", help="path to a local clone of the FinQA repository")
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
    failures, fetched_finqa = 0, 0
    finqa: _FinqaPages | None = None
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
        if doc["source"] == "finqa":
            finqa = finqa or _FinqaPages(manifest["sources"]["finqa"], Path(args.finqa) if args.finqa else None)
            page = finqa.page(doc)
            if page is None:
                print(f"SHA MISMATCH   {doc['doc_key']}: no page of {doc['source_id']} matches the manifest")
                failures += 1
                continue
            target.write_bytes(page)
            fetched_finqa += 1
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
    if fetched_finqa:
        print(f"ok (rebuilt)   {fetched_finqa} FinQA pages, each equal to its sha256 in the manifest")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
