"""Unit tests for ``auth.rate_limit``.

Covers env-var parsing and frozen-clock window expiry. Real-clock tests are
kept under ``@pytest.mark.slow``.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from auth.rate_limit import RateLimiter, _parse_limit

# ===========================================================================
# RateLimiter — sliding window, env parsing, frozen-clock expiry
# ===========================================================================


class TestParseLimit:
    def test_default_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AUTH_RATE_LIMIT", raising=False)
        assert _parse_limit() == (100, 60)

    def test_valid_format(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTH_RATE_LIMIT", "10/30")
        assert _parse_limit() == (10, 30)

    def test_malformed_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTH_RATE_LIMIT", "no-slash")
        assert _parse_limit() == (100, 60)

    def test_too_many_parts_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTH_RATE_LIMIT", "10/30/extra")
        assert _parse_limit() == (100, 60)


class TestRateLimiter:
    def test_allows_under_limit(self) -> None:
        rl = RateLimiter(max_requests=5, window_seconds=60)
        for _ in range(5):
            allowed, _ = rl.check("test-key")
            assert allowed is True

    def test_blocks_over_limit(self) -> None:
        rl = RateLimiter(max_requests=3, window_seconds=60)
        for _ in range(3):
            rl.check("test-key")
        allowed, headers = rl.check("test-key")
        assert allowed is False
        assert "Retry-After" in headers
        assert headers["Retry-After"] == "60"

    def test_full_reports_a_used_window_without_counting(self) -> None:
        rl = RateLimiter(max_requests=2, window_seconds=60)
        assert rl.full("k") is False
        rl.check("k")
        assert rl.full("k") is False
        assert rl.full("k") is False  # asking does not count
        rl.check("k")
        assert rl.full("k") is True

    def test_separate_keys_have_separate_limits(self) -> None:
        rl = RateLimiter(max_requests=2, window_seconds=60)
        rl.check("key-a")
        rl.check("key-a")
        allowed, _ = rl.check("key-b")
        assert allowed is True

    def test_headers_include_rate_limit_info(self) -> None:
        rl = RateLimiter(max_requests=10, window_seconds=60)
        _, headers = rl.check("test-key")
        assert headers["X-RateLimit-Limit"] == "10"
        assert headers["X-RateLimit-Remaining"] == "9"
        assert "X-RateLimit-Reset" in headers
        # Reset header is monotonic-relative; just assert it parses as int
        int(headers["X-RateLimit-Reset"])

    def test_remaining_decrements(self) -> None:
        rl = RateLimiter(max_requests=3, window_seconds=60)
        _, h1 = rl.check("k")
        _, h2 = rl.check("k")
        _, h3 = rl.check("k")
        assert h1["X-RateLimit-Remaining"] == "2"
        assert h2["X-RateLimit-Remaining"] == "1"
        assert h3["X-RateLimit-Remaining"] == "0"

    def test_window_expiry_with_frozen_clock(
        self, frozen_clock: Callable[[float], None]
    ) -> None:
        """After the window passes, the count resets — verified without sleep."""
        rl = RateLimiter(max_requests=1, window_seconds=10)
        allowed_first, _ = rl.check("k")
        assert allowed_first is True
        allowed_second, _ = rl.check("k")
        assert allowed_second is False  # window not yet elapsed
        frozen_clock(11)  # advance past the window
        allowed_third, _ = rl.check("k")
        assert allowed_third is True

    def test_cleanup_removes_empty_keys(
        self, frozen_clock: Callable[[float], None]
    ) -> None:
        rl = RateLimiter(max_requests=10, window_seconds=10)
        rl.check("a")
        rl.check("b")
        assert "a" in rl._requests
        frozen_clock(20)
        rl.cleanup()
        assert "a" not in rl._requests
        assert "b" not in rl._requests

    def test_check_drops_expired_keys_once_per_window(
        self, frozen_clock: Callable[[float], None]
    ) -> None:
        rl = RateLimiter(max_requests=10, window_seconds=10)
        for key in ("a", "b", "c"):
            rl.check(key)
        frozen_clock(11)

        rl.check("d")

        assert list(rl._requests) == ["d"]

    @pytest.mark.slow
    def test_window_expiry_real_clock(self) -> None:
        """Smoke test — same as frozen variant but with real time.sleep."""
        rl = RateLimiter(max_requests=1, window_seconds=1)
        rl.check("k")
        allowed_before, _ = rl.check("k")
        assert allowed_before is False
        time.sleep(1.05)
        allowed_after, _ = rl.check("k")
        assert allowed_after is True

    def test_uses_env_defaults_when_args_omitted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AUTH_RATE_LIMIT", "7/42")
        rl = RateLimiter()
        assert rl.max_requests == 7
        assert rl.window_seconds == 42

    def test_explicit_args_override_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTH_RATE_LIMIT", "7/42")
        rl = RateLimiter(max_requests=3, window_seconds=10)
        assert rl.max_requests == 3
        assert rl.window_seconds == 10
