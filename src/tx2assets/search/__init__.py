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
from tx2assets.search.cache import SearchCache
from tx2assets.search.evidence import write_segment_evidence_urls
from tx2assets.search.providers import build_providers
from tx2assets.search.ratelimit import QuotaTracker, RateLimiter
from tx2assets.search.runner import (
    ProjectSearchResults,
    SearchStageError,
    SearchStageResult,
    SegmentSearchResults,
    run_search,
)

__all__ = [
    "ProjectSearchResults",
    "QuotaTracker",
    "RateLimiter",
    "SearchAuthError",
    "SearchCache",
    "SearchError",
    "SearchProvider",
    "SearchQuotaExceededError",
    "SearchRateLimitError",
    "SearchResult",
    "SearchStageError",
    "SearchStageResult",
    "SegmentSearchResults",
    "build_providers",
    "normalize_url_for_dedupe",
    "run_search",
    "write_segment_evidence_urls",
]
