"""A stand-in for the model's HTTP endpoint, for fault injection (plan A7).

    python loadtest/fake_model.py [--port 9000]

POST /v1/messages answers in the shape of the real endpoint, with the reply the extractive stub
would give (app/llm/stub.py), so the service's real HTTP client, its timeout and its retries are
what is being exercised.  POST /mode {"mode": ...} switches the behaviour:

    ok      answer at once
    hang    accept the request and never answer (the client's timeout has to end it)
    429     rate limited
    500     server error
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.llm.stub import ExtractiveStub    # noqa: E402

STATE = {"mode": "ok", "calls": 0}
RELEASE = threading.Event()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # type: ignore[no-untyped-def]
        pass

    def _send(self, status: int, body: dict) -> None:  # type: ignore[type-arg]
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self._send(200, STATE)

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers.get("content-length", "0"))) or b"{}")
        if self.path == "/mode":
            STATE["mode"] = str(payload.get("mode", "ok"))
            RELEASE.set()                          # let go of the requests that were left hanging
            RELEASE.clear()
            self._send(200, STATE)
            return
        STATE["calls"] += 1
        mode = STATE["mode"]
        if mode == "hang":
            RELEASE.wait(timeout=600)
            return                                 # close without a reply
        if mode in ("429", "500"):
            self._send(int(mode), {"type": "error", "error": {"type": "injected", "message": f"injected {mode}"}})
            return
        parts = payload.get("messages", [{}])[-1].get("content", "")
        prompt = parts if isinstance(parts, str) else "".join(p.get("text", "") for p in parts)
        text = json.dumps(ExtractiveStub._answer(prompt))
        self._send(200, {"type": "message", "model": "fake-model", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": text}],
                         "usage": {"input_tokens": len(prompt) // 4, "output_tokens": len(text) // 4}})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9000)
    args = ap.parse_args()
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
