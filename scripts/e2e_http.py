"""End-to-end check of a running service over HTTP, standard library only.

    python scripts/e2e_http.py --base http://127.0.0.1:8000 --key local-dev-key [--out e2e.json]

Uploads a small filing, waits for the ingest job, asks a question and checks the cited quote;
sends the same file ten times at once (half with one Idempotency-Key); uploads a new version of
the first filing and checks that the same question is answered from the new version, not from the
cache.  Prints one JSON object with what happened and how long each part took; exits non-zero
when a check fails.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any


def filing(states: str, tag: str) -> bytes:
    return (f"<html><body><p>Item 1. Business</p><p>Acme {tag} sells anvils and rocket skates to coyotes in {states} states "
            "through a network of desert outlets.</p><p>Item 1A. Risk Factors</p><p>Demand for anvils depends on the "
            "roadrunner population, which management cannot predict or control.</p><p>Item 8. Financial Statements</p>"
            "<table><tr><td>(In millions)</td><td>2022</td><td>2021</td></tr><tr><td>Revenue</td><td>12,500</td>"
            "<td>11,600</td></tr><tr><td>Net income</td><td>1,250</td><td>1,100</td></tr></table></body></html>").encode()


class Client:
    def __init__(self, base: str, key: str):
        self.base, self.key = base.rstrip("/"), key

    def call(self, method: str, path: str, *, body: bytes | None = None, headers: dict[str, str] | None = None,
             timeout: float = 60.0) -> tuple[int, dict[str, Any], dict[str, str]]:
        req = urllib.request.Request(self.base + path, data=body, method=method,
                                     headers={"X-API-Key": self.key, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), dict(resp.headers)
        except urllib.error.HTTPError as err:
            raw = err.read()
            try:
                return err.code, json.loads(raw or b"{}"), dict(err.headers)
            except ValueError:
                return err.code, {"raw": raw[:300].decode("utf-8", "replace")}, dict(err.headers)

    def upload(self, content: bytes, fields: dict[str, str], *, filename: str = "filing.html",
               idempotency_key: str | None = None) -> tuple[int, dict[str, Any]]:
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                     f"Content-Type: text/html\r\n\r\n".encode() + content + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        status, body, _ = self.call("POST", "/v1/documents", body=b"".join(parts), headers=headers)
        return status, body

    def ask(self, question: str, **extra: Any) -> tuple[int, dict[str, Any], dict[str, str]]:
        return self.call("POST", "/v1/questions", body=json.dumps({"question": question, **extra}).encode(),
                         headers={"Content-Type": "application/json"}, timeout=180.0)

    def wait_job(self, job_id: int, timeout: float = 180.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        job: dict[str, Any] = {}
        while time.time() < deadline:
            _, job, _ = self.call("GET", f"/v1/jobs/{job_id}")
            if job.get("status") in ("succeeded", "failed"):
                return job
            time.sleep(0.5)
        return {**job, "timed_out": True}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default="local-dev-key")
    ap.add_argument("--out")
    ap.add_argument("--wait", type=float, default=180.0, help="seconds to wait for /healthz")
    args = ap.parse_args()
    c = Client(args.base, args.key)
    tag = uuid.uuid4().hex[:6]                    # a fresh company per run, so a rerun on the same volume is a new filing
    ticker = "AC" + tag[:4].upper()
    fields = {"company": f"Acme {tag}", "ticker": ticker, "form_type": "10-K", "fiscal_year": "2022", "report_date": "2022-12-31"}
    question = f"In how many states does Acme {tag} sell rocket skates, according to its 2022 10-K?"
    report: dict[str, Any] = {"base": args.base, "checks": {}, "seconds": {}}
    checks, seconds = report["checks"], report["seconds"]
    t_start = time.time()

    deadline = time.time() + args.wait
    healthy = False
    while time.time() < deadline and not healthy:
        try:
            healthy = c.call("GET", "/healthz", timeout=5)[0] == 200
        except OSError:
            pass
        if not healthy:
            time.sleep(1)
    checks["healthz"] = healthy
    seconds["until_healthy"] = round(time.time() - t_start, 1)
    if not healthy:
        print(json.dumps(report, indent=1))
        return 1

    # 1. upload -> job -> ingested
    t = time.time()
    status, sub = c.upload(filing("forty", tag), fields, idempotency_key=f"e2e-{tag}-v1")
    checks["upload_accepted"] = status == 202 and sub.get("created") is True
    job = c.wait_job(sub.get("job_id", 0))
    checks["ingest_succeeded"] = job.get("status") == "succeeded" and bool(job.get("document_id"))
    report["first_job"] = job
    seconds["upload_to_ingested"] = round(time.time() - t, 1)

    # 2. ask -> cited answer
    t = time.time()
    status, ans, headers = c.ask(question)
    claims = ans.get("claims") or []
    checks["answered_with_citation"] = (status == 200 and ans.get("status") == "answered" and bool(claims)
                                        and bool(claims[0].get("citations")) and "forty states" in ans.get("answer", ""))
    checks["quote_is_from_the_filing"] = bool(claims) and claims[0].get("quote", "").encode() in filing("forty", tag)
    checks["request_id_returned"] = bool({k.lower(): v for k, v in headers.items()}.get("x-request-id"))
    report["first_answer"] = {k: ans.get(k) for k in ("id", "status", "answer", "cached", "error")}
    seconds["first_question"] = round(time.time() - t, 2)
    status, stored, _ = c.call("GET", f"/v1/answers/{ans.get('id', 0)}")
    checks["answer_can_be_read_back"] = status == 200 and stored.get("answer") == ans.get("answer")
    status, again, _ = c.ask(question)
    checks["second_time_from_cache"] = status == 200 and again.get("cached") is True and again.get("answer") == ans.get("answer")

    # 3. the same file ten times at once
    other = filing("thirty", tag + "x")
    other_fields = {**fields, "doc_key": f"{ticker}_2021_10K", "fiscal_year": "2021", "report_date": "2021-12-31"}

    def send(i: int) -> tuple[int, dict[str, Any]]:
        return c.upload(other, other_fields, filename=f"copy{i}.html",
                        idempotency_key=f"e2e-{tag}-ten" if i % 2 == 0 else None)
    with ThreadPoolExecutor(10) as pool:
        ten = list(pool.map(send, range(10)))
    job_ids = {b.get("job_id") for _, b in ten}
    checks["ten_concurrent_uploads_one_job"] = (all(s == 202 for s, _ in ten) and len(job_ids) == 1
                                                and sum(1 for _, b in ten if b.get("created")) == 1)
    report["ten_uploads"] = {"job_ids": sorted(j for j in job_ids if j), "sha256": ten[0][1].get("sha256"),
                             "created": sum(1 for _, b in ten if b.get("created"))}
    checks["ten_uploads_ingested"] = c.wait_job(next(iter(job_ids)) or 0).get("status") == "succeeded"

    # 4. a new version of the first filing: the cached answer must not come back
    status, sub2 = c.upload(filing("forty-eight", tag), fields, idempotency_key=f"e2e-{tag}-v2")
    job2 = c.wait_job(sub2.get("job_id", 0))
    status, fresh, _ = c.ask(question)
    checks["new_version_not_served_from_cache"] = (job2.get("status") == "succeeded" and status == 200
                                                   and fresh.get("cached") is False
                                                   and "forty-eight states" in fresh.get("answer", ""))
    report["answer_after_new_version"] = {k: fresh.get(k) for k in ("id", "status", "answer", "cached")}

    # 5. errors keep their shape
    status, bad, _ = c.call("POST", "/v1/questions", body=b'{"question": "  "}', headers={"Content-Type": "application/json"})
    checks["empty_question_rejected"] = status == 422 and bad.get("error", {}).get("code") == "empty_question"
    status, denied, _ = Client(args.base, "wrong-key").call("GET", "/v1/eval-runs")
    checks["wrong_key_rejected"] = status == 401

    seconds["total"] = round(time.time() - t_start, 1)
    report["ok"] = all(checks.values())
    text = json.dumps(report, indent=1, ensure_ascii=False)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
