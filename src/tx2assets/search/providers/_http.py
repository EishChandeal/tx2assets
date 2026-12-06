"""Shared HTTP request helper for Phase 2 search provider adapters.

Role: Centralize httpx client calls, JSON parsing, rate limiting, retries, and
secret redaction so individual provider modules stay small and focused.
Inputs: Endpoint URLs, query params or JSON payloads, and `RateLimiter` / secrets.
Outputs: Parsed JSON dicts from upstream APIs or typed `SearchError` exceptions.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from tx2assets.search.base import SearchError
from tx2assets.search.ratelimit import RateLimiter, request_with_backoff


class BaseHTTPProvider:
    """Shared HTTP plumbing for search provider adapters."""

    name: str = "http"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        secrets: tuple[str, ...] = (),
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_s, follow_redirects=True)
        self._rate_limiter = rate_limiter
        self._max_retries = max_retries
        self._secrets = secrets
        self._sleep_fn = sleep_fn

    def close(self) -> None:
        """Close the underlying httpx.Client if this provider created it."""
        if self._owns_client:
            self._client.close()

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Send an HTTP request with backoff and parse a JSON object response."""

        def _send() -> httpx.Response:
            return self._client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=headers,
            )

        kwargs: dict[str, Any] = {
            "rate_limiter": self._rate_limiter,
            "max_retries": self._max_retries,
            "secrets": self._secrets,
        }
        if self._sleep_fn is not None:
            kwargs["sleep_fn"] = self._sleep_fn

        response = request_with_backoff(self.name, _send, **kwargs)
        try:
            payload = response.json()
        except ValueError as exc:
            raise SearchError(f"{self.name} returned invalid JSON: {exc}") from exc

        if not isinstance(payload, dict):
            raise SearchError(
                f"{self.name} returned unexpected JSON type: {type(payload).__name__}"
            )
        return payload
