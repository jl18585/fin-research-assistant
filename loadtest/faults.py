"""Fault injection against the compose stack (plan A7): model endpoint hanging, database cut off,
unacceptable files, worker killed in the middle of an ingest.

    python loadtest/faults.py --raw /path/to/corpus-raw --out OUTDIR

Brings the stack up with loadtest/compose.faults.yml (PostgreSQL behind Toxiproxy, a stand-in model
endpoint behind the service's real HTTP client), injects each fault, and writes faults.json: for
each fault what was expected, what was observed (error rates before, during and after, time to
recover, rows in the database), and whether the two agree.  Exits non-zero when one does not.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.e2e_http import Client    # noqa: E402

COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "loadtest/compose.faults.yml"]
ENV = {
    "FRA_DATABASE_URL": "postgresql://fra:fra@toxiproxy:5433/fra", "FRA_LLM": "anthropic",
    "FRA_ANTHROPIC_URL": "http://fakemodel:9000/v1/messages",
    "ANTHROPIC_API_KEY": "placeholder-for-the-stand-in-endpoint",      # not a credential: the endpoint is ours
    "FRA_LLM_TIMEOUT_SECONDS": "3", "FRA_LLM_MAX_ATTEMPTS": "2", "FRA_JOB_TIMEOUT_SECONDS": "20",
    "FRA_MAX_UPLOAD_MB": "8", "FRA_CACHE": "0",
}
BASE, KEY = "http://127.0.0.1:8000", "local-dev-key"
QUESTIONS = ["What was PepsiCo's net revenue in 2022?", "What were PepsiCo's total assets at the end of 2022?",
             "How did PepsiCo describe competition in its 2022 10-K?", "What was PepsiCo's operating profit in 2022?"]


def compose(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run([*COMPOSE, *args], cwd=ROOT, env={**os.environ, **ENV}, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise SystemExit(f"docker compose {' '.join(args)} failed:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    return proc


def sql(query: str) -> str:
    return compose("exec", "-T", "db", "psql", "-U", "fra", "-d", "fra", "-At", "-c", query).stdout.strip()


def post_json(url: str, body: dict[str, Any]) -> None:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=10).read()


def model_mode(mode: str) -> None:
    post_json("http://127.0.0.1:9000/mode", {"mode": mode})


def database(enabled: bool) -> None:
    post_json("http://127.0.0.1:8474/proxies/db", {"enabled": enabled})


def probe(c: Client, seconds: float, users: int = 2) -> dict[str, Any]:
    """Steady questions for a while: how many, how many failed and how, how long they took."""
    samples: list[tuple[float, float, int, str | None]] = []
    lock, stop_at, n = threading.Lock(), time.time() + seconds, [0]

    def user() -> None:
        while time.time() < stop_at:
            with lock:
                q = QUESTIONS[n[0] % len(QUESTIONS)]
                n[0] += 1
            t0 = time.time()
            try:
                status, body, _ = c.ask(q)
                code = (body.get("error") or {}).get("code")
            except Exception as exc:
                status, code = 0, type(exc).__name__
            with lock:
                samples.append((t0, time.time() - t0, status, code))
    threads = [threading.Thread(target=user, daemon=True) for _ in range(users)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 120)
    kinds: dict[str, int] = {}
    for _, _, status, code in samples:
        key = "200" if status == 200 else f"{status} {code}"
        kinds[key] = kinds.get(key, 0) + 1
    lat = sorted(s[1] for s in samples)
    return {"requests": len(samples), "by_outcome": kinds,
            "error_rate": round(sum(1 for s in samples if s[2] != 200) / len(samples), 3) if samples else None,
            "latency_s": {"median": round(lat[len(lat) // 2], 2), "max": round(lat[-1], 2)} if lat else None}


def until_ok(c: Client, limit: float = 90.0) -> float | None:
    """Seconds until a question is answered again."""
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            if c.ask(QUESTIONS[0])[0] == 200:
                return round(time.time() - t0, 2)
        except Exception:
            pass
        time.sleep(0.25)
    return None


def filing(raw: str, doc: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    content = gzip.decompress((Path(raw) / "edgar" / f"{doc['doc_key']}.html.gz").read_bytes())
    fields = {"company": doc["company"], "ticker": doc["ticker"], "form_type": doc["form_type"],
              "fiscal_year": str(doc["fiscal_year"]), "fiscal_period": doc["fiscal_period"],
              "report_date": doc.get("report_date") or "", "doc_key": doc["doc_key"]}
    return content, {k: v for k, v in fields.items() if v}


def wait_running(c: Client, job_id: int, limit: float = 60.0) -> str:
    t0 = time.time()
    status = "queued"
    while time.time() - t0 < limit:
        status = c.call("GET", f"/v1/jobs/{job_id}")[1].get("status", "?")
        if status != "queued":
            return status
        time.sleep(0.05)
    return status


def document_rows(doc_key: str) -> dict[str, Any]:
    docs = sql(f"SELECT count(*) FROM documents WHERE doc_key = '{doc_key}'")
    chunks = sql("SELECT count(*) || ',' || count(DISTINCT seq) FROM chunks c JOIN documents d ON d.id = c.document_id "
                 f"WHERE d.doc_key = '{doc_key}'")
    jobs = sql("SELECT count(*) FROM ingest_jobs j JOIN uploads u ON u.id = j.upload_id "
               f"WHERE u.meta->>'doc_key' = '{doc_key}' AND j.kind = 'parse'")
    n, distinct = (int(x) for x in chunks.split(","))
    return {"documents": int(docs), "chunks": n, "distinct_chunk_seq": distinct, "parse_jobs": int(jobs),
            "status": sql(f"SELECT status FROM documents WHERE doc_key = '{doc_key}'")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--manifest", default="corpus/v1.json")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    docs = {d["doc_key"]: d for d in json.loads((ROOT / args.manifest).read_text())["documents"]}
    c = Client(BASE, KEY)
    report: dict[str, Any] = {"env": {k: v for k, v in ENV.items() if k != "ANTHROPIC_API_KEY"}, "faults": {}}
    faults = report["faults"]

    t0 = time.time()
    compose("up", "-d", "--build", "--wait")
    report["compose_up_seconds"] = round(time.time() - t0, 1)
    seed = subprocess.run([sys.executable, "loadtest/seed.py", "--base", BASE, "--key", KEY, "--raw", args.raw,
                           "--tickers", "PEP", "--limit", "2", "--out", str(out / "seed.json")], cwd=ROOT)
    if seed.returncode != 0:
        raise SystemExit("seeding failed")
    report["baseline"] = probe(c, 12)

    # ---- 1. the model endpoint stops answering
    model_mode("hang")
    during = probe(c, 25)
    model_mode("ok")
    recovered = until_ok(c)
    after = probe(c, 12)
    codes = {}
    for mode in ("429", "500"):
        model_mode(mode)
        status, body, _ = c.ask(QUESTIONS[1])
        codes[mode] = [status, (body.get("error") or {}).get("code"), "answer" in body]
    model_mode("ok")
    limit = float(ENV["FRA_LLM_TIMEOUT_SECONDS"]) * int(ENV["FRA_LLM_MAX_ATTEMPTS"]) + 6
    faults["model_timeout"] = {
        "injected": "the model endpoint accepts requests and never answers (client timeout 3 s, 2 attempts)",
        "expected": "after the retries an explicit error (504 model_timeout), no connection left hanging, no partial answer; answers again once the endpoint does",
        "during": during, "seconds_until_answering_again": recovered, "after": after,
        "rate_limited_and_server_error": codes,
        "ok": (during["requests"] > 0 and set(during["by_outcome"]) == {"504 model_timeout"}
               and during["latency_s"]["max"] <= limit and recovered is not None and after["error_rate"] == 0
               and codes["429"][:2] == [503, "model_rate_limited"] and codes["500"][:2] == [502, "model_unavailable"]
               and not codes["429"][2] and not codes["500"][2]),
    }
    half = sql("SELECT count(*) FROM answers WHERE status = 'answered' AND served_from IS NULL AND "
               "coalesce((answer_json->>'validated')::boolean, false) = false")
    faults["model_timeout"]["answered_rows_without_validation"] = int(half)
    faults["model_timeout"]["failed_rows_with_answer_text"] = int(sql(
        "SELECT count(*) FROM answers WHERE status = 'failed' AND (answer_json ? 'answer' OR answer_json ? 'claims')"))

    # ---- 2. the database connection is cut
    database(False)
    t_cut = time.time()
    health = c.call("GET", "/healthz", timeout=15)[0]
    during = probe(c, 12)
    database(True)
    recovered = until_ok(c)
    after = probe(c, 12)
    faults["database_down"] = {
        "injected": "Toxiproxy stops forwarding to PostgreSQL for about 15 s (existing connections are closed, new ones refused)",
        "expected": "requests fail fast with 503 database_unavailable, /healthz reports it; after the connection is back, requests succeed without a restart",
        "healthz_during": health, "during": during, "seconds_cut": round(time.time() - t_cut, 1),
        "seconds_until_answering_again": recovered, "after": after,
        "ok": (health == 503 and during["requests"] > 0 and set(during["by_outcome"]) == {"503 database_unavailable"}
               and during["latency_s"]["max"] < 5 and recovered is not None and recovered < 15 and after["error_rate"] == 0),
    }
    # ... and while an ingest job is running
    seeded = {j["doc_key"] for j in json.loads((out / "seed.json").read_text())["jobs"]}
    content, fields = filing(args.raw, next(d for k, d in docs.items() if d["ticker"] == "PEP" and d["form_type"] == "10-K"
                                            and k not in seeded))
    doc_key = fields["doc_key"]
    status, sub = c.upload(content, fields, filename=doc_key + ".html")
    state = wait_running(c, sub["job_id"])
    database(False)
    time.sleep(6)
    database(True)
    job = c.wait_job(sub["job_id"], timeout=240)
    rows = document_rows(doc_key)
    faults["database_down_during_ingest"] = {
        "injected": f"the same cut for 6 s while the worker is ingesting {doc_key} ({len(content) // 1024} KB)",
        "expected": "the job is retried after the connection is back and succeeds; the document and its chunks exist once",
        "job_state_when_cut": state, "job": job, "rows": rows,
        "ok": (job.get("status") == "succeeded" and rows["documents"] == 1 and rows["status"] == "ready"
               and rows["chunks"] > 0 and rows["chunks"] == rows["distinct_chunk_seq"] and rows["parse_jobs"] == 1),
    }

    # ---- 3. files that must not get in
    meta = {"company": "Fault Test Corp", "ticker": "FLT", "form_type": "10-K", "fiscal_year": "2022"}
    observed: dict[str, Any] = {}
    status, body = c.upload(b"", {**meta, "doc_key": "FLT_EMPTY"}, filename="empty.html")
    observed["empty_file"] = [status, (body.get("error") or {}).get("code")]
    status, body = c.upload(b"<html><body>" + b"x" * (9 * 1024 * 1024) + b"</body></html>", {**meta, "doc_key": "FLT_BIG"}, filename="big.html")
    observed["over_the_size_limit_8MB"] = [status, (body.get("error") or {}).get("code")]
    status, body = c.upload(b"<html><body><p>not a PDF at all</p></body></html>", {**meta, "doc_key": "FLT_FAKE"}, filename="report.pdf")
    observed["html_named_pdf"] = [status, (body.get("error") or {}).get("code")]
    encrypted: dict[str, Any] = {"skipped": "pypdf is not installed"}
    try:
        import io

        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.encrypt("a-password-nobody-has", algorithm="RC4-128")
        buf = io.BytesIO()
        writer.write(buf)
        boundary_fields = {**meta, "doc_key": "FLT_ENCRYPTED"}
        status, body = c.upload(buf.getvalue(), boundary_fields, filename="encrypted.pdf")
        good_status, good = c.upload(b"<html><body><p>Item 1. Business</p><p>Fault Test Corp makes test fixtures for "
                                     b"software that reads annual reports and quarterly reports.</p></body></html>",
                                     {**meta, "doc_key": "FLT_GOOD", "fiscal_year": "2021"}, filename="good.html")
        bad_job = c.wait_job(body.get("job_id", 0), timeout=120) if status == 202 else {}
        good_job = c.wait_job(good.get("job_id", 0), timeout=120) if good_status == 202 else {}
        encrypted = {"upload": status, "job_status": bad_job.get("status"), "attempts": bad_job.get("attempts"),
                     "error": bad_job.get("error"), "valid_file_sent_alongside": good_job.get("status")}
    except ImportError:
        pass
    observed["encrypted_pdf"] = encrypted
    faults["unacceptable_files"] = {
        "injected": "an empty file, a file over the size limit, HTML named .pdf, a password-protected PDF",
        "expected": "plan: job failed with a readable reason, other jobs unaffected.  Here the first three are refused at upload "
                    "(4xx with a reason, no job); the encrypted PDF is accepted and its job fails with the reason",
        "observed": observed,
        "ok": (observed["empty_file"] == [422, "empty_file"] and observed["over_the_size_limit_8MB"] == [413, "file_too_large"]
               and observed["html_named_pdf"] == [415, "content_does_not_match_extension"]
               and encrypted.get("job_status") == "failed" and bool(encrypted.get("error"))
               and encrypted.get("attempts") == 1 and encrypted.get("valid_file_sent_alongside") == "succeeded"),
    }

    # ---- 4. the worker is killed in the middle of an ingest
    kill: dict[str, Any] = {"attempts_to_catch_a_running_job": 0}
    for key in ("VERIZON_2022_10K", "VERIZON_2021_10K", "AMD_2022_10K"):
        if int(sql(f"SELECT count(*) FROM documents WHERE doc_key = '{key}'")):
            continue
        content, fields = filing(args.raw, docs[key])
        kill["attempts_to_catch_a_running_job"] += 1
        status, sub = c.upload(content, fields, filename=key + ".html")
        state = wait_running(c, sub["job_id"])
        t_kill = time.time()
        compose("kill", "worker")
        time.sleep(1)
        after_kill = c.call("GET", f"/v1/jobs/{sub['job_id']}")[1]
        if state != "running" or after_kill.get("status") != "running":
            compose("up", "-d", "worker")            # it finished before the kill landed: try a larger file
            c.wait_job(sub["job_id"], timeout=120)
            continue
        partial = document_rows(key)
        compose("up", "-d", "worker")
        job = c.wait_job(sub["job_id"], timeout=240)
        kill.update({"doc_key": key, "kilobytes": len(content) // 1024, "job_after_kill": after_kill.get("status"),
                     "rows_right_after_kill": partial, "job": job, "seconds_from_kill_to_succeeded": round(time.time() - t_kill, 1),
                     "rows": document_rows(key)})
        break
    rows = kill.get("rows") or {}
    faults["worker_killed"] = {
        "injected": "SIGKILL to the worker container while it is ingesting a filing (job time limit 20 s)",
        "expected": "the job is taken up again and the filing is ingested exactly once",
        **kill,
        "ok": (bool(rows) and kill["job"].get("status") == "succeeded" and kill["job"].get("attempts") == 2
               and rows["documents"] == 1 and rows["status"] == "ready" and rows["chunks"] > 0
               and rows["chunks"] == rows["distinct_chunk_seq"] and rows["parse_jobs"] == 1),
    }

    report["final_probe"] = probe(c, 10)
    report["job_counts"] = sql("SELECT status || '=' || count(*) FROM ingest_jobs GROUP BY status ORDER BY status").splitlines()
    report["ok"] = all(f["ok"] for f in faults.values())
    (out / "faults.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({name: f["ok"] for name, f in faults.items()}), flush=True)
    print(json.dumps(report, indent=1)[:6000])
    logs = compose("logs", "--no-color", "api", "worker", check=False).stdout
    (out / "logs_tail.txt").write_text("\n".join(logs.splitlines()[-400:]) + "\n")
    compose("down", "-v", check=False)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
