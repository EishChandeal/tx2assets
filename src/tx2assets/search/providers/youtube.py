"""YouTube Data API v3 search adapter.

Role: Query YouTube's `search.list` endpoint for embeddable videos matching a
query and return normalized `SearchResult` items.
Inputs: Search query string, `max_results`, and `YOUTUBE_API_KEY`.
Outputs: Normalized `list[SearchResult]` with `source_type="video"`.
"""

from __future__ import annotations

import html
from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchAuthError, SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"


class YouTubeSearchProvider(BaseHTTPProvider):
    """SearchProvider backed by YouTube Data API v3."""

    name = "youtube"
    supported_types = (AssetType.VIDEO,)

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        if not api_key or not api_key.strip():
            raise SearchAuthError("YOUTUBE_API_KEY is required for YouTubeSearchProvider.")
        self._api_key = api_key.strip()
        super().__init__(
            client=client,
            rate_limiter=rate_limiter,
            timeout_s=timeout_s,
            max_retries=max_retries,
            secrets=(self._api_key,),
            sleep_fn=sleep_fn,
        )

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Search YouTube videos and normalize into `SearchResult` items."""
        if max_results < 1:
            return []

        payload = self._request_json(
            "GET",
            YOUTUBE_SEARCH_URL,
            params={
                "part": "snippet",
                "q": query,
                "type": "video",
                "videoEmbeddable": "true",
                "maxResults": min(max_results, 50),
                "key": self._api_key,
            },
        )

        results: list[SearchResult] = []
        for item in payload.get("items", []):
            if not isinstance(item, dict):
                continue
            id_block = item.get("id") or {}
            video_id = str(id_block.get("videoId") or "").strip()
            if not video_id:
                continue

            snippet_block = item.get("snippet") or {}
            # YouTube titles/descriptions often contain HTML entities like &amp; or &#39;.
            title = html.unescape(str(snippet_block.get("title") or video_id).strip())
            description = html.unescape(str(snippet_block.get("description") or "").strip())
            thumbnails = snippet_block.get("thumbnails") or {}
            thumb_url = None
            for size_key in ("high", "medium", "default"):
                candidate = thumbnails.get(size_key)
                if isinstance(candidate, dict) and candidate.get("url"):
                    thumb_url = str(candidate["url"]).strip()
                    break

            results.append(
                SearchResult(
                    url=f"https://www.youtube.com/watch?v={video_id}",
                    title=title,
                    snippet=description,
                    source_type=AssetType.VIDEO,
                    thumbnail=thumb_url,
                    provider=self.name,
                    query=query,
                    license_hint=None,
                )
            )

        return results[:max_results]
