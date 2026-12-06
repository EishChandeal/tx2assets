"""Library of Congress (`loc.gov`) JSON search adapter.

Role: Query the Library of Congress digital collections API for historical
photos, maps, audio, video, and archival documents.
Inputs: Search query string and `max_results`.
Outputs: Normalized `list[SearchResult]` items respecting conservative rate limits.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

LOC_SEARCH_URL = "https://www.loc.gov/search/"


def _join_text(value: object) -> str:
    if isinstance(value, list):
        return " ".join(str(item).strip() for item in value if item).strip()
    if value is None:
        return ""
    return str(value).strip()


def _map_loc_type(item: dict[str, object]) -> AssetType:
    """Infer AssetType from LoC mime_type or online_format fields."""
    hints: list[str] = []
    for key in ("mime_type", "online_format", "original_format"):
        val = item.get(key)
        if isinstance(val, list):
            hints.extend(str(v).lower() for v in val)
        elif val:
            hints.append(str(val).lower())

    joined = " ".join(hints)
    if any(tok in joined for tok in ("image", "jpeg", "png", "tiff", "photo", "map")):
        return AssetType.IMAGE
    if any(tok in joined for tok in ("video", "film", "mp4", "moving")):
        return AssetType.VIDEO
    if any(tok in joined for tok in ("audio", "sound", "mp3", "wav")):
        return AssetType.AUDIO
    if any(tok in joined for tok in ("pdf", "text", "web page", "book", "newspaper")):
        return AssetType.ARTICLE
    return AssetType.OTHER


class LibraryOfCongressSearchProvider(BaseHTTPProvider):
    """SearchProvider backed by the Library of Congress JSON API (`loc.gov`)."""

    name = "loc"
    supported_types = (
        AssetType.IMAGE,
        AssetType.VIDEO,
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
        """Search Library of Congress items and return normalized `SearchResult` objects."""
        if max_results < 1:
            return []

        payload = self._request_json(
            "GET",
            LOC_SEARCH_URL,
            params={
                "q": query,
                "fo": "json",
                "c": min(max_results, 50),
            },
        )

        raw_results = payload.get("results") or []
        if not isinstance(raw_results, list):
            return []

        results: list[SearchResult] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("id") or "").strip()
            if not url:
                continue

            title = _join_text(item.get("title")) or url
            snippet = _join_text(item.get("description"))[:300]

            thumb_url = None
            image_urls = item.get("image_url")
            if isinstance(image_urls, list) and image_urls:
                thumb_url = str(image_urls[-1]).strip() or None
            elif isinstance(image_urls, str) and image_urls.strip():
                thumb_url = image_urls.strip()

            rights = _join_text(item.get("rights") or item.get("rights_advisory")).lower()
            license_hint = "no_known_restrictions" if "no known restrictions" in rights else None

            results.append(
                SearchResult(
                    url=url,
                    title=title,
                    snippet=snippet,
                    source_type=_map_loc_type(item),
                    thumbnail=thumb_url,
                    provider=self.name,
                    query=query,
                    license_hint=license_hint,
                )
            )

        return results[:max_results]
