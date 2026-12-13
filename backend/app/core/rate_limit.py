"""In-process, per-client rate limiting for the public demo.

The demo runs a single API container, so the budget lives in memory: it only
needs to stop one client from hammering the server, not to enforce a shared
quota across replicas.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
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


@dataclass(slots=True, frozen=True)
class ClientAddress:
    """The address a request is budgeted under, and where it came from.

    ``source`` explains the choice, for the RATE_LIMIT_DEBUG log line:
    ``peer`` (no trusted proxy), ``forwarded`` (taken from X-Forwarded-For), or
    ``peer:no-header`` / ``peer:short-header`` / ``peer:invalid-entry`` when a
    trusted header could not be used and the socket address was used instead.
    """

    address: str
    source: str


def resolve_client_address(
    forwarded_for: str | None,
    peer: str | None,
    *,
    trusted_proxy: bool,
    hops: int = 0,
) -> ClientAddress:
    """Pick the client address from X-Forwarded-For, counting from the right.

    Each proxy appends the address it received the request from, so the right
    end of the header is written by our own infrastructure and the left end by
    whoever sent the request. With ``hops=0`` the last entry is used: the
    address our nearest trusted proxy saw. Each extra hop steps one entry
    further left, past another proxy we trust. Entries further left than that
    are never used, because a client can put anything there.

    If the header is missing, has fewer entries than the hops require, or the
    chosen entry is not an IP address, the socket peer is used instead. That
    can merge clients into one budget, but it can never be forged.
    """
    fallback = peer or "unknown"
    if not trusted_proxy:
        return ClientAddress(fallback, "peer")
    if not forwarded_for or not forwarded_for.strip():
        return ClientAddress(fallback, "peer:no-header")

    entries = [entry.strip() for entry in forwarded_for.split(",")]
    if len(entries) <= hops:
        return ClientAddress(fallback, "peer:short-header")

    candidate = entries[-(hops + 1)]
    try:
        return ClientAddress(str(ipaddress.ip_address(candidate)), "forwarded")
    except ValueError:
        return ClientAddress(fallback, "peer:invalid-entry")


def mask_address(value: str | None, salt: bytes) -> str:
    """A loggable stand-in for an address: a coarse prefix plus a salted hash.

    ``203.0.113.7`` becomes ``203.0.x.x#1a2b3c4d``. The prefix says what kind
    of address it is (a private 10.x hop or a public one); the hash says
    whether two lines came from the same address. The salt is random per
    process and never logged, so the hash cannot be reversed by trying every
    IPv4 address. No full address is ever returned.
    """
    if not value:
        return "none"
    digest = hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()[:8]
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return f"invalid#{digest}"
    if isinstance(address, ipaddress.IPv4Address):
        first, second, _, _ = str(address).split(".")
        return f"{first}.{second}.x.x#{digest}"
    network = ipaddress.ip_network(f"{address}/32", strict=False)
    return f"{network}#{digest}"


def mask_forwarded_for(header: str | None, salt: bytes) -> str:
    """Mask every entry of an X-Forwarded-For header, keeping their order."""
    if not header:
        return "none"
    return ", ".join(mask_address(entry.strip(), salt) for entry in header.split(","))
