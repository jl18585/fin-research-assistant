#!/usr/bin/env bash
# V0 end to end, one command, from an empty database:
#   fetch -> parse -> chunk -> store (twice: the second pass must add nothing)
#   -> page-alignment check -> table sample -> embed -> retrieval evaluation
#   -> answer generation + validation on the test set.
#
#   bash scripts/run_v0.sh <data-dir>
#
# Environment:
#   FRA_DATABASE_URL    PostgreSQL with an EMPTY database (default postgresql://fra:fra@127.0.0.1:5432/fra)
#   FB_CLONE            local clone of the FinanceBench repository; without it files are downloaded
#                       from raw.githubusercontent.com at the commit pinned in corpus/v0.json
#   EMBEDDER            fastembed | none        (default fastembed; none = keyword retrieval only)
#   PIPELINES           space-separated names from eval/configs.py (default "fixed-hybridrrf10-haiku55");
#                       skipped, with a message, when ANTHROPIC_API_KEY is not set
#   BUDGET_USD          model spend cap per pipeline run (default 1.00)
#   REPEATS             how many times to run each pipeline (default 1); the model's sampling
#                       cannot be fixed, so comparing configurations needs repeats
#   EMBED_CACHE         file with cached embedding vectors (optional)
#   TABLE_SEED          seed of the 10-table inspection sample (default 7)
#   PYTHON              interpreter (default python3)
# Results land in <data-dir>/results/<UTC timestamp>_<short sha>/ ; the path is printed last.
set -euo pipefail
DATA_DIR="${1:?data directory}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3}"
EMBEDDER="${EMBEDDER:-fastembed}"
PIPELINES="${PIPELINES-fixed-hybridrrf10-haiku55}"
BUDGET_USD="${BUDGET_USD:-1.00}"
TABLE_SEED="${TABLE_SEED:-7}"
REPEATS="${REPEATS:-1}"
SHA="$(git -C "$ROOT" rev-parse HEAD)"
DIRTY="$(git -C "$ROOT" status --porcelain | wc -l | tr -d ' ')"
OUT="$DATA_DIR/results/$(date -u +%Y%m%dT%H%M%SZ)_${SHA:0:7}"
mkdir -p "$OUT" "$DATA_DIR/raw"
echo "code=$SHA dirty_files=$DIRTY out=$OUT embedder=$EMBEDDER pipelines=[$PIPELINES]"

FB_ARGS=()
if [ -n "${FB_CLONE:-}" ]; then FB_ARGS=(--financebench "$FB_CLONE"); fi
"$PY" "$ROOT/scripts/fetch_corpus.py" --manifest "$ROOT/corpus/v0.json" --out "$DATA_DIR/raw" "${FB_ARGS[@]}"
cp "$DATA_DIR"/raw/*.source.json "$OUT"/ 2>/dev/null || true

"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$ROOT/corpus/v0.json" --raw "$DATA_DIR/raw" --report "$OUT/ingest.json"
"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$ROOT/corpus/v0.json" --raw "$DATA_DIR/raw" --report "$OUT/ingest_repeat.json"
"$PY" - "$OUT" <<'PY'
import json, sys
a = json.load(open(sys.argv[1] + "/ingest.json")); b = json.load(open(sys.argv[1] + "/ingest_repeat.json"))
assert a["totals"] == b["totals"], (a["totals"], b["totals"])
assert all(r["status"] in ("skipped_duplicate", "missing") for r in b["results"]), b["results"]
print("repeat ingest: no new rows", b["totals"])
PY

"$PY" "$ROOT/scripts/fetch_corpus.py" --manifest "$ROOT/corpus/v0.json" --financebench-questions "$OUT/fb_questions.jsonl" "${FB_ARGS[@]}"
"$PY" "$ROOT/scripts/check_page_alignment.py" --financebench-jsonl "$OUT/fb_questions.jsonl" --out "$OUT/page_alignment.json" | tail -1
rm -f "$OUT/fb_questions.jsonl"
"$PY" "$ROOT/scripts/sample_tables.py" --raw "$DATA_DIR/raw" --n 10 --seed "$TABLE_SEED" > "$OUT/tables_sample_seed${TABLE_SEED}.md"
"$PY" "$ROOT/scripts/dump_document.py" --format html --tables 8 --text 12 > "$OUT/html_documents_dump.md"

RETRIEVAL=(--config keyword-nofilter --config keyword-filtered --config keyword)
if [ "$EMBEDDER" != "none" ]; then
  CACHE_ARGS=()
  if [ -n "${EMBED_CACHE:-}" ]; then CACHE_ARGS=(--cache "$EMBED_CACHE"); fi
  "$PY" "$ROOT/scripts/embed_corpus.py" --embedder "$EMBEDDER" "${CACHE_ARGS[@]}"
  RETRIEVAL+=(--config vector --config hybrid --config vector-nofilter --config hybrid-nofilter
              --config hybrid-rrf10 --config hybrid-c20)
fi
"$PY" "$ROOT/eval/run_retrieval_eval.py" --testset "$ROOT/eval/testset/v0.jsonl" --embedder "$EMBEDDER" \
    "${RETRIEVAL[@]}" --out-dir "$OUT"

GENERATION="skipped: ANTHROPIC_API_KEY not set"
GEN_RC=0
if [ -n "${ANTHROPIC_API_KEY:-}" ] && [ -n "$PIPELINES" ]; then
  GENERATION="ran: $PIPELINES"
  for cfg in $PIPELINES; do
    for rep in $(seq 1 "$REPEATS"); do
      TAG=""; if [ "$REPEATS" -gt 1 ]; then TAG="r$rep"; fi
      "$PY" "$ROOT/eval/run_eval.py" --config "$cfg" --testset "$ROOT/eval/testset/v0.jsonl" \
          --embedder "$EMBEDDER" --budget-usd "$BUDGET_USD" --tag "$TAG" --out-dir "$OUT" \
          || { GEN_RC=$?; GENERATION="$GENERATION ($cfg $TAG exited $GEN_RC)"; }
    done
  done
elif [ -z "$PIPELINES" ]; then
  GENERATION="skipped: no pipeline requested"
fi
echo "generation: $GENERATION"

"$PY" - "$OUT" "$SHA" "$DIRTY" "$EMBEDDER" "$GENERATION" <<'PY'
import importlib.metadata as md, json, platform, subprocess, sys
out, sha, dirty, embedder, generation = sys.argv[1:6]
def ver(p):
    try: return md.version(p)
    except md.PackageNotFoundError: return None
meta = {"code_sha": sha, "dirty_files": int(dirty), "python": platform.python_version(),
        "packages": {p: ver(p) for p in ("pdfplumber", "psycopg", "fastembed", "onnxruntime", "pydantic", "numpy")},
        "psql": subprocess.run(["psql", "--version"], capture_output=True, text=True).stdout.strip(),
        "corpus": json.load(open(out + "/ingest.json"))["corpus_version"],
        "db_backend": json.load(open(out + "/ingest.json"))["db_backend"],
        "embedder": embedder, "generation": generation}
json.dump(meta, open(out + "/run.json", "w"), indent=2)
print(meta)
PY
echo "done: $OUT"
exit "$GEN_RC"
