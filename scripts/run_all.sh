#!/usr/bin/env bash
# The whole pipeline, one command, from an empty database:
#   fetch -> parse -> chunk -> store (twice: the second pass must add nothing)
#   -> page-alignment check -> table sample -> embed -> retrieval evaluation
#   -> answer generation + validation on the test set.
#
#   bash scripts/run_all.sh <data-dir>
#
# Environment:
#   CORPUS              corpus manifest (default corpus/v0.json)
#   TESTSET             test set (default eval/testset/v0.jsonl)
#   RETRIEVAL_CONFIGS   retrieval configurations to compare (names in eval/configs.py); default: the V0 list
#   WINDOWS             1: also embed sentence windows of the text chunks (needed by the "-win" configurations)
#   RETRIEVAL_REPEATS   how many times to run the retrieval comparison (default 1)
#   SPLIT               evaluate only this split of the test set: dev | holdout (default: all questions)
#   LIMIT               generation on the first N questions only (a pilot to measure cost)
#   EDGAR_CACHE         checkout of the corpus-raw branch; EDGAR filings are read from it instead of downloaded
#   FRA_DATABASE_URL    PostgreSQL with an EMPTY database (default postgresql://fra:fra@127.0.0.1:5432/fra)
#   FB_CLONE            local clone of the FinanceBench repository; without it files are downloaded
#                       from raw.githubusercontent.com at the commit pinned in the manifest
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
CORPUS="${CORPUS:-$ROOT/corpus/v0.json}"
TESTSET="${TESTSET:-$ROOT/eval/testset/v0.jsonl}"
SPLIT="${SPLIT:-}"
case "$CORPUS" in /*) ;; *) CORPUS="$ROOT/$CORPUS";; esac
case "$TESTSET" in /*) ;; *) TESTSET="$ROOT/$TESTSET";; esac
SPLIT_ARGS=(); if [ -n "$SPLIT" ]; then SPLIT_ARGS=(--split "$SPLIT"); fi
LIMIT_ARGS=(); if [ -n "${LIMIT:-}" ]; then LIMIT_ARGS=(--limit "$LIMIT"); fi      # generation only: the first N questions
HAS_PDF="$("$PY" -c "import json,sys; print(int(any(d['source_format']=='pdf' for d in json.load(open(sys.argv[1]))['documents'])))" "$CORPUS")"
SHA="$(git -C "$ROOT" rev-parse HEAD)"
DIRTY="$(git -C "$ROOT" status --porcelain | wc -l | tr -d ' ')"
OUT="$DATA_DIR/results/$(date -u +%Y%m%dT%H%M%SZ)_${SHA:0:7}"
mkdir -p "$OUT" "$DATA_DIR/raw"
echo "code=$SHA dirty_files=$DIRTY out=$OUT corpus=$(basename "$CORPUS") testset=$(basename "$TESTSET") split=${SPLIT:-all} embedder=$EMBEDDER pipelines=[$PIPELINES]"

FB_ARGS=()
if [ -n "${FB_CLONE:-}" ]; then FB_ARGS=(--financebench "$FB_CLONE"); fi
EDGAR_ARGS=()
if [ -n "${EDGAR_CACHE:-}" ]; then EDGAR_ARGS=(--edgar-cache "$EDGAR_CACHE"); fi
"$PY" "$ROOT/scripts/fetch_corpus.py" --manifest "$CORPUS" --out "$DATA_DIR/raw" "${FB_ARGS[@]}" "${EDGAR_ARGS[@]}" | tail -5
cp "$DATA_DIR"/raw/*.source.json "$OUT"/ 2>/dev/null || true

"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$CORPUS" --raw "$DATA_DIR/raw" --report "$OUT/ingest.json" | tail -6
"$PY" "$ROOT/scripts/ingest_corpus.py" --manifest "$CORPUS" --raw "$DATA_DIR/raw" --report "$OUT/ingest_repeat.json" | tail -1
"$PY" - "$OUT" <<'PY'
import json, sys
a = json.load(open(sys.argv[1] + "/ingest.json")); b = json.load(open(sys.argv[1] + "/ingest_repeat.json"))
assert a["totals"] == b["totals"], (a["totals"], b["totals"])
assert all(r["status"] in ("skipped_duplicate", "missing") for r in b["results"]), b["results"]
print("repeat ingest: no new rows", b["totals"])
PY

if [ "$HAS_PDF" = "1" ]; then      # checks that need page numbers and page images: PDF corpora only
  "$PY" "$ROOT/scripts/fetch_corpus.py" --manifest "$CORPUS" --financebench-questions "$OUT/fb_questions.jsonl" "${FB_ARGS[@]}"
  "$PY" "$ROOT/scripts/check_page_alignment.py" --financebench-jsonl "$OUT/fb_questions.jsonl" --out "$OUT/page_alignment.json" | tail -1
  rm -f "$OUT/fb_questions.jsonl"
  "$PY" "$ROOT/scripts/sample_tables.py" --raw "$DATA_DIR/raw" --n 10 --seed "$TABLE_SEED" > "$OUT/tables_sample_seed${TABLE_SEED}.md"
fi
"$PY" "$ROOT/scripts/dump_document.py" --format html --tables 3 --text 3 > "$OUT/html_documents_dump.md"
if [ -n "${EDGAR_CACHE:-}" ] && [ -d "$EDGAR_CACHE/xbrl" ]; then
  # the companies' own XBRL figures: loaded beside the text, then looked for in the parsed tables
  "$PY" "$ROOT/scripts/load_xbrl.py" --manifest "$CORPUS" --xbrl-dir "$EDGAR_CACHE/xbrl" --report "$OUT/xbrl_load.json" | cut -c1-300
  "$PY" "$ROOT/scripts/check_xbrl_against_tables.py" --out "$OUT/xbrl_check.json"
fi

# Which retrieval configurations to compare: RETRIEVAL_CONFIGS (space separated) or the default list.
if [ "$EMBEDDER" != "none" ]; then
  CACHE_ARGS=()
  if [ -n "${EMBED_CACHE:-}" ]; then CACHE_ARGS=(--cache "$EMBED_CACHE"); fi
  WINDOW_ARGS=(); if [ "${WINDOWS:-0}" = "1" ]; then WINDOW_ARGS=(--windows); fi
  "$PY" "$ROOT/scripts/embed_corpus.py" --embedder "$EMBEDDER" "${CACHE_ARGS[@]}" "${WINDOW_ARGS[@]}"
  DEFAULT_CONFIGS="keyword-nofilter keyword-filtered keyword keyword-bm25 vector hybrid vector-nofilter hybrid-nofilter hybrid-rrf10 hybrid-c20 hybrid-bm25 hybrid-bm25-rrf10"
else
  DEFAULT_CONFIGS="keyword-nofilter keyword-filtered keyword keyword-bm25-nofilter keyword-bm25"
fi
RETRIEVAL=()
for c in ${RETRIEVAL_CONFIGS:-$DEFAULT_CONFIGS}; do RETRIEVAL+=(--config "$c"); done
"$PY" "$ROOT/eval/run_retrieval_eval.py" --testset "$TESTSET" --corpus-manifest "$CORPUS" --embedder "$EMBEDDER" \
    "${SPLIT_ARGS[@]}" "${RETRIEVAL[@]}" --out-dir "$OUT"
# Configurations that ask the model for extra queries differ from run to run: repeat to see the spread.
for i in $(seq 2 "${RETRIEVAL_REPEATS:-1}"); do
  "$PY" "$ROOT/eval/run_retrieval_eval.py" --testset "$TESTSET" --corpus-manifest "$CORPUS" --embedder "$EMBEDDER" \
      "${SPLIT_ARGS[@]}" "${RETRIEVAL[@]}" --out-dir "$OUT/retrieval_r$i"
done

GENERATION="skipped: ANTHROPIC_API_KEY not set"
GEN_RC=0
if [ -n "${ANTHROPIC_API_KEY:-}" ] && [ -n "$PIPELINES" ]; then
  GENERATION="ran: $PIPELINES"
  for cfg in $PIPELINES; do
    for rep in $(seq 1 "$REPEATS"); do
      TAG=""; if [ "$REPEATS" -gt 1 ]; then TAG="r$rep"; fi
      "$PY" "$ROOT/eval/run_eval.py" --config "$cfg" --testset "$TESTSET" --corpus-manifest "$CORPUS" \
          "${SPLIT_ARGS[@]}" "${LIMIT_ARGS[@]}" --embedder "$EMBEDDER" --budget-usd "$BUDGET_USD" --tag "$TAG" --out-dir "$OUT" \
          || { GEN_RC=$?; GENERATION="$GENERATION ($cfg $TAG exited $GEN_RC)"; }
    done
  done
elif [ -z "$PIPELINES" ]; then
  GENERATION="skipped: no pipeline requested"
fi
echo "generation: $GENERATION"

"$PY" - "$OUT" "$SHA" "$DIRTY" "$EMBEDDER" "$GENERATION" "$(basename "$TESTSET")" "${SPLIT:-all}" <<'PY'
import importlib.metadata as md, json, platform, subprocess, sys
out, sha, dirty, embedder, generation, testset, split = sys.argv[1:8]
def ver(p):
    try: return md.version(p)
    except md.PackageNotFoundError: return None
meta = {"code_sha": sha, "dirty_files": int(dirty), "python": platform.python_version(),
        "packages": {p: ver(p) for p in ("pdfplumber", "psycopg", "fastembed", "onnxruntime", "pydantic", "numpy")},
        "psql": subprocess.run(["psql", "--version"], capture_output=True, text=True).stdout.strip(),
        "corpus": json.load(open(out + "/ingest.json"))["corpus_version"],
        "db_backend": json.load(open(out + "/ingest.json"))["db_backend"],
        "embedder": embedder, "generation": generation, "testset": testset, "split": split}
json.dump(meta, open(out + "/run.json", "w"), indent=2)
print(meta)
PY
echo "done: $OUT"
exit "$GEN_RC"
