"""Model clients behind one small interface, so orchestration and tests do not
depend on a provider SDK.

`AnthropicClient` talks to the Messages API over HTTPS with the standard
library.  Claude Haiku 5.5 rejects non-default sampling parameters and thinks
adaptively by default, so no temperature is sent and the answer is read from
the `text` content blocks, never from "the first block".
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Protocol

# USD per million tokens (input, output).  Source and date in docs/model-choice.md.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),        # prompts up to 100k tokens
}


@dataclass
class LLMResponse:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    stop_reason: str | None = None
    attempts: int = 1

    @property
    def cost_usd(self) -> float | None:
        price = PRICES.get(self.model)
        if price is None:
            return None
        return (self.tokens_in * price[0] + self.tokens_out * price[1]) / 1_000_000


class LLMError(RuntimeError):
    """The model call failed for good (after retries, or with an error that a
    retry cannot fix).  `kind`: timeout | rate_limit | server | client | bad_response."""

    def __init__(self, kind: str, message: str, attempts: int = 1):
        super().__init__(f"{kind}: {message}")
        self.kind = kind
        self.attempts = attempts


class LLMClient(Protocol):
    model: str

    def complete(self, system: str, user: str, *, max_tokens: int = 4000) -> LLMResponse: ...


Transport = Callable[[str, dict[str, str], bytes, float], tuple[int, dict[str, str], bytes]]


def _urllib_transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:      # noqa: S310 - fixed https endpoint
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, exc.read()


class AnthropicClient:
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, model: str = "claude-haiku-5-5", *, api_key: str | None = None, effort: str | None = None,
                 timeout: float = 120.0, max_attempts: int = 4, transport: Transport = _urllib_transport,
                 sleep: Callable[[float], None] = time.sleep):
        self.model = model
        key = api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY", "")
        # a key pasted into a secrets form often carries a trailing newline or quotes
        self._key = key.strip().strip("\"'").strip()
        if not self._key:
            raise LLMError("client", "ANTHROPIC_API_KEY is not set")
        self.effort = effort
        self.timeout = timeout
        self.max_attempts = max_attempts
        self._transport = transport
        self._sleep = sleep

    def complete(self, system: str, user: str, *, max_tokens: int = 4000) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if self.effort:
            payload["output_config"] = {"effort": self.effort}
        body = json.dumps(payload).encode("utf-8")
        headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        t0 = time.perf_counter()
        last: tuple[str, str] = ("server", "no attempt made")
        for attempt in range(1, self.max_attempts + 1):
            try:
                status, resp_headers, raw = self._transport(self.URL, headers, body, self.timeout)
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
                last = ("timeout", f"{type(exc).__name__}: {exc}")
                status, resp_headers, raw = 0, {}, b""
            if status == 200:
                try:
                    data = json.loads(raw)
                    text = "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
                    usage = data["usage"]
                    return LLMResponse(
                        text=text, model=data.get("model", self.model), tokens_in=int(usage["input_tokens"]),
                        tokens_out=int(usage["output_tokens"]),
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        stop_reason=data.get("stop_reason"), attempts=attempt)
                except (KeyError, TypeError, ValueError, AttributeError) as exc:
                    raise LLMError("bad_response", f"unexpected response shape: {exc}", attempt) from exc
            if status in (429, 529):
                last = ("rate_limit", f"HTTP {status}")
            elif status >= 500:
                last = ("server", f"HTTP {status}")
            elif status != 0:
                # 4xx other than 429: the request itself is wrong; retrying cannot help
                detail = raw[:300].decode("utf-8", "replace")
                raise LLMError("client", f"HTTP {status}: {detail}", attempt)
            if attempt < self.max_attempts:
                retry_after = {k.lower(): v for k, v in resp_headers.items()}.get("retry-after")
                try:
                    delay = min(float(retry_after), 30.0) if retry_after else min(2.0 ** attempt, 20.0)
                except ValueError:
                    delay = min(2.0 ** attempt, 20.0)
                self._sleep(delay)
        raise LLMError(last[0], f"{last[1]} after {self.max_attempts} attempts", self.max_attempts)


class ScriptedClient:
    """Test double: returns queued replies (a str, or an Exception to raise)."""

    def __init__(self, replies: list[Any], model: str = "scripted"):
        self.model = model
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, *, max_tokens: int = 4000) -> LLMResponse:
        self.calls.append((system, user))
        if not self.replies:
            raise LLMError("server", "no scripted reply left")
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResponse(text=r, model=self.model, tokens_in=len(user) // 4, tokens_out=len(r) // 4, latency_ms=1)
