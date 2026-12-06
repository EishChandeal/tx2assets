"""NASA Image and Video Library search adapter.

Role: Query `images-api.nasa.gov/search` for public-domain space/science photos,
videos, and audio matching a query.
Inputs: Search query string, `max_results`, and optional `NASA_API_KEY`.
Outputs: Normalized `list[SearchResult]` tagged with `public_domain_nasa`.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

NASA_MEDIA_SEARCH_URL = "https://images-api.nasa.gov/search"


def _map_nasa_media_type(raw_type: str) -> AssetType:
    low = raw_type.lower().strip()
    if low == "image":
        return AssetType.IMAGE
    if low == "video":
        return AssetType.VIDEO
    if low == "audio":
        return AssetType.AUDIO
    return AssetType.OTHER


class NasaSearchProvider(BaseHTTPProvider):
    """SearchProvider backed by NASA's Image and Video Library API."""

    name = "nasa"
    supported_types = (AssetType.IMAGE, AssetType.VIDEO, AssetType.AUDIO)

    def __init__(
        self,
        *,
        api_key: str | None = None,
        client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._api_key = api_key.strip() if api_key and api_key.strip() else None
        secrets = (self._api_key,) if self._api_key else ()
        super().__init__(
            client=client,
            rate_limiter=rate_limiter,
            timeout_s=timeout_s,
            max_retries=max_retries,
            secrets=secrets,
            sleep_fn=sleep_fn,
        )

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Search NASA media library items and normalize into `SearchResult` objects."""
        if max_results < 1:
            return []

        headers = {"X-Api-Key": self._api_key} if self._api_key else None
        payload = self._request_json(
            "GET",
            NASA_MEDIA_SEARCH_URL,
            headers=headers,
            params={
                "q": query,
                "page_size": min(max_results, 100),
            },
        )

        items = (payload.get("collection") or {}).get("items") or []
        if not isinstance(items, list):
            return []

        results: list[SearchResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            data_list = item.get("data") or []
            if not data_list or not isinstance(data_list[0], dict):
                continue
            meta = data_list[0]
            nasa_id = str(meta.get("nasa_id") or "").strip()
            if not nasa_id:
                continue

            media_type = _map_nasa_media_type(str(meta.get("media_type") or ""))
            links = item.get("links") or []
            preview_url = None
            for link in links:
                if isinstance(link, dict) and link.get("href"):
                    preview_url = str(link["href"]).strip()
                    break

            # Direct preview JPGs let Phase 3 fetch images directly; video/audio use details URL.
            if media_type is AssetType.IMAGE and preview_url:
                item_url = preview_url
            else:
                item_url = f"https://images.nasa.gov/details/{nasa_id}"

            title = str(meta.get("title") or nasa_id).strip()
            description = str(meta.get("description") or "").strip()[:300]

            results.append(
                SearchResult(
                    url=item_url,
                    title=title,
                    snippet=description,
                    source_type=media_type,
                    thumbnail=preview_url,
                    provider=self.name,
                    query=query,
                    license_hint="public_domain_nasa",
                )
            )

        return results[:max_results]
