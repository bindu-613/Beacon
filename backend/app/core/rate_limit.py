"""In-process, per-client rate limiting for the public demo.

The demo runs a single API container, so the budget lives in memory: it only
needs to stop one client from hammering the server, not to enforce a shared
quota across replicas.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class Decision:
    """Outcome of one ``hit``: whether it fits the budget and how long to wait."""

    allowed: bool
    retry_after: int = 0


class SlidingWindowLimiter:
    """Counts hits per key inside a rolling window (default: 60 seconds)."""

    def __init__(
        self,
        *,
        window_seconds: float,
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._window = max(float(window_seconds), 1.0)
        self._max_keys = max(max_keys, 1)
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int) -> Decision:
        """Record one request for ``key``, or refuse it when the budget is spent."""
        now = self._clock()
        cutoff = now - self._window

        with self._lock:
            if limit <= 0:
                return Decision(allowed=False, retry_after=math.ceil(self._window))

            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= cutoff:
                hits.popleft()

            if len(hits) >= limit:
                # The oldest hit leaves the window first, so that is when a slot frees up.
                wait = hits[0] + self._window - now
                return Decision(allowed=False, retry_after=max(1, math.ceil(wait)))

            hits.append(now)
            self._evict(cutoff)
            return Decision(allowed=True)

    def _evict(self, cutoff: float) -> None:
        """Keep the key table bounded when many distinct clients show up."""
        if len(self._hits) <= self._max_keys:
            return

        for key in [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            self._hits.pop(key, None)
        while len(self._hits) > self._max_keys:
            self._hits.pop(next(iter(self._hits)))
