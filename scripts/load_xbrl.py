"""Load XBRL facts for the corpus filings into `financial_facts`.

    python scripts/load_xbrl.py --manifest corpus/v1.json --xbrl-dir <corpus-raw checkout>/xbrl

The files are written by scripts/build_corpus.py (branch corpus-raw, directory xbrl/).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.db.client import connect                 # noqa: E402
from app.ingest.xbrl import load_facts            # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--xbrl-dir", required=True)
    ap.add_argument("--report")
    args = ap.parse_args()
    db = connect()
    stats = load_facts(db, Path(args.xbrl_dir), json.loads(Path(args.manifest).read_text(encoding="utf-8")))
    stats["by_concept"] = {r["concept"]: r["n"] for r in db.query(
        "SELECT concept, count(*) AS n FROM financial_facts GROUP BY concept ORDER BY concept")}
    db.close()
    print(json.dumps(stats))
    if args.report:
        Path(args.report).write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
