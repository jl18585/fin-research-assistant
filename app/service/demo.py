"""What protects a public demo: a per-visitor rate limit and a daily spending cap.

Both apply only to visitors without an API key.  The spending cap is computed from the stored
answers, so a restart does not reset it.  It is checked after the answer cache and before the first
model call: repeated questions keep working when the day's budget is used up.  Questions already
running when the cap is reached are finished, so the cap can be exceeded by the cost of those few.

The rate limit lives in the process.  With several API processes each one counts on its own.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from app.db.client import Database
from app.llm.client import PRICES
from app.service.questions import QuestionRejected

PUBLIC = "public"


class RateLimiter:
    """At most `limit` calls per `window` seconds for each key (sliding window)."""

    def __init__(self, limit: int, window: float = 60.0, *, clock: Callable[[], float] = time.monotonic,
                 max_keys: int = 10_000):
        self.limit, self.window, self._clock, self._max_keys = limit, window, clock, max_keys
        self._calls: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """0.0 when the call is allowed (and counted), otherwise the seconds to wait."""
        if self.limit <= 0:
            return 0.0
        now = self._clock()
        with self._lock:
            if key not in self._calls and len(self._calls) >= self._max_keys:
                self._calls = {k: d for k, d in self._calls.items() if d and d[-1] > now - self.window}
                if len(self._calls) >= self._max_keys:        # a flood of new addresses: refuse, do not grow
                    return self.window
            calls = self._calls.setdefault(key, deque())
            while calls and calls[0] <= now - self.window:
                calls.popleft()
            if len(calls) >= self.limit:
                return max(self.window - (now - calls[0]), 0.001)
            calls.append(now)
            return 0.0


def client_address(peer: str | None, forwarded_for: str | None, proxies: int) -> str:
    """The visitor's address.  Each trusted proxy appends the address it saw to X-Forwarded-For, so
    with n proxies the n-th entry from the right is the visitor; anything further left was sent by
    the visitor and proves nothing."""
    hops = [h.strip() for h in (forwarded_for or "").split(",") if h.strip()]
    if proxies > 0 and len(hops) >= proxies:
        return hops[-proxies]
    return peer or "unknown"


def require_price(model: str) -> None:
    """A model without a known price costs "nothing" in the books, and the cap would never be reached."""
    if model not in PRICES and not model.startswith("stub"):
        raise ValueError(f"FRA_PUBLIC_DEMO needs the price of {model!r} in app/llm/client.py PRICES")


def spent_today(db: Database) -> float:
    rows = db.query("SELECT coalesce(sum(cost), 0)::float8 AS usd FROM answers WHERE asked_by = 'public' "
                    "AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'")
    return float(rows[0]["usd"])


def require_budget(db: Database, cap_usd: float) -> None:
    if spent_today(db) >= cap_usd:
        raise QuestionRejected("demo_budget_used_up", "today's budget of this demo is used up; questions that were "
                               "answered before still work, new ones will again after 00:00 UTC", 429)
