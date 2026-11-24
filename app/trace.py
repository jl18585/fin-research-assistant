"""Where the time of one question goes (plan A7, tracing).

`span(name)` times a block.  Times are exclusive: a span's own time does not include the spans
opened inside it, so the segments of a request add up to the traced total.  The names used:

    parse     reading company, period and report type out of the question
    retrieve  ranking in PostgreSQL (full text, vectors, fusion), loading the chunks
    rerank    second-stage re-scoring, when the configuration has one
    model     calls to the language model (query variants, plan, answer, rewrite)
    tool      the calculation tool
    validate  checking citations, quotes and numbers

When the OpenTelemetry API is importable each span is also an OpenTelemetry span (a no-op unless
the process has configured an SDK and an exporter), so the same instrumentation feeds a tracing
backend without a second set of hooks.  Outside `collect()` a span costs two clock reads.
"""

from __future__ import annotations

import contextlib
import contextvars
import time
from typing import Any, Iterator

SEGMENTS = ("parse", "retrieve", "rerank", "model", "tool", "validate")

try:                                              # optional: the API package alone is enough
    from opentelemetry import trace as _otel
    _tracer: Any = _otel.get_tracer("fin-research-assistant")
except Exception:                                 # pragma: no cover - depends on the environment
    _tracer = None

_state: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("fra_trace", default=None)


@contextlib.contextmanager
def collect() -> Iterator[dict[str, float]]:
    """Collect span times (milliseconds, by name) for the block; also counts spans in "_n"."""
    totals: dict[str, float] = {}
    token = _state.set({"totals": totals, "stack": []})
    try:
        yield totals
    finally:
        _state.reset(token)


@contextlib.contextmanager
def span(name: str) -> Iterator[None]:
    state = _state.get()
    otel = _tracer.start_as_current_span(name) if _tracer is not None else contextlib.nullcontext()
    if state is None:
        with otel:
            yield
        return
    frame = [0.0]                                  # time spent in spans opened inside this one
    state["stack"].append(frame)
    t0 = time.perf_counter()
    try:
        with otel:
            yield
    finally:
        elapsed = (time.perf_counter() - t0) * 1000.0
        state["stack"].pop()
        if state["stack"]:
            state["stack"][-1][0] += elapsed
        totals = state["totals"]
        totals[name] = totals.get(name, 0.0) + elapsed - frame[0]
        totals["_n_" + name] = totals.get("_n_" + name, 0) + 1


def rounded(totals: dict[str, float]) -> dict[str, Any]:
    """{"ms": {segment: milliseconds}, "calls": {segment: count}} for storing and reporting."""
    return {"ms": {k: round(v, 1) for k, v in totals.items() if not k.startswith("_n_")},
            "calls": {k[3:]: int(v) for k, v in totals.items() if k.startswith("_n_")}}
