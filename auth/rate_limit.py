"""
Rate Limiter
============

In-memory sliding-window rate limiter.

Keyed by client IP on the public ``/auth`` routes, and by user name and client
IP for failed password attempts (``auth.router``). Keys whose window has passed
are dropped once per window, so memory holds only the keys of one window.
Resets on container restart — this is abuse prevention, not a security guarantee.
"""

from __future__ import annotations

import time
from collections import defaultdict
from threading import Lock

from config import settings


def _parse_limit() -> tuple[int, int]:
    """Parse AUTH_RATE_LIMIT (format: ``requests/seconds``, default ``100/60``)."""
    try:
        return settings.auth.rate_limit_parsed
    except (ValueError, AttributeError):
        return 100, 60


class RateLimiter:
    """Sliding-window rate limiter.

    Thread-safe, in-memory. Each key tracks timestamps of recent requests
    within the configured window.
    """

    def __init__(
        self, max_requests: int | None = None, window_seconds: int | None = None
    ) -> None:
        default_max, default_window = _parse_limit()
        self.max_requests = max_requests or default_max
        self.window_seconds = window_seconds or default_window
        self._requests: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()
        self._pruned_at = time.monotonic()

    def check(self, key: str) -> tuple[bool, dict[str, str]]:
        """Check if a request is allowed.

        Returns:
            Tuple of (allowed, headers) where headers include rate limit info.
        """
        now = time.monotonic()
        cutoff = now - self.window_seconds

        with self._lock:
            if now - self._pruned_at >= self.window_seconds:
                self._prune(cutoff)
                self._pruned_at = now
            # Prune old entries
            timestamps = self._requests[key]
            self._requests[key] = [t for t in timestamps if t > cutoff]
            timestamps = self._requests[key]

            remaining = max(0, self.max_requests - len(timestamps))
            headers = {
                "X-RateLimit-Limit": str(self.max_requests),
                "X-RateLimit-Remaining": str(remaining),
                "X-RateLimit-Reset": str(int(now + self.window_seconds)),
            }

            if len(timestamps) >= self.max_requests:
                headers["Retry-After"] = str(self.window_seconds)
                return False, headers

            self._requests[key].append(now)
            headers["X-RateLimit-Remaining"] = str(remaining - 1)
            return True, headers

    def full(self, key: str) -> bool:
        """Whether ``key`` has used up its window, without counting a request."""
        cutoff = time.monotonic() - self.window_seconds
        with self._lock:
            recent = [t for t in self._requests.get(key, ()) if t > cutoff]
        return len(recent) >= self.max_requests

    def cleanup(self) -> None:
        """Remove expired entries (:meth:`check` does so once per window)."""
        with self._lock:
            self._prune(time.monotonic() - self.window_seconds)

    def _prune(self, cutoff: float) -> None:
        """Drop timestamps older than ``cutoff``, and keys left with none."""
        empty_keys = []
        for key, timestamps in self._requests.items():
            self._requests[key] = [t for t in timestamps if t > cutoff]
            if not self._requests[key]:
                empty_keys.append(key)
        for key in empty_keys:
            del self._requests[key]
