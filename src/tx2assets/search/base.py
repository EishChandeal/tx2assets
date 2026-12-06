"""Normalized search result schema, provider protocol, and error hierarchy.

Role: Define the shared contract that every search provider adapter implements
so downstream downloading and ranking treat all sources identically.
Inputs: Raw query strings and provider-specific API payloads (adapted by subclasses).
Outputs: Validated `SearchResult` models and typed `SearchError` exceptions.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import BaseModel, ConfigDict, Field

from tx2assets.schema import AssetType

_TRACKING_PARAM_PREFIXES = ("utm_",)
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref"})


class SearchError(Exception):
    """Base error for search provider failures."""


class SearchAuthError(SearchError):
    """Raised when a search provider rejects credentials (HTTP 401/403)."""


class SearchRateLimitError(SearchError):
    """Raised when a search provider rate-limits requests (HTTP 429)."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class SearchQuotaExceededError(SearchError):
    """Raised when a configured per-run or provider quota cap is reached."""


class SearchResult(BaseModel):
    """Normalized search candidate returned by any Phase 2 search provider."""

    model_config = ConfigDict(extra="forbid")

    url: str
    title: str
    snippet: str = ""
    source_type: AssetType
    thumbnail: str | None = None
    provider: str
    query: str
    license_hint: str | None = None
    duration_s: float | None = Field(default=None, ge=0.0)
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)


@runtime_checkable
class SearchProvider(Protocol):
    """Protocol implemented by all Phase 2 search providers."""

    name: str
    supported_types: tuple[AssetType, ...]

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Execute a search query and return normalized `SearchResult` objects."""
        ...


def normalize_url_for_dedupe(url: str) -> str:
    """Canonicalize a URL so trivial tracking or casing differences collapse together.

    Preserves meaningful query parameters (such as YouTube `?v=...`) while
    stripping URL fragments and common analytics tracking parameters.
    """
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/" if parsed.path else ""

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS
        and not any(k.lower().startswith(prefix) for prefix in _TRACKING_PARAM_PREFIXES)
    ]
    query = urlencode(filtered_params)
    return urlunparse((scheme, netloc, path, "", query, ""))
