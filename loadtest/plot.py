"""Draw the README charts from a load-test result directory (ci-results branch, v4-load/<run>/).

    python loadtest/plot.py /path/to/v4-load/<run>/ [--out docs/img]

Needs matplotlib.  Variant names 'unnest' and 'terms' are the before and after of the BM25 change.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt    # noqa: E402

NAMES = {"unnest": "before: BM25 unpacks each chunk's word list", "terms": "after: BM25 reads stored term counts"}
COLORS = {"unnest": "#b0452c", "terms": "#1f6f8b"}
SEGMENTS = ("parse", "retrieve", "rerank", "model", "tool", "validate")
SEGMENT_COLORS = {"parse": "#8c8c8c", "retrieve": "#1f6f8b", "rerank": "#6aa84f", "model": "#d9a441", "tool": "#8e63a8",
                  "validate": "#b0452c", "other": "#cfcfcf"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--out", default="docs/img")
    args = ap.parse_args()
    summary = json.loads((Path(args.run) / "summary.json").read_text())
    variants = {v["name"]: v["levels"] for v in summary["variants"]}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    for name, levels in variants.items():
        users = [lv["users"] for lv in levels]
        color, label = COLORS.get(name, None), NAMES.get(name, name)
        ax[0].plot(users, [lv["latency_s"]["p50"] for lv in levels], marker="o", color=color, label=label + " (p50)")
        ax[0].plot(users, [lv["latency_s"]["p95"] for lv in levels], marker="s", linestyle="--", color=color, label="p95")
        ax[1].plot(users, [lv["throughput_rps"] for lv in levels], marker="o", color=color, label=label)
    delay = float(summary["request"]["env"].get("FRA_STUB_DELAY_MS", 0)) / 1000
    ax[0].axhline(delay, color="gray", linewidth=0.8, linestyle=":")
    ax[0].text(30, delay + 0.12, f"model latency (fixed {delay:.1f} s)", fontsize=8, color="gray")
    ax[0].set(xlabel="concurrent users", ylabel="seconds per question", title="Latency")
    ax[1].set(xlabel="concurrent users", ylabel="questions answered per second", title="Throughput")
    for a in ax:
        a.grid(alpha=0.3)
        a.set_xticks([lv["users"] for lv in next(iter(variants.values()))])
        a.set_ylim(0)
        a.legend(fontsize=7.5)
    req = summary["request"]
    fig.suptitle(f"Load test: {summary['machine']['cpus']} vCPU runner, stub model, {len(req['tickers'])} companies' filings, "
                 f"30 questions, {req['seconds']} s per level, no errors", fontsize=9.5)
    fig.tight_layout()
    fig.savefig(out / "v4a-load.png", dpi=130)

    fig, ax = plt.subplots(figsize=(8.5, 2.4))
    for y, name in enumerate(variants):
        mean = variants[name][0]["segments_mean_ms"]
        parts = [(seg, mean.get(seg, 0.0)) for seg in SEGMENTS]
        parts.append(("other", max(mean["total"] - sum(v for _, v in parts), 0.0)))
        left = 0.0
        for seg, value in parts:
            ax.barh(y, value, left=left, color=SEGMENT_COLORS[seg], label=seg if y == 0 else None)
            if value > 25:
                ax.text(left + value / 2, y, f"{seg} {value:.0f} ms", ha="center", va="center", fontsize=8,
                        color="black" if seg == "model" else "white")
            left += value
        ax.text(left + 8, y, f"total {mean['total']:.0f} ms", va="center", fontsize=8)
    ax.set_yticks(range(len(variants)))
    ax.set_yticklabels(["before" if n == "unnest" else "after" if n == "terms" else n for n in variants])
    ax.set_xlabel(f"milliseconds (mean over the 1-user level; stub model with a fixed {delay * 1000:.0f} ms latency)")
    ax.set_xlim(0, 1050)
    ax.legend(ncol=7, fontsize=7, loc="upper center", bbox_to_anchor=(0.5, 1.32), frameon=False)
    fig.tight_layout()
    fig.savefig(out / "v4a-request-breakdown.png", dpi=130)
    print("wrote", out / "v4a-load.png", out / "v4a-request-breakdown.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
