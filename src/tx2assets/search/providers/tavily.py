"""Tavily web and image search adapter.

Role: Query the Tavily Search API for articles and optional image URLs and
normalize results into `SearchResult` objects.
Inputs: Search query string, `max_results`, and `SEARCH_API_KEY`.
Outputs: Normalized `list[SearchResult]` containing `article` and `image` items.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchAuthError, SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

TAVILY_SEARCH_URL = "https://api.tavily.com/search"


class TavilySearchProvider(BaseHTTPProvider):
    """SearchProvider backed by the Tavily Search REST API."""

    name = "tavily"
    supported_types = (AssetType.ARTICLE, AssetType.IMAGE)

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
            raise SearchAuthError("SEARCH_API_KEY is required for TavilySearchProvider.")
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
        """Run a basic Tavily search and return normalized article and image candidates."""
        if max_results < 1:
            return []

        payload = self._request_json(
            "POST",
            TAVILY_SEARCH_URL,
            # Pass the key in the Authorization header so it never appears in URL logs.
            headers={"Authorization": f"Bearer {self._api_key}"},
            json_body={
                "query": query,
                "search_depth": "basic",
                "max_results": max_results,
                "include_images": True,
                "include_answer": False,
            },
        )

        results: list[SearchResult] = []
        for item in payload.get("results", []):
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            title = str(item.get("title") or url).strip()
            snippet = str(item.get("content") or "").strip()
            results.append(
                SearchResult(
                    url=url,
                    title=title,
                    snippet=snippet,
                    source_type=AssetType.ARTICLE,
                    thumbnail=None,
                    provider=self.name,
                    query=query,
                    license_hint=None,
                )
            )

        for img in payload.get("images", []):
            if isinstance(img, str):
                img_url = img.strip()
                img_desc = ""
            elif isinstance(img, dict):
                img_url = str(img.get("url") or "").strip()
                img_desc = str(img.get("description") or "").strip()
            else:
                continue

            if not img_url:
                continue
            results.append(
                SearchResult(
                    url=img_url,
                    title=img_desc or f"Image for {query}",
                    snippet=img_desc,
                    source_type=AssetType.IMAGE,
                    thumbnail=img_url,
                    provider=self.name,
                    query=query,
                    license_hint=None,
                )
            )

        return results[:max_results]
