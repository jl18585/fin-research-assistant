"""The MCP server, driven by the SDK's client: in memory with a stand-in API, and as a real stdio process."""

import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytest.importorskip("mcp.server.mcpserver")

from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters  # noqa: E402

from app.mcp_server import build_server, http_call  # noqa: E402

DOCS = [{"doc_key": "AMD_2022_10K", "company": "Advanced Micro Devices", "ticker": "AMD"},
        {"doc_key": "PEPSICO_2022_10K", "company": "PepsiCo", "ticker": "PEP"}]


def _run(server, *calls):
    async def go():
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            return tools, [await client.call_tool(name, args) for name, args in calls]
    return asyncio.run(go())


def test_tools_are_described_and_read_only():
    tools, _ = _run(build_server(lambda *a: {}))
    assert {t.name for t in tools} == {"list_filings", "ask_filings", "search_filings", "read_passage"}
    for t in tools:
        assert t.description and t.annotations.read_only_hint is True


def test_calls_reach_the_right_endpoints():
    seen = []

    def call(method, path, body):
        seen.append((method, path, body))
        if path == "/v1/documents":
            return {"documents": DOCS}
        return {"status": "answered", "answer": "$23.6 billion", "claims": [], "id": 7, "cached": False}
    _, (listed, asked, _, _) = _run(
        build_server(call), ("list_filings", {"company": "amd"}), ("ask_filings", {"question": "AMD revenue 2022?"}),
        ("search_filings", {"query": "revenue"}), ("read_passage", {"chunk_id": 12}))
    assert listed.structured_content["count"] == 1 and listed.structured_content["filings"][0]["ticker"] == "AMD"
    assert asked.structured_content["answer"] == "$23.6 billion" and "id" not in asked.structured_content
    assert seen == [("GET", "/v1/documents", None),
                    ("POST", "/v1/questions", {"question": "AMD revenue 2022?", "orchestration": "fixed"}),
                    ("POST", "/v1/search", {"query": "revenue", "limit": 5}), ("GET", "/v1/passages/12", None)]


def test_bad_arguments_never_reach_the_api():
    def call(*a):
        raise AssertionError("called")
    _, results = _run(build_server(call), ("search_filings", {"query": "x", "limit": 99}), ("read_passage", {"chunk_id": "../answers/1"}),
                      ("ask_filings", {"question": "x", "orchestration": "magic"}))
    assert all(r.is_error for r in results)


class _Api(BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("X-API-Key") == "k"
        body = json.dumps({"documents": DOCS} if ok else {"error": {"code": "unauthorized", "message": "a valid API key is required"}}).encode()
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def api():
    server = HTTPServer(("127.0.0.1", 0), _Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_the_process_speaks_mcp_over_stdio_and_sends_the_key(api):
    env = {**os.environ, "FRA_BASE_URL": api, "FRA_API_KEY": "k", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    _, (r,) = _run(StdioServerParameters(command=sys.executable, args=["-m", "app.mcp_server"], env=env), ("list_filings", {}))
    assert not r.is_error and r.structured_content["count"] == 2


def test_api_errors_reach_the_client_in_words(api, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    _, (denied,) = _run(build_server(http_call(api, "wrong")), ("list_filings", {}))
    assert denied.is_error and "unauthorized: a valid API key is required" in denied.content[0].text
    _, (down,) = _run(build_server(http_call("http://127.0.0.1:9", None)), ("list_filings", {}))
    assert down.is_error and "cannot be reached" in down.content[0].text
