"""Pixabay stock photo and B-roll video search adapter.

Role: Query Pixabay's Image and Video endpoints and return normalized
`SearchResult` items tagged with Pixabay's license hint.
Inputs: Search query string, `max_results`, and `PIXABAY_API_KEY`.
Outputs: Normalized `list[SearchResult]` with `image` and `video` candidates.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchAuthError, SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

PIXABAY_IMAGE_URL = "https://pixabay.com/api/"
PIXABAY_VIDEO_URL = "https://pixabay.com/api/videos/"


class PixabaySearchProvider(BaseHTTPProvider):
    """SearchProvider backed by Pixabay Image and Video REST APIs."""

    name = "pixabay"
    supported_types = (AssetType.IMAGE, AssetType.VIDEO)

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
            raise SearchAuthError("PIXABAY_API_KEY is required for PixabaySearchProvider.")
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
        """Search Pixabay photos and videos, combining results up to `max_results`."""
        if max_results < 1:
            return []

        # Pixabay rejects per_page < 3 with HTTP 400, so clamp upward and slice later.
        per_page = max(3, min(max_results, 200))
        images = self._search_images(query, per_page=per_page)
        videos = self._search_videos(query, per_page=per_page)

        # Interleave photos and videos so small max_results keeps both asset types.
        combined: list[SearchResult] = []
        for idx in range(max(len(images), len(videos))):
            if idx < len(images):
                combined.append(images[idx])
            if idx < len(videos):
                combined.append(videos[idx])
        return combined[:max_results]

    def _search_images(self, query: str, *, per_page: int) -> list[SearchResult]:
        payload = self._request_json(
            "GET",
            PIXABAY_IMAGE_URL,
            params={
                "key": self._api_key,
                "q": query,
                "per_page": per_page,
                "safesearch": "true",
            },
        )
        items: list[SearchResult] = []
        for hit in payload.get("hits", []):
            if not isinstance(hit, dict):
                continue
            url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
            if not url:
                continue
            tags = str(hit.get("tags") or "").strip()
            thumb = str(hit.get("previewURL") or hit.get("webformatURL") or url).strip()
            items.append(
                SearchResult(
                    url=url,
                    title=tags or f"Pixabay photo for {query}",
                    snippet=tags,
                    source_type=AssetType.IMAGE,
                    thumbnail=thumb,
                    provider=self.name,
                    query=query,
                    license_hint="pixabay",
                    width=_optional_positive_int(hit.get("imageWidth")),
                    height=_optional_positive_int(hit.get("imageHeight")),
                )
            )
        return items

    def _search_videos(self, query: str, *, per_page: int) -> list[SearchResult]:
        payload = self._request_json(
            "GET",
            PIXABAY_VIDEO_URL,
            params={
                "key": self._api_key,
                "q": query,
                "per_page": per_page,
                "safesearch": "true",
            },
        )
        items: list[SearchResult] = []
        for hit in payload.get("hits", []):
            if not isinstance(hit, dict):
                continue
            videos = hit.get("videos") or {}
            chosen = None
            for quality in ("medium", "large", "small", "tiny"):
                candidate = videos.get(quality)
                if isinstance(candidate, dict) and candidate.get("url"):
                    chosen = candidate
                    break
            if not chosen:
                continue

            tags = str(hit.get("tags") or "").strip()
            thumb = str(chosen.get("thumbnail") or "").strip() or None
            duration = hit.get("duration")
            items.append(
                SearchResult(
                    url=str(chosen["url"]).strip(),
                    title=tags or f"Pixabay video for {query}",
                    snippet=tags,
                    source_type=AssetType.VIDEO,
                    thumbnail=thumb,
                    provider=self.name,
                    query=query,
                    license_hint="pixabay",
                    duration_s=float(duration) if isinstance(duration, (int, float)) else None,
                    width=_optional_positive_int(chosen.get("width")),
                    height=_optional_positive_int(chosen.get("height")),
                )
            )
        return items


def _optional_positive_int(value: object) -> int | None:
    if isinstance(value, int) and value >= 1:
        return value
    return None
