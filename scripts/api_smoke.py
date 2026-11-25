"""Twenty questions through the API and through the pipeline directly: the service must not change
an answer (V4-6), and every answer it serves must have passed validation (plan A6, CI smoke).

    python scripts/api_smoke.py --tickers PEP VZ [--base http://127.0.0.1:8000] [--key local-dev-key]
    python scripts/api_smoke.py --direct < questions.json        # inside the api container

The model is whatever the stack runs with; in CI that is the deterministic stub, so the two paths
get the same replies and any difference comes from the service layer.  The stub says nothing about
answer quality: this smoke checks the plumbing (status, answer text, claims, citations, validation),
not correctness.  Quality is measured by the evaluation runs with the real model.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _view(status: str, answer: str, claims: list[dict[str, Any]], calculations: list[dict[str, Any]]) -> dict[str, Any]:
    return {"status": status, "answer": answer,
            "claims": [{"text": c.get("text"), "citations": [str(x) for x in c.get("citations", [])], "quote": c.get("quote")}
                       for c in claims],
            "calculations": [c.get("display") for c in calculations]}


def direct() -> int:
    from app.db.client import connect
    from app.orchestration.fixed_pipeline import answer_question
    from app.retrieval.keyword import load_companies
    from app.service.questions import check_question
    from app.service.runtime import Settings, make_runtimes
    settings = Settings.from_env()
    rt = make_runtimes(settings)["fixed"]
    db = connect(settings.database_url)
    companies = load_companies(db)
    out = {}
    for q in json.load(sys.stdin):
        res = answer_question(db, rt.llm, check_question(q["question"]), rt.config, companies, rt.embedder, rt.expander)
        out[q["id"]] = {**_view(res.status, res.answer if res.status != "failed" else "", res.claims, res.calculations),
                        "validated": res.validated}
    json.dump(out, sys.stdout)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--direct", action="store_true")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default="local-dev-key")
    ap.add_argument("--tickers", nargs="+", default=["PEP", "VZ"])
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.direct:
        return direct()
    from loadtest.run_load import load_questions
    from scripts.e2e_http import Client
    questions = load_questions(args.tickers, args.n)
    client = Client(args.base, args.key)
    via_api: dict[str, Any] = {}
    http: dict[str, int] = {}
    for q in questions:
        status, body, _ = client.ask(q["question"])
        http[q["id"]] = status
        via_api[q["id"]] = _view(str(body.get("status")), body.get("answer", ""), body.get("claims") or [],
                                 body.get("calculations") or [])
    proc = subprocess.run(["docker", "compose", "exec", "-T", "api", "python", "scripts/api_smoke.py", "--direct"],
                          input=json.dumps(questions), capture_output=True, text=True, cwd=ROOT)
    if proc.returncode != 0:
        print(proc.stderr[-3000:], file=sys.stderr)
        return 1
    directly = json.loads(proc.stdout[proc.stdout.index("{"):])
    same = [q["id"] for q in questions if via_api[q["id"]] == {k: v for k, v in directly[q["id"]].items() if k != "validated"}]
    answered = [q["id"] for q in questions if via_api[q["id"]]["status"] == "answered"]
    cited = [i for i in answered if via_api[i]["claims"] and all(c["citations"] and c["quote"] for c in via_api[i]["claims"])]
    report = {
        "questions": len(questions), "http_200": sum(1 for s in http.values() if s == 200),
        "same_through_api_and_directly": len(same), "different": [q["id"] for q in questions if q["id"] not in same],
        "statuses": {s: sum(1 for v in via_api.values() if v["status"] == s) for s in ("answered", "abstained", "failed")},
        "answered_with_cited_and_quoted_claims": f"{len(cited)}/{len(answered)}",
        "answered_and_validated_directly": f"{sum(1 for i in answered if directly[i]['validated'])}/{len(answered)}",
    }
    report["ok"] = (report["http_200"] == len(questions) and len(same) == len(questions) and len(cited) == len(answered)
                    and report["statuses"]["failed"] == 0 and len(answered) >= len(questions) // 2)
    print(json.dumps(report, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps({**report, "via_api": via_api}, indent=1) + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
