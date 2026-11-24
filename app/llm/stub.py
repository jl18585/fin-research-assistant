"""A stand-in for the model that needs no network and costs nothing.

`ExtractiveStub` reads the excerpts in the prompt and answers with one sentence quoted from the
excerpt that shares the most words with the question, cited to that excerpt - or abstains when
there are no excerpts.  The reply is a valid answer object, so it goes through the same parsing
and the same validator as a real model's.  It says nothing about answer quality; it exists so that
the service can be exercised end to end, load-tested with a fixed model latency (plan A7: "a
simulated model with a fixed delay, to separate the system's own overhead from the model's"), and
made to fail on purpose.

    FRA_LLM=stub              the stub
    FRA_STUB_DELAY_MS=800     fixed latency per call
    FRA_STUB_FAIL=timeout     every call fails: timeout | rate_limit | server | bad_json
"""

from __future__ import annotations

import json
import re
import time
from typing import Callable

from app.llm.client import LLMError, LLMResponse, joined

_CHUNK = re.compile(r'<chunk id="(\d+)"[^>]*\btype="(\w+)"[^>]*>\n(.*?)\n</chunk>', re.DOTALL)
_QUESTION = re.compile(r"\n\nQuestion: (.*?)(?:\n\n|\Z)", re.DOTALL)
_WORD = re.compile(r"[a-z0-9]{3,}")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.split()) >= 6]


class ExtractiveStub:
    model = "stub-extractive"

    def __init__(self, *, delay_seconds: float = 0.0, fail: str | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.delay_seconds, self.fail, self._sleep = delay_seconds, fail, sleep
        self.calls = 0

    def complete(self, system: str, user: str | list[str], *, max_tokens: int = 4000) -> LLMResponse:
        self.calls += 1
        prompt = joined(user)
        if self.delay_seconds:
            self._sleep(self.delay_seconds)
        if self.fail in ("timeout", "rate_limit", "server"):
            raise LLMError(self.fail, "injected by FRA_STUB_FAIL", 1)
        text = "this is not JSON" if self.fail == "bad_json" else json.dumps(self._answer(prompt))
        return LLMResponse(text=text, model=self.model, tokens_in=len(prompt) // 4, tokens_out=len(text) // 4,
                           latency_ms=int(self.delay_seconds * 1000))

    @staticmethod
    def _answer(prompt: str) -> dict[str, object]:
        m = _QUESTION.search(prompt)
        wanted = set(_WORD.findall((m.group(1) if m else "").casefold()))
        best: tuple[int, str, str] | None = None
        for chunk_id, kind, body in _CHUNK.findall(prompt):
            if kind != "text":
                continue
            for sentence in _sentences(body):
                score = len(wanted & set(_WORD.findall(sentence.casefold())))
                if best is None or score > best[0]:
                    best = (score, chunk_id, sentence)
        if best is None or best[0] == 0:
            return {"status": "abstained", "answer": "", "claims": [], "calculations": [],
                    "abstain_reason": "no excerpt shares a word with the question"}
        _, chunk_id, sentence = best
        return {"status": "answered", "answer": sentence, "calculations": [], "abstain_reason": None,
                "claims": [{"text": sentence, "citations": [chunk_id], "quote": sentence}]}
