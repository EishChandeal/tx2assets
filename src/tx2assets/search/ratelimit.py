"""Per-provider rate limiting, HTTP 429 backoff, and per-run quota tracking.

Role: Keep search requests polite, recover cleanly from transient 429/5xx errors,
and stop before exceeding daily/monthly API quota caps.
Inputs: Provider names, minimum request intervals, per-run caps, and HTTP callables.
Outputs: Throttled, retried HTTP responses or typed `SearchError` exceptions.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Iterable
from email.utils import parsedate_to_datetime

import httpx

from tx2assets.config import redact_secrets
from tx2assets.search.base import (
    SearchAuthError,
    SearchError,
    SearchRateLimitError,
)

logger = logging.getLogger("tx2assets")

DEFAULT_MIN_INTERVALS_S: dict[str, float] = {
    "tavily": 0.2,
    "youtube": 0.2,
    "pixabay": 0.65,
    "wikimedia": 0.5,
    "nasa": 0.3,
    "internet_archive": 0.5,
    "loc": 3.0,
}


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP date) into seconds."""
    if not header_value:
        return None
    stripped = header_value.strip()
    try:
        return max(0.0, float(stripped))
    except ValueError:
        pass

    try:
        target_dt = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None

    delta = target_dt.timestamp() - time.time()
    return max(0.0, delta)


class RateLimiter:
    """Enforce a minimum delay between consecutive requests to the same provider."""

    def __init__(
        self,
        min_intervals_s: dict[str, float] | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.min_intervals_s = dict(DEFAULT_MIN_INTERVALS_S)
        if min_intervals_s:
            self.min_intervals_s.update(min_intervals_s)
        self._clock = clock
        self._sleep_fn = sleep_fn
        self._last_call_at: dict[str, float] = {}

    def wait(self, provider: str) -> None:
        """Sleep only as long as needed to respect the provider's minimum interval."""
        key = provider.strip().lower()
        interval = self.min_intervals_s.get(key, 0.2)
        if interval <= 0:
            self._last_call_at[key] = self._clock()
            return

        now = self._clock()
        last = self._last_call_at.get(key)
        if last is not None:
            elapsed = now - last
            if elapsed < interval:
                self._sleep_fn(interval - elapsed)
        self._last_call_at[key] = self._clock()


class QuotaTracker:
    """Track per-provider network calls in a single run against configured caps."""

    def __init__(self, max_calls_per_run: dict[str, int] | None = None) -> None:
        self._caps = {k.lower(): v for k, v in (max_calls_per_run or {}).items()}
        self._used: dict[str, int] = {}

    def used(self, provider: str) -> int:
        return self._used.get(provider.strip().lower(), 0)

    def cap(self, provider: str) -> int | None:
        return self._caps.get(provider.strip().lower())

    def remaining(self, provider: str) -> int | None:
        limit = self.cap(provider)
        if limit is None:
            return None
        return max(0, limit - self.used(provider))

    def can_call(self, provider: str) -> bool:
        limit = self.cap(provider)
        if limit is None:
            return True
        return self.used(provider) < limit

    def record_call(self, provider: str) -> None:
        key = provider.strip().lower()
        self._used[key] = self._used.get(key, 0) + 1


def request_with_backoff(
    provider: str,
    send_fn: Callable[[], httpx.Response],
    *,
    rate_limiter: RateLimiter | None = None,
    max_retries: int = 3,
    base_delay_s: float = 1.0,
    max_delay_s: float = 30.0,
    sleep_fn: Callable[[float], None] = time.sleep,
    secrets: Iterable[str | None] = (),
) -> httpx.Response:
    """Execute an HTTP request with throttling, secret redaction, and 429/5xx retries."""
    total_attempts = max_retries + 1

    for attempt in range(total_attempts):
        if rate_limiter is not None:
            rate_limiter.wait(provider)

        try:
            response = send_fn()
        except httpx.TimeoutException as exc:
            safe_err = redact_secrets(str(exc), secrets)
            if attempt >= max_retries:
                raise SearchError(
                    f"{provider} request timed out after {total_attempts} attempts: {safe_err}"
                ) from exc
            delay = _compute_backoff(attempt, base_delay_s, max_delay_s)
            logger.warning(
                "%s request timed out; retrying attempt=%d/%d delay_s=%.2f",
                provider,
                attempt + 1,
                total_attempts,
                delay,
            )
            sleep_fn(delay)
            continue
        except httpx.HTTPError as exc:
            safe_err = redact_secrets(str(exc), secrets)
            if attempt >= max_retries:
                raise SearchError(
                    f"{provider} transport error after {total_attempts} attempts: {safe_err}"
                ) from exc
            delay = _compute_backoff(attempt, base_delay_s, max_delay_s)
            logger.warning(
                "%s transport error (%s); retrying attempt=%d/%d delay_s=%.2f",
                provider,
                safe_err,
                attempt + 1,
                total_attempts,
                delay,
            )
            sleep_fn(delay)
            continue

        status = response.status_code
        if status in (401, 403):
            body_preview = redact_secrets(response.text[:200], secrets)
            raise SearchAuthError(f"{provider} authentication failed ({status}): {body_preview}")

        if status == 429:
            retry_after = parse_retry_after(response.headers.get("retry-after"))
            if attempt >= max_retries:
                raise SearchRateLimitError(
                    f"{provider} rate limit exceeded (429) after {total_attempts} attempts.",
                    retry_after=retry_after,
                )
            delay = _compute_backoff(attempt, base_delay_s, max_delay_s, retry_after=retry_after)
            logger.warning(
                "%s returned 429; backing off attempt=%d/%d delay_s=%.2f",
                provider,
                attempt + 1,
                total_attempts,
                delay,
            )
            sleep_fn(delay)
            continue

        if 500 <= status < 600 or status == 408:
            if attempt >= max_retries:
                body_preview = redact_secrets(response.text[:200], secrets)
                raise SearchError(
                    f"{provider} transient error ({status}) after {total_attempts} attempts: "
                    f"{body_preview}"
                )
            delay = _compute_backoff(attempt, base_delay_s, max_delay_s)
            logger.warning(
                "%s transient error (%s); retrying attempt=%d/%d delay_s=%.2f",
                provider,
                status,
                attempt + 1,
                total_attempts,
                delay,
            )
            sleep_fn(delay)
            continue

        if status >= 400:
            body_preview = redact_secrets(response.text[:200], secrets)
            raise SearchError(f"{provider} HTTP error ({status}): {body_preview}")

        return response

    raise SearchError(f"{provider} request failed unexpectedly.")


def _compute_backoff(
    attempt: int,
    base_delay_s: float,
    max_delay_s: float,
    *,
    retry_after: float | None = None,
) -> float:
    """Compute bounded exponential backoff with small jitter to avoid retry bursts."""
    exp_delay = min(max_delay_s, base_delay_s * (2**attempt))
    jitter = random.uniform(0.0, 0.25 * exp_delay)
    computed = min(max_delay_s, exp_delay + jitter)
    if retry_after is not None:
        return min(max_delay_s, max(computed, retry_after))
    return computed
