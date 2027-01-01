"""A public demo is up, answers with a citation, and keeps visitors out of the rest.

    python scripts/check_deployment.py https://<app>.azurecontainerapps.io

Standard library only; sends no key.  Asks one question, which costs a fraction of a cent.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any


def call(base: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as err:
        raw, status = err.read(), err.code
    except OSError as err:
        return 0, str(err)
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", "replace")


def main() -> int:
    base = sys.argv[1].rstrip("/")
    t0 = time.time()
    while call(base, "/healthz")[0] != 200 and time.time() - t0 < 300:      # starting from zero replicas takes a while
        time.sleep(5)
    print(f"healthy after {time.time() - t0:.0f} s")
    checks: dict[str, bool] = {}
    checks["page_is_served"] = "<div id=\"root\">" in str(call(base, "/")[1])
    status, docs = call(base, "/v1/documents")
    filings = docs["documents"] if status == 200 else []
    checks["filings_are_listed"] = len(filings) > 0
    company = next((f["company"] for f in filings if f["form_type"] == "10-K" and f["fiscal_year"] == 2022), "PepsiCo")
    t0 = time.time()
    status, answer = call(base, "/v1/questions", {"question": f"What was {company}'s total net revenue in fiscal 2022?"})
    print(f"question: HTTP {status} in {time.time() - t0:.1f} s: {json.dumps(answer)[:600]}")
    claims = answer.get("claims") or [] if isinstance(answer, dict) else []
    checks["answers_with_a_citation"] = status == 200 and answer.get("status") == "answered" and bool(claims and claims[0]["citations"])
    checks["stored_answers_need_a_key"] = call(base, "/v1/answers/1")[0] == 401
    checks["uploads_need_a_key"] = call(base, "/v1/documents", {"x": 1})[0] in (401, 422)
    print(json.dumps(checks, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
