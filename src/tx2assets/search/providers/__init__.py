"""Search provider registry and factory for building enabled Phase 2 adapters.

Role: Construct enabled `SearchProvider` instances from `AppConfig`, skipping
keyed providers gracefully with warnings if their API keys are missing.
Inputs: Validated `AppConfig`, optional shared `httpx.Client` and `RateLimiter`.
Outputs: Ordered `list[SearchProvider]` ready for `run_search`.
"""

from __future__ import annotations

import logging

import httpx

from tx2assets.config import AppConfig
from tx2assets.search.base import SearchProvider
from tx2assets.search.providers.fake import FakeSearchProvider
from tx2assets.search.providers.internet_archive import InternetArchiveSearchProvider
from tx2assets.search.providers.loc import LibraryOfCongressSearchProvider
from tx2assets.search.providers.nasa import NasaSearchProvider
from tx2assets.search.providers.pixabay import PixabaySearchProvider
from tx2assets.search.providers.tavily import TavilySearchProvider
from tx2assets.search.providers.wikimedia import WikimediaSearchProvider
from tx2assets.search.providers.youtube import YouTubeSearchProvider
from tx2assets.search.ratelimit import RateLimiter

logger = logging.getLogger("tx2assets")


def build_providers(
    config: AppConfig,
    *,
    client: httpx.Client | None = None,
    rate_limiter: RateLimiter | None = None,
) -> list[SearchProvider]:
    """Instantiate all enabled search providers that have required credentials."""
    providers: list[SearchProvider] = []
    timeout_s = float(config.request_timeout_s)

    for name in config.enabled_search_providers:
        if name == "tavily":
            if not config.search_api_key:
                logger.warning("Skipping 'tavily' provider: SEARCH_API_KEY is not set.")
                continue
            providers.append(
                TavilySearchProvider(
                    config.search_api_key,
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "youtube":
            if not config.youtube_api_key:
                logger.warning("Skipping 'youtube' provider: YOUTUBE_API_KEY is not set.")
                continue
            providers.append(
                YouTubeSearchProvider(
                    config.youtube_api_key,
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "pixabay":
            if not config.pixabay_api_key:
                logger.warning("Skipping 'pixabay' provider: PIXABAY_API_KEY is not set.")
                continue
            providers.append(
                PixabaySearchProvider(
                    config.pixabay_api_key,
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "wikimedia":
            providers.append(
                WikimediaSearchProvider(
                    user_agent=config.wikimedia_user_agent,
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "nasa":
            providers.append(
                NasaSearchProvider(
                    api_key=config.nasa_api_key,
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "internet_archive":
            providers.append(
                InternetArchiveSearchProvider(
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )
        elif name == "loc":
            providers.append(
                LibraryOfCongressSearchProvider(
                    client=client,
                    rate_limiter=rate_limiter,
                    timeout_s=timeout_s,
                )
            )

    return providers


__all__ = [
    "FakeSearchProvider",
    "InternetArchiveSearchProvider",
    "LibraryOfCongressSearchProvider",
    "NasaSearchProvider",
    "PixabaySearchProvider",
    "TavilySearchProvider",
    "WikimediaSearchProvider",
    "YouTubeSearchProvider",
    "build_providers",
]
