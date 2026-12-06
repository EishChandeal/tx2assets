"""Wikimedia Commons MediaWiki API search adapter.

Role: Query Wikimedia Commons file pages (`File:` namespace) with a policy-compliant
User-Agent header and extract direct media URLs plus license metadata.
Inputs: Search query string, `max_results`, and `wikimedia_user_agent`.
Outputs: Normalized `list[SearchResult]` with `license_hint` from `extmetadata`.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable

import httpx

from tx2assets.config import DEFAULT_WIKIMEDIA_USER_AGENT
from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult
from tx2assets.search.providers._http import BaseHTTPProvider
from tx2assets.search.ratelimit import RateLimiter

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(raw: str) -> str:
    """Remove HTML markup from Wikimedia extmetadata descriptions."""
    without_tags = _HTML_TAG_RE.sub(" ", raw)
    return " ".join(html.unescape(without_tags).split())


def _asset_type_from_mime(mime: str) -> AssetType:
    low = mime.lower()
    if low.startswith("image/"):
        return AssetType.IMAGE
    if low.startswith("video/"):
        return AssetType.VIDEO
    if low.startswith("audio/"):
        return AssetType.AUDIO
    return AssetType.OTHER


class WikimediaSearchProvider(BaseHTTPProvider):
    """SearchProvider backed by Wikimedia Commons MediaWiki Action API."""

    name = "wikimedia"
    supported_types = (AssetType.IMAGE, AssetType.VIDEO, AssetType.AUDIO, AssetType.OTHER)

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_WIKIMEDIA_USER_AGENT,
        client: httpx.Client | None = None,
        rate_limiter: RateLimiter | None = None,
        timeout_s: float = 30.0,
        max_retries: int = 3,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self._user_agent = user_agent.strip() or DEFAULT_WIKIMEDIA_USER_AGENT
        super().__init__(
            client=client,
            rate_limiter=rate_limiter,
            timeout_s=timeout_s,
            max_retries=max_retries,
            sleep_fn=sleep_fn,
        )

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        """Search Wikimedia Commons File pages and return normalized results."""
        if max_results < 1:
            return []

        payload = self._request_json(
            "GET",
            WIKIMEDIA_API_URL,
            # Wikimedia rejects generic client User-Agents with HTTP 403.
            headers={"User-Agent": self._user_agent},
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrnamespace": 6,
                "gsrsearch": query,
                "gsrlimit": min(max_results, 50),
                "prop": "imageinfo",
                "iiprop": "url|extmetadata|mime|size",
                "iiurlwidth": 640,
            },
        )

        pages = (payload.get("query") or {}).get("pages") or {}
        if not isinstance(pages, dict):
            return []

        # Preserve Wikimedia search relevance order using each page's `index` field.
        ordered_pages = sorted(
            (page for page in pages.values() if isinstance(page, dict)),
            key=lambda p: p.get("index", 999999),
        )

        results: list[SearchResult] = []
        for page in ordered_pages:
            info_list = page.get("imageinfo") or []
            if not info_list or not isinstance(info_list[0], dict):
                continue
            info = info_list[0]
            url = str(info.get("url") or "").strip()
            if not url:
                continue

            extmeta = info.get("extmetadata") or {}
            raw_title = str(page.get("title") or "").removeprefix("File:").strip()
            desc_val = (extmeta.get("ImageDescription") or {}).get("value") or ""
            license_val = (extmeta.get("LicenseShortName") or {}).get("value") or ""

            snippet = _strip_html(str(desc_val))[:300]
            license_hint = _strip_html(str(license_val)) or None
            mime = str(info.get("mime") or "")
            thumb = str(info.get("thumburl") or url).strip()

            width = info.get("width")
            height = info.get("height")

            results.append(
                SearchResult(
                    url=url,
                    title=raw_title or url,
                    snippet=snippet,
                    source_type=_asset_type_from_mime(mime),
                    thumbnail=thumb,
                    provider=self.name,
                    query=query,
                    license_hint=license_hint,
                    width=width if isinstance(width, int) and width >= 1 else None,
                    height=height if isinstance(height, int) and height >= 1 else None,
                )
            )

        return results[:max_results]
