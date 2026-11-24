"""Run the load test described by runs/service/request.json against the compose stack.

    python loadtest/drive.py --request runs/service/request.json --raw /path/to/corpus-raw --out OUTDIR

The request names the companies to seed, the concurrency levels, the seconds per level, the
environment common to all variants, and the variants (each a name and the environment that differs).
The stack is brought up once and seeded through the API; for each variant the API and the worker are
recreated with that variant's environment on the same database, and loadtest/run_load.py is run.
Variants therefore run on the same machine, one after the other, on the same data.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sh(cmd: list[str], env: dict[str, str] | None = None, check: bool = True) -> int:
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, cwd=ROOT, env={**os.environ, **(env or {})})
    if check and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", default="runs/service/request.json")
    ap.add_argument("--raw", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    req = json.loads(Path(args.request).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    base, key = "http://127.0.0.1:8000", "local-dev-key"
    common = {k: str(v) for k, v in (req.get("env") or {}).items()}
    tickers = [str(t) for t in req["tickers"]]
    machine = {"cpus": os.cpu_count(), "meminfo": Path("/proc/meminfo").read_text().splitlines()[0] if Path("/proc/meminfo").exists() else None,
               "docker": subprocess.run(["docker", "--version"], capture_output=True, text=True).stdout.strip()}
    summary: dict[str, object] = {"request": req, "machine": machine, "variants": []}

    first = True
    for variant in req["variants"]:
        env = {**common, **{k: str(v) for k, v in (variant.get("env") or {}).items()}}
        t0 = time.time()
        sh(["docker", "compose", "up", "-d", "--wait"] + (["--build"] if first else []), env)
        up_seconds = round(time.time() - t0, 1)
        if first:
            sh([sys.executable, "loadtest/seed.py", "--base", base, "--key", key, "--raw", args.raw, "--tickers", *tickers,
                "--out", str(out / "seed.json")])
            first = False
        name = str(variant["name"])
        sh([sys.executable, "loadtest/run_load.py", "--base", base, "--key", key, "--tickers", *tickers,
            "--levels", *[str(n) for n in req.get("levels", [1, 5, 10, 20, 50])], "--seconds", str(req.get("seconds", 120)),
            "--label", name, "--out", str(out / f"load_{name}.json")], check=False)
        logs = subprocess.run(["docker", "compose", "logs", "--no-color", "api"], cwd=ROOT, capture_output=True, text=True).stdout
        (out / f"api_log_tail_{name}.txt").write_text("\n".join(logs.splitlines()[-200:]) + "\n")
        report = json.loads((out / f"load_{name}.json").read_text()) if (out / f"load_{name}.json").exists() else {"levels": []}
        summary["variants"].append({       # type: ignore[union-attr]
            "name": name, "env": env, "compose_up_seconds": up_seconds,
            "levels": [{k: v for k, v in level.items() if k != "samples"} for level in report["levels"]]})
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    sh(["docker", "compose", "down", "-v"], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
