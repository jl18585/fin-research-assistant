"""The evaluated configuration through the service, with the real model (plan A7, the second load
group; V4a report, "not yet run through the service").

    ANTHROPIC_API_KEY=... python loadtest/real_model.py --raw /path/to/corpus-raw --out OUTDIR \
        [--embed-cache-dir DIR] [--max-requests 140]

Brings the stack up with vector retrieval (fastembed) and FRA_LLM=anthropic, seeds the filings of
PepsiCo, Verizon and AMD through the API, waits for the embedding jobs, then:

  smoke   20 test-set questions, one at a time, through POST /v1/questions; the bodies are saved for
          grading against the references and against the evaluation runs of the same questions
  load    concurrency 1 and 5, closed loop, cache off, with a ceiling on the number of requests

and writes what each phase cost (from the answers table).  This spends money: about 0.004 USD per
question; the request ceiling bounds the load phase.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.e2e_http import Client    # noqa: E402

BASE, KEY = "http://127.0.0.1:8000", "local-dev-key"
TICKERS = ["PEP", "VZ", "AMD"]
SMOKE_IDS = ["v3-m04", "v3-m09", "v3-m22", "v3-m24", "v3-m25", "v3-m26", "v3-m29", "v3-m30", "v3-m31",
             "v2-c04", "v2-c05", "v2-c06", "v2-c20", "v2-c21", "v2-c24", "v2-c25", "v2-c26",
             "v2-f03", "v2-f13", "v2-f15"]


def compose(env: dict[str, str], *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["docker", "compose", *args], cwd=ROOT, env={**os.environ, **env}, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} failed:\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}")
    return proc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--embed-cache-dir", default="")
    ap.add_argument("--max-requests", type=int, default=140)
    ap.add_argument("--levels", nargs="+", type=int, default=[1, 5])
    ap.add_argument("--seconds", type=float, default=120.0)
    args = ap.parse_args()
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        print("ANTHROPIC_API_KEY is not set; nothing was run", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    env = {"FRA_LLM": "anthropic", "FRA_EMBEDDER": "fastembed", "FRA_EXTRA_PIP": "fastembed>=0.4", "FRA_CACHE": "0",
           "FRA_JOB_TIMEOUT_SECONDS": "7200"}
    cache_file = Path(args.embed_cache_dir) / "vectors.npz" if args.embed_cache_dir else None
    if cache_file is not None and cache_file.exists():
        env.update({"FRA_EMBED_CACHE_DIR": str(cache_file.parent), "FRA_EMBED_CACHE": "/srv/fra/embcache/vectors.npz"})
    report: dict[str, Any] = {"env": dict(env), "embedding_cache_file": bool(cache_file and cache_file.exists()),
                              "cpus": os.cpu_count()}

    def sql(query: str) -> str:
        return compose(env, "exec", "-T", "db", "psql", "-U", "fra", "-d", "fra", "-At", "-c", query).stdout.strip()

    def spent(after_id: int, upto_id: int) -> dict[str, Any]:
        row = sql("SELECT json_build_object('answers', count(*), 'answered', count(*) FILTER (WHERE status = 'answered'), "
                  "'abstained', count(*) FILTER (WHERE status = 'abstained'), 'failed', count(*) FILTER (WHERE status = 'failed'), "
                  "'cost_usd', coalesce(sum(cost), 0), 'tokens_in', coalesce(sum(tokens_in), 0), 'tokens_out', coalesce(sum(tokens_out), 0), "
                  "'errors', (SELECT coalesce(json_object_agg(e, n), '{}'::json) FROM (SELECT error AS e, count(*) AS n FROM answers "
                  f"WHERE id > {after_id} AND id <= {upto_id} AND error IS NOT NULL GROUP BY error) x)) "
                  f"FROM answers WHERE id > {after_id} AND id <= {upto_id}")
        got = json.loads(row)
        got["cost_usd"] = round(float(got["cost_usd"]), 6)
        got["cost_per_answered_usd"] = round(got["cost_usd"] / got["answered"], 6) if got["answered"] else None
        return got

    def last_id() -> int:
        return int(sql("SELECT coalesce(max(id), 0) FROM answers"))

    try:
        t0 = time.time()
        compose(env, "up", "-d", "--build", "--wait")
        report["compose_up_seconds"] = round(time.time() - t0, 1)
        seed = subprocess.run([sys.executable, "loadtest/seed.py", "--base", BASE, "--key", KEY, "--raw", args.raw,
                               "--tickers", *TICKERS, "--out", str(out / "seed.json")], cwd=ROOT)
        if seed.returncode != 0:
            raise SystemExit("seeding failed")
        t0, waited = time.time(), 0
        while True:
            pending = int(sql("SELECT count(*) FROM ingest_jobs WHERE status IN ('queued', 'running')"))
            missing = int(sql("SELECT count(*) FROM chunks WHERE embedding IS NULL"))
            if pending == 0 and missing == 0:
                break
            if time.time() - t0 > 4800:
                raise SystemExit(f"embedding did not finish: {pending} jobs pending, {missing} chunks without a vector")
            if int(time.time() - t0) // 60 > waited:
                waited = int(time.time() - t0) // 60
                print(f"embedding: {missing} chunks to go, {pending} jobs pending, {waited} min", flush=True)
            time.sleep(5)
        report["embedding"] = {
            "seconds": round(time.time() - t0, 1), "chunks": int(sql("SELECT count(*) FROM chunks")),
            "jobs": sql("SELECT string_agg(kind || '/' || status || '=' || n, ', ') FROM (SELECT kind, status, count(*) AS n "
                        "FROM ingest_jobs GROUP BY kind, status ORDER BY kind, status) x")}

        c = Client(BASE, KEY)
        questions = {}
        for name in ("v2", "v3"):
            for line in (ROOT / "eval" / "testset" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
                if line.strip():
                    q = json.loads(line)
                    questions[q["id"]] = q["question"]

        # ---- smoke: 20 questions, one at a time
        start_id, smoke = last_id(), []
        for i, qid in enumerate(SMOKE_IDS):
            t = time.time()
            status, body, headers = c.ask(questions[qid])
            row = {"question_id": qid, "http": status, "seconds": round(time.time() - t, 2), "body": body,
                   "server_timing": {k.lower(): v for k, v in headers.items()}.get("server-timing")}
            smoke.append(row)
            print(f"smoke {i + 1:2d}/{len(SMOKE_IDS)} {qid} http={status} status={body.get('status')} {row['seconds']} s "
                  f"{(body.get('error') or {}).get('code') or ''}", flush=True)
            if i == 0 and status != 200 and (body.get("error") or {}).get("code", "").startswith("model_"):
                # the model cannot be reached with this key or endpoint: stop before spending time on the rest
                report["stopped"] = f"first question failed: {body.get('error')}"
                break
        smoke_end = last_id()
        rows = json.loads(sql("SELECT coalesce(json_agg(t), '[]'::json) FROM (SELECT a.id, a.status, a.error, a.latency_ms, a.tokens_in, "
                              "a.tokens_out, a.cost, c.name AS config, c.llm, c.embedding_model, a.answer_json->'timing' AS timing, "
                              "a.answer_json->'filters' AS filters FROM answers a LEFT JOIN model_configs c ON c.id = a.model_config_id "
                              f"WHERE a.id > {start_id} AND a.id <= {smoke_end} ORDER BY a.id) t"))
        by_id = {r["id"]: r for r in rows}
        for row in smoke:
            row["stored"] = by_id.get(row["body"].get("id"))
        (out / "smoke_real.json").write_text(json.dumps(smoke, indent=1, ensure_ascii=False) + "\n")
        report["smoke"] = {"questions": len(smoke), "http_200": sum(1 for r in smoke if r["http"] == 200),
                           "statuses": {s: sum(1 for r in smoke if r["body"].get("status") == s) for s in ("answered", "abstained", "failed")},
                           **spent(start_id, smoke_end)}

        # ---- load: closed loop, with a ceiling on requests
        if "stopped" not in report:
            load_start = last_id()
            subprocess.run([sys.executable, "loadtest/run_load.py", "--base", BASE, "--key", KEY, "--tickers", *TICKERS,
                            "--levels", *[str(n) for n in args.levels], "--seconds", str(args.seconds), "--label", "real-model",
                            "--max-requests", str(args.max_requests), "--no-warmup", "--pause", "20",
                            "--out", str(out / "load_real.json")], cwd=ROOT)
            time.sleep(2)
            load = json.loads((out / "load_real.json").read_text()) if (out / "load_real.json").exists() else {"levels": []}
            report["load"] = {"levels": [{k: v for k, v in lv.items() if k != "samples"} for lv in load["levels"]],
                              "requests_left_in_budget": load.get("requests_left_in_budget"), **spent(load_start, last_id())}
        report["total_cost_usd"] = round(float(sql("SELECT coalesce(sum(cost), 0) FROM answers")), 6)
    finally:
        (out / "real_model.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
        logs = compose(env, "logs", "--no-color", "api", "worker", check=False).stdout
        keep = [ln for ln in logs.splitlines() if '"event": "request"' not in ln]
        (out / "logs_tail.txt").write_text("\n".join(keep[-300:]) + "\n")
        compose(env, "down", "-v", check=False)
    print(json.dumps({k: v for k, v in report.items() if k != "env"}, indent=1)[:5000])
    return 0 if "stopped" not in report else 1


if __name__ == "__main__":
    sys.exit(main())
