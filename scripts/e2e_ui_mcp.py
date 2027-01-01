"""The two clients of the API against a running stack that has filings in it (loadtest/seed.py).

    python scripts/e2e_ui_mcp.py --base http://127.0.0.1:8000 --key local-dev-key

Web: open the page in Chrome, enter the key, ask, and check that the quoted words are marked in the
source passage.  MCP: start app/mcp_server.py as a client would and call all four tools.  Exits
non-zero when a check fails.  Needs playwright and mcp (2.x), and Google Chrome.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "What does PepsiCo say about its bottling operations in its 2022 10-K?"


def check_web(base: str, key: str) -> dict[str, bool]:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page()
        problems: list[str] = []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: problems.append(m.text) if "Content Security Policy" in m.text else None)
        page.goto(base)
        box = page.get_by_label("API key for this service")
        box.or_(page.get_by_label("Your question")).wait_for()
        if box.is_visible():
            box.fill(key)
            page.get_by_role("button", name="Open").click()
        page.get_by_label("Your question").fill(QUESTION)
        page.get_by_role("button", name="Ask").click()
        page.get_by_role("article", name="Answer").wait_for(timeout=60_000)
        marked = page.locator("aside mark, aside .quoted").first
        marked.wait_for(timeout=15_000)
        checks = {"web_answer_and_marked_quote": bool(marked.inner_text().strip()), "web_no_page_errors": not problems}
        browser.close()
    if problems:
        print(problems, file=sys.stderr)
    return checks


async def check_mcp(base: str, key: str) -> dict[str, bool]:
    server = StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], cwd=ROOT,
                                   env={**os.environ, "FRA_BASE_URL": base, "FRA_API_KEY": key})
    async with Client(server) as client:
        async def call(name: str, **args: Any) -> dict[str, Any]:
            result = await client.call_tool(name, args)
            if result.is_error:
                raise RuntimeError(f"{name}: {result.content}")
            return result.structured_content or {}
        listed = await call("list_filings", company="PEP")
        found = await call("search_filings", query="PepsiCo net revenue 2022", limit=3)
        passage = await call("read_passage", chunk_id=found["results"][0]["chunk_id"])
        answer = await call("ask_filings", question=QUESTION)
    quote = (answer.get("claims") or [{}])[0].get("quote", "")
    return {"mcp_lists_filings": listed["count"] > 0, "mcp_search_finds_passages": 0 < len(found["results"]) <= 3,
            "mcp_reads_a_passage": passage["text"].startswith(found["results"][0]["text"][:200]),
            "mcp_answers_with_a_quote": answer["status"] == "answered" and bool(quote)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--key", default="local-dev-key")
    args = ap.parse_args()
    checks = {**check_web(args.base, args.key), **asyncio.run(check_mcp(args.base, args.key))}
    print(json.dumps(checks, indent=1))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
