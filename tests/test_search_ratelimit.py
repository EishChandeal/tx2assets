"""Unit tests for rate limiting, HTTP 429 backoff, and per-run quota tracking."""

from __future__ import annotations

import httpx
import pytest

from tx2assets.search.base import SearchAuthError, SearchRateLimitError
from tx2assets.search.ratelimit import (
    QuotaTracker,
    RateLimiter,
    parse_retry_after,
    request_with_backoff,
)


def test_rate_limiter_waits_for_remaining_interval() -> None:
    fake_now = [100.0]
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        fake_now[0] += seconds

    limiter = RateLimiter({"loc": 2.0}, clock=lambda: fake_now[0], sleep_fn=fake_sleep)
    limiter.wait("loc")
    fake_now[0] += 0.5
    limiter.wait("loc")

    assert sleeps == [pytest.approx(1.5)]


def test_quota_tracker_enforces_caps() -> None:
    tracker = QuotaTracker({"youtube": 2})
    assert tracker.can_call("youtube") is True
    assert tracker.remaining("youtube") == 2

    tracker.record_call("youtube")
    tracker.record_call("youtube")

    assert tracker.can_call("youtube") is False
    assert tracker.remaining("youtube") == 0
    assert tracker.can_call("wikimedia") is True


def test_request_with_backoff_recovers_from_429() -> None:
    attempts = 0
    sleeps: list[float] = []

    def send() -> httpx.Response:
        nonlocal attempts
        attempts += 1
        req = httpx.Request("GET", "https://example.org/search?key=secret-token")
        if attempts < 3:
            return httpx.Response(429, headers={"Retry-After": "1.5"}, request=req)
        return httpx.Response(200, json={"ok": True}, request=req)

    response = request_with_backoff(
        "pixabay",
        send,
        max_retries=3,
        base_delay_s=0.1,
        sleep_fn=sleeps.append,
        secrets=("secret-token",),
    )

    assert response.status_code == 200
    assert attempts == 3
    assert len(sleeps) == 2
    assert all(delay >= 1.5 for delay in sleeps)


def test_request_with_backoff_raises_after_429_exhaustion() -> None:
    req = httpx.Request("GET", "https://example.org/search")

    def send() -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "2"}, request=req)

    with pytest.raises(SearchRateLimitError) as exc_info:
        request_with_backoff(
            "tavily", send, max_retries=1, base_delay_s=0.1, sleep_fn=lambda _: None
        )

    assert exc_info.value.retry_after == 2.0


def test_request_with_backoff_redacts_secrets_on_auth_error() -> None:
    req = httpx.Request("GET", "https://example.org/search?key=super-secret-xyz")

    def send() -> httpx.Response:
        return httpx.Response(403, text="Invalid key super-secret-xyz", request=req)

    with pytest.raises(SearchAuthError) as exc_info:
        request_with_backoff("youtube", send, secrets=("super-secret-xyz",))

    assert "super-secret-xyz" not in str(exc_info.value)
    assert "[REDACTED]" in str(exc_info.value)


def test_parse_retry_after_numeric_and_invalid() -> None:
    assert parse_retry_after("3.5") == 3.5
    assert parse_retry_after(None) is None
    assert parse_retry_after("not-a-date") is None
