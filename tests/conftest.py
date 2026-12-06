"""Shared pytest fixtures for tx2assets tests."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from typing import Any

import dotenv
import pytest

_ISOLATED_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "SEARCH_API_KEY",
    "YOUTUBE_API_KEY",
    "PIXABAY_API_KEY",
    "NASA_API_KEY",
    "TX2ASSETS_ROOT_DIR",
    "TX2ASSETS_PROJECT_NAME",
    "TX2ASSETS_MAX_ASSETS_PER_SEGMENT",
    "TX2ASSETS_ALLOWED_ASSET_TYPES",
    "TX2ASSETS_MAX_FILE_SIZE_MB",
    "TX2ASSETS_REQUEST_TIMEOUT_S",
    "TX2ASSETS_LLM_MODEL",
    "TX2ASSETS_LLM_BATCH_SIZE",
    "TX2ASSETS_LLM_MAX_RETRIES",
    "TX2ASSETS_SEGMENTATION_MODE",
    "TX2ASSETS_MIN_SEGMENT_CHARS",
    "TX2ASSETS_MIN_QUERIES_PER_SEGMENT",
    "TX2ASSETS_MAX_QUERIES_PER_SEGMENT",
    "TX2ASSETS_MAX_RESULTS_PER_QUERY",
    "TX2ASSETS_ENABLED_SEARCH_PROVIDERS",
    "TX2ASSETS_SEARCH_CACHE_TTL_HOURS",
    "TX2ASSETS_SEARCH_CACHE_DIR",
    "TX2ASSETS_WIKIMEDIA_USER_AGENT",
    "TX2ASSETS_YOUTUBE_MAX_QUERIES_PER_SEGMENT",
    "TX2ASSETS_PROVIDER_MAX_CALLS_PER_RUN",
    "TX2ASSETS_MAX_VIDEO_DURATION_S",
    "TX2ASSETS_MAX_DOWNLOADS_PER_SEGMENT",
    "TX2ASSETS_DOMAIN_MIN_DELAY_S",
    "TX2ASSETS_RESPECT_ROBOTS_TXT",
    "TX2ASSETS_ENABLE_PLAYWRIGHT_FALLBACK",
    "TX2ASSETS_BLOCKED_EXTENSIONS",
    "TX2ASSETS_ALLOWED_IMAGE_EXTENSIONS",
    "TX2ASSETS_PHASH_MAX_DISTANCE",
    "TX2ASSETS_DHASH_MAX_DISTANCE",
    "TX2ASSETS_MIN_RELEVANCE_SCORE",
    "TX2ASSETS_PREFER_OPEN_LICENSES",
    "TX2ASSETS_MAX_ARTICLES_PER_SEGMENT",
    "TX2ASSETS_ARCHIVE_REJECTED_FILES",
)


@pytest.fixture(autouse=True)
def close_tx2assets_log_handlers() -> Iterator[None]:
    """Close and detach tx2assets log handlers after every test for Windows cleanup."""
    yield
    logger = logging.getLogger("tx2assets")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture(autouse=True)
def isolate_offline_env(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Prevent non-live tests from reading the developer's local .env or ambient keys."""
    if "live" in request.keywords:
        yield
        return

    real_load_dotenv = dotenv.load_dotenv

    def _isolated_load_dotenv(dotenv_path: Any = None, **kwargs: Any) -> bool:
        if dotenv_path is None:
            return False
        return real_load_dotenv(dotenv_path=dotenv_path, **kwargs)

    monkeypatch.setattr("tx2assets.config.load_dotenv", _isolated_load_dotenv)
    for key in _ISOLATED_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)

    yield

    for key in _ISOLATED_ENV_KEYS:
        os.environ.pop(key, None)
