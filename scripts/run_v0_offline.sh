#!/usr/bin/env bash
# V0, the part that needs no model: fetch -> parse -> chunk -> store ->
# page-alignment check -> keyword retrieval evaluation.  One command, from an
# empty database.
#
#   bash scripts/run_v0_offline.sh <data-dir> [--financebench /path/to/local/clone]
#
# Requires: a reachable PostgreSQL (FRA_DATABASE_URL, default
# postgresql://fra:fra@127.0.0.1:5432/fra) with an EMPTY database, python with
# pdfplumber, git.  Results land in <data-dir>/results/<UTC timestamp>_<short sha>/.
set -euo pipefail
DATA_DIR="${1:?data directory}"; shift || true
FB_ARGS=()
FB_CLONE=""
if [ "${1:-}" = "--financebench" ]; then FB_CLONE="${2:?path}"; FB_ARGS=(--financebench "$FB_CLONE"); fi

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SHA="$(git -C "$ROOT" rev-parse HEAD)"
DIRTY="$(git -C "$ROOT" status --porcelain | wc -l | tr -d ' ')"
OUT="$DATA_DIR/results/$(date -u +%Y%m%dT%H%M%SZ)_${SHA:0:7}"
mkdir -p "$OUT" "$DATA_DIR/raw"
PY="${PYTHON:-python3}"

echo "code=$SHA dirty_files=$DIRTY out=$OUT"
"$PY" "$ROOT/scripts/fetch_corpus.py" --manifest "$ROOT/corpus/v0.json" --out "$DATA_DIR/raw" "${FB_ARGS[@]}"
"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$ROOT/corpus/v0.json" --raw "$DATA_DIR/raw" --report "$OUT/ingest.json"
# second pass: must skip everything and leave the row counts unchanged (V0-5)
"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$ROOT/corpus/v0.json" --raw "$DATA_DIR/raw" --report "$OUT/ingest_repeat.json"
"$PY" - "$OUT" <<'PY'
import json, sys
a = json.load(open(sys.argv[1] + "/ingest.json")); b = json.load(open(sys.argv[1] + "/ingest_repeat.json"))
assert a["totals"] == b["totals"], (a["totals"], b["totals"])
assert all(r["status"] == "skipped_duplicate" for r in b["results"]), b["results"]
print("repeat ingest: no new rows", b["totals"])
PY
if [ -n "$FB_CLONE" ]; then
  FB_COMMIT="$("$PY" -c "import json,sys; print(json.load(open(sys.argv[1]))['sources']['financebench']['commit'])" "$ROOT/corpus/v0.json")"
  git -C "$FB_CLONE" show "$FB_COMMIT:data/financebench_open_source.jsonl" > "$OUT/financebench_open_source.jsonl"
  "$PY" "$ROOT/scripts/check_page_alignment.py" --financebench-jsonl "$OUT/financebench_open_source.jsonl" \
      --out "$OUT/page_alignment.json" | tail -1
  rm "$OUT/financebench_open_source.jsonl"
fi
"$PY" "$ROOT/eval/run_retrieval_eval.py" --testset "$ROOT/eval/testset/v0.jsonl" \
    --config keyword-nofilter --config keyword-filtered --config keyword-filtered-norm0 --out-dir "$OUT"
"$PY" - "$OUT" "$SHA" "$DIRTY" <<'PY'
import json, platform, subprocess, sys
out, sha, dirty = sys.argv[1:4]
import pdfplumber
meta = {"code_sha": sha, "dirty_files": int(dirty), "python": platform.python_version(),
        "pdfplumber": pdfplumber.__version__,
        "postgres": subprocess.run(["psql", "--version"], capture_output=True, text=True).stdout.strip(),
        "corpus": json.load(open(out + "/ingest.json"))["corpus_version"], "llm": None, "embedding_model": None}
json.dump(meta, open(out + "/run.json", "w"), indent=2)
print(meta)
PY
echo "done: $OUT"
