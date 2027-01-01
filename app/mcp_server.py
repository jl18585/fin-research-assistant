"""The assistant as tools for an MCP client (Claude Desktop, Claude Code, an IDE).

    pip install "mcp>=2,<3"
    FRA_BASE_URL=http://127.0.0.1:8000 FRA_API_KEY=local-dev-key python -m app.mcp_server

Speaks MCP over stdio and calls the HTTP API, so the same server works against a local stack and a
deployed one, and the API's checks (validation, limits, keys) apply to both.  FRA_API_KEY may be
left out against a public demo.

Four read-only tools.  `ask_filings` returns the validated answer: an MCP client gets the same
guarantees as the web interface.  `search_filings` and `read_passage` call no model on the server;
they let the client's own model read the source.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Annotated, Any, Callable, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

Call = Callable[[str, str, dict[str, Any] | None], dict[str, Any]]
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def http_call(base: str, key: str | None, timeout: float = 180.0) -> Call:
    def call(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", **({"X-API-Key": key} if key else {})}
        req = urllib.request.Request(base.rstrip("/") + path, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            # the API's own message says what to do (wrong key, rate limit, model down); pass it on
            try:
                error = json.loads(err.read()).get("error") or {}
            except ValueError:
                error = {}
            raise ToolError(f"{error.get('code', 'http_error')}: {error.get('message') or f'HTTP {err.code}'}") from err
        except (OSError, ValueError) as err:
            raise ToolError(f"the service at {base} cannot be reached ({type(err).__name__})") from err
    return call


def build_server(call: Call) -> MCPServer:
    mcp = MCPServer("fin-research-assistant", version="0.5.0", instructions=(
        "Answers questions about the 10-K and 10-Q filings in one fixed collection. Call list_filings first to see which "
        "companies and periods it has. An abstained answer means the evidence was not found: report that, do not guess."))

    @mcp.tool(annotations=READ_ONLY)
    def list_filings(company: Annotated[str | None, Field(description="part of a company name, or a ticker")] = None) -> dict[str, Any]:
        """List the filings that can be asked about: company, ticker, form, fiscal year and period."""
        docs = call("GET", "/v1/documents", None)["documents"]
        if company:
            want = company.casefold().strip()
            docs = [d for d in docs if want in d["company"].casefold() or want == d["ticker"].casefold()]
        return {"count": len(docs), "filings": docs}

    @mcp.tool(annotations=READ_ONLY)
    def ask_filings(
        question: Annotated[str, Field(description="name the company and the fiscal year or quarter", max_length=1000)],
        orchestration: Annotated[Literal["fixed", "agent"], Field(description="agent: for questions over several filings")] = "fixed",
    ) -> dict[str, Any]:
        """Answer a question from the filings. Every claim carries a verbatim quote and the passage it comes from; every
        computed number carries its calculation. Status 'abstained' means the filings do not support an answer."""
        out = call("POST", "/v1/questions", {"question": question, "orchestration": orchestration})
        return {k: out.get(k) for k in ("status", "answer", "claims", "calculations", "abstain_reason", "sources")}

    @mcp.tool(annotations=READ_ONLY)
    def search_filings(
        query: Annotated[str, Field(description="what to look for; a company and year in it narrow the search", max_length=1000)],
        limit: Annotated[int, Field(ge=1, le=20)] = 5,
    ) -> dict[str, Any]:
        """Find passages in the filings without asking a model. Long passages are cut; read_passage gives the whole text."""
        return call("POST", "/v1/search", {"query": query, "limit": limit})

    @mcp.tool(annotations=READ_ONLY)
    def read_passage(chunk_id: Annotated[int, Field(description="a chunk_id from search_filings, or a citation of ask_filings")]) -> dict[str, Any]:
        """The full text of one passage, with its filing, section and SEC link."""
        return call("GET", f"/v1/passages/{chunk_id}", None)

    return mcp


def main() -> None:
    build_server(http_call(os.environ.get("FRA_BASE_URL", "http://127.0.0.1:8000"), os.environ.get("FRA_API_KEY"))).run("stdio")


if __name__ == "__main__":
    main()
