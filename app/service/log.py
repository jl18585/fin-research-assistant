"""Structured logs: one JSON object per line, with the request id carried through the API call,
the job it queues and the model calls made for it (plan A6, task 5)."""

from __future__ import annotations

import contextlib
import contextvars
import json
import sys
import time
from typing import Any, Iterator, TextIO

_context: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("fra_log_context", default={})
_stream: TextIO | None = None       # None: sys.stdout at the time of the call


def set_stream(stream: TextIO | None) -> None:
    global _stream
    _stream = stream


@contextlib.contextmanager
def bind(**fields: Any) -> Iterator[None]:
    """Add fields (request_id, user, job_id) to every log line written inside the block."""
    token = _context.set({**_context.get(), **{k: v for k, v in fields.items() if v is not None}})
    try:
        yield
    finally:
        _context.reset(token)


def current(name: str) -> Any:
    return _context.get().get(name)


def log(event: str, **fields: Any) -> None:
    record = {"ts": round(time.time(), 3), "event": event, **_context.get(), **fields}
    out = _stream or sys.stdout
    out.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    out.flush()
