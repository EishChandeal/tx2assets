"""Internet Archive advanced search adapter.

Role: Query `archive.org/advancedsearch.php` for public archival video, audio,
images, and texts matching a segment query.
Inputs: Search query string and `max_results`.
Outputs: Normalized `list[SearchResult]` with item details URLs and license hints.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"


def _map_ia_mediatype(raw_type: str) -> AssetType:
    low = raw_type.lower().strip()
    if low == "movies":
        return AssetType.VIDEO
    if low == "image":
        return AssetType.IMAGE
    if low == "audio":
        return AssetType.AUDIO
    if low == "texts":
        return AssetType.ARTICLE
    return AssetType.OTHER


def _first_str(value: object) -> str:
    if isinstance(value, list):
        return str(value[0]).strip() if value else ""
    if value is None:
        return ""
    return str(value).strip()


class InternetArchiveSearchProvider(BaseHTTPProvider):
    """SearchProvider backed by Internet Archive Advanced Search JSON API."""

    name = "internet_archive"
    supported_types = (
        AssetType.VIDEO,
        AssetType.IMAGE,
        AssetType.AUDIO,
        AssetType.ARTICLE,
        AssetType.OTHER,
    )

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        super().__init__(
            client=client,
            rate_limiter=rate_limiter,
            timeout_s=timeout_s,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
        )

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Search Internet Archive collections and normalize into `SearchResult` items."""
        if max_results < 1:
            return []

        payload = self._request_json(
            "GET",
            ARCHIVE_SEARCH_URL,
            params={
                "q": query,
                "fl[]": ["identifier", "title", "description", "mediatype", "licenseurl"],
                "rows": min(max_results, 50),
                "page": 1,
                "output": "json",
            },
        )

        docs = (payload.get("response") or {}).get("docs") or []
        if not isinstance(docs, list):
            return []

        results: list[SearchResult] = []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            identifier = _first_str(doc.get("identifier"))
            if not identifier:
                continue

            title = _first_str(doc.get("title")) or identifier
            description = _first_str(doc.get("description"))[:300]
            mediatype = _first_str(doc.get("mediatype"))
            license_url = _first_str(doc.get("licenseurl")) or None

            results.append(
                SearchResult(
                    url=f"https://archive.org/details/{identifier}",
                    title=title,
                    snippet=description,
                    source_type=_map_ia_mediatype(mediatype),
                    thumbnail=f"https://archive.org/services/img/{identifier}",
                    provider=self.name,
                    query=query,
                    license_hint=license_url,
                )
            )

        return results[:max_results]
