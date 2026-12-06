"""Phase 2 search infrastructure, caching, rate limiting, and provider adapters.

Role: Provide a unified `SearchProvider` interface, normalized `SearchResult`
schema, query-hash disk cache, rate-limit/quota controls, and stage runner.
Inputs: `Manifest` segments with generated queries and `AppConfig` settings.
Outputs: Cached search results, `{project_dir}/search_results.json`, and URL-only
`evidence.md` files inside non-skipped segment folders.
"""

from tx2assets.search.base import (
    SearchAuthError,
    SearchError,
    SearchProvider,
    SearchQuotaExceededError,
    SearchRateLimitError,
    SearchResult,
    normalize_url_for_dedupe,
)

__all__ = [
    "SearchAuthError",
    "SearchError",
    "SearchProvider",
    "SearchQuotaExceededError",
    "SearchRateLimitError",
    "SearchResult",
    "normalize_url_for_dedupe",
]
