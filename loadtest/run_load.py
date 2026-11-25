"""Closed-loop load on POST /v1/questions (plan A7), standard library only.

    python loadtest/run_load.py --base http://127.0.0.1:8000 --key local-dev-key --tickers PEP VZ AMD \
        --levels 1 5 10 20 50 --seconds 120 --out load.json

N users each send a question, wait for the reply, and send the next; the questions are the
answerable test-set questions about the seeded companies, 30 of them, taken in turn.  Per level:
throughput (replies per second over the level's duration), latency percentiles from every reply,
the error rate (anything that is not HTTP 200), and the mean of the service's own timing segments
(the Server-Timing header).  Raw latencies are kept in the output so the percentiles can be
recomputed.

The plan names Locust.  This script is used instead: the model is the same (closed loop, fixed
number of users), it needs nothing installed, and it keeps every sample.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.e2e_http import Client    # noqa: E402


def load_questions(tickers: list[str], n: int) -> list[dict[str, str]]:
    want, out = set(tickers), []
    for name in ("v1", "v2", "v3"):
        for line in (ROOT / "eval" / "testset" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            q = json.loads(line) if line.strip() else None
            if q and q.get("answerable", True) and q.get("companies") and set(q["companies"]) <= want:
                out.append({"id": q["id"], "question": q["question"]})
    # spread over the three sets instead of taking the first n of one
    step = max(len(out) // n, 1)
    return out[::step][:n]


def percentile(sorted_values: list[float], p: float) -> float | None:
    if not sorted_values:
        return None
    k = (len(sorted_values) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def run_level(client: Client, questions: list[dict[str, str]], users: int, seconds: float,
              budget: list[int] | None = None) -> dict[str, Any]:
    """budget: [requests left]; shared across levels, so a run with a paid model has a hard ceiling."""
    lock, samples, counter = threading.Lock(), [], [0]
    stop_at = time.time() + seconds

    def user() -> None:
        while time.time() < stop_at:
            with lock:
                if budget is not None:
                    if budget[0] <= 0:
                        return
                    budget[0] -= 1
                q = questions[counter[0] % len(questions)]
                counter[0] += 1
            t0 = time.time()
            try:
                status, body, headers = client.ask(q["question"])
                timing = {}
                for part in {k.lower(): v for k, v in headers.items()}.get("server-timing", "").split(","):
                    name, _, dur = part.strip().partition(";dur=")
                    if dur:
                        timing[name] = float(dur)
                sample = {"t": t0, "s": time.time() - t0, "http": status, "status": body.get("status"),
                          "error": (body.get("error") or {}).get("code"), "timing": timing}
            except Exception as exc:               # connection refused, reset, timed out
                sample = {"t": t0, "s": time.time() - t0, "http": 0, "status": None, "error": type(exc).__name__, "timing": {}}
            with lock:
                samples.append(sample)

    threads = [threading.Thread(target=user, daemon=True) for _ in range(users)]
    started = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 240)
    wall = time.time() - started
    ok = [s for s in samples if s["http"] == 200]
    lat = sorted(s["s"] for s in ok)
    segments: dict[str, list[float]] = {}
    for s in ok:
        for k, v in s["timing"].items():
            segments.setdefault(k, []).append(v)
    errors: dict[str, int] = {}
    for s in samples:
        if s["http"] != 200:
            key = f"{s['http']} {s['error']}"
            errors[key] = errors.get(key, 0) + 1
    statuses: dict[str, int] = {}
    for s in ok:
        statuses[str(s["status"])] = statuses.get(str(s["status"]), 0) + 1
    return {
        "users": users, "seconds": round(wall, 1), "requests": len(samples), "ok": len(ok),
        "error_rate": round((len(samples) - len(ok)) / len(samples), 4) if samples else None, "errors": errors,
        "throughput_rps": round(len(ok) / seconds, 3), "statuses": statuses,
        "latency_s": {"p50": percentile(lat, 0.50), "p95": percentile(lat, 0.95), "p99": percentile(lat, 0.99),
                      "max": lat[-1] if lat else None, "mean": statistics.fmean(lat) if lat else None},
        "segments_mean_ms": {k: round(statistics.fmean(v), 1) for k, v in sorted(segments.items())},
        "samples": [[round(s["t"] - started, 3), round(s["s"], 4), s["http"]] for s in samples],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default="local-dev-key")
    ap.add_argument("--tickers", nargs="+", required=True)
    ap.add_argument("--questions", type=int, default=30)
    ap.add_argument("--levels", nargs="+", type=int, default=[1, 5, 10, 20, 50])
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--pause", type=float, default=5.0)
    ap.add_argument("--label", default="")
    ap.add_argument("--max-requests", type=int, help="stop sending when this many requests were sent in all (paid model)")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()
    client = Client(args.base, args.key)
    questions = load_questions(args.tickers, args.questions)
    if len(questions) < 5:
        print("too few questions for these companies", file=sys.stderr)
        return 1
    budget = [args.max_requests] if args.max_requests else None
    status, warm = None, {}
    if not args.no_warmup:
        status, warm, _ = client.ask(questions[0]["question"])             # one request before the clock starts
    report: dict[str, Any] = {"label": args.label, "base": args.base, "cpus": os.cpu_count(), "questions": len(questions),
                              "question_ids": [q["id"] for q in questions], "warmup": {"http": status, "status": warm.get("status")},
                              "levels": []}
    print(f"{'users':>5} {'req':>6} {'ok':>6} {'err%':>6} {'rps':>7} {'p50 s':>7} {'p95 s':>7} {'max s':>7}  segments (mean ms)")
    for users in args.levels:
        level = run_level(client, questions, users, args.seconds, budget)
        report["levels"].append(level)
        lat = level["latency_s"]
        fmt = lambda v: "   -   " if v is None else f"{v:7.2f}"     # noqa: E731
        print(f"{users:5d} {level['requests']:6d} {level['ok']:6d} {100 * (level['error_rate'] or 0):6.2f} "
              f"{level['throughput_rps']:7.2f} {fmt(lat['p50'])} {fmt(lat['p95'])} {fmt(lat['max'])}  {level['segments_mean_ms']}"
              + (f"  errors={level['errors']}" if level["errors"] else ""), flush=True)
        time.sleep(args.pause)
    report["requests_left_in_budget"] = budget[0] if budget is not None else None
    if args.out:
        Path(args.out).write_text(json.dumps(report) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
