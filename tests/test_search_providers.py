"""Offline contract tests for all seven Phase 2 search provider adapters."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from tx2assets.config import load_config
from tx2assets.schema import AssetType
from tx2assets.search.base import SearchAuthError, SearchError, SearchResult
from tx2assets.search.providers import (
    InternetArchiveSearchProvider,
    LibraryOfCongressSearchProvider,
    NasaSearchProvider,
    PixabaySearchProvider,
    TavilySearchProvider,
    WikimediaSearchProvider,
    YouTubeSearchProvider,
    build_providers,
)

HTTP_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "http"


def _load_fixture(name: str) -> bytes:
    return (HTTP_FIXTURES_DIR / name).read_bytes()


def _mock_client(handler: object) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_tavily_contract_returns_normalized_article_and_image() -> None:
    captured_auth: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_auth.append(request.headers.get("authorization", ""))
        return httpx.Response(200, content=_load_fixture("tavily.json"))

    provider = TavilySearchProvider("tvly-test-key", client=_mock_client(handler))
    results = provider.search("Jacques Piccard bathyscaphe Trieste", max_results=5)

    assert captured_auth == ["Bearer tvly-test-key"]
    assert len(results) == 2
    assert all(isinstance(r, SearchResult) for r in results)
    assert results[0].source_type == AssetType.ARTICLE
    assert results[0].provider == "tavily"
    assert results[1].source_type == AssetType.IMAGE
    assert results[1].thumbnail == "https://example.org/images/trieste-1960.jpg"


def test_youtube_contract_decodes_html_and_builds_watch_url() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_load_fixture("youtube.json"))

    provider = YouTubeSearchProvider("yt-test-key", client=_mock_client(handler))
    results = provider.search("Trieste 1960", max_results=5)

    assert len(results) == 1
    assert results[0].url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert results[0].title == "Trieste & Challenger Deep 1960"
    assert "Don Walsh's dive" in results[0].snippet
    assert results[0].source_type == AssetType.VIDEO


def test_pixabay_contract_interleaves_photos_and_videos() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/videos/" in request.url.path:
            return httpx.Response(200, content=_load_fixture("pixabay_videos.json"))
        return httpx.Response(200, content=_load_fixture("pixabay_images.json"))

    provider = PixabaySearchProvider("pix-test-key", client=_mock_client(handler))
    results = provider.search("deep ocean", max_results=5)

    assert len(results) == 2
    assert {r.source_type for r in results} == {AssetType.IMAGE, AssetType.VIDEO}
    assert all(r.license_hint == "pixabay" for r in results)


def test_wikimedia_contract_sends_user_agent_and_strips_html() -> None:
    seen_ua: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_ua.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, content=_load_fixture("wikimedia.json"))

    provider = WikimediaSearchProvider(
        user_agent="tx2assets/0.1 (test)",
        client=_mock_client(handler),
    )
    results = provider.search("Bathyscaphe Trieste", max_results=5)

    assert seen_ua == ["tx2assets/0.1 (test)"]
    assert len(results) == 1
    assert results[0].title == "Bathyscaphe Trieste 1958.jpg"
    assert results[0].snippet == "Trieste prior to U.S. Navy dive."
    assert results[0].license_hint == "Public domain"
    assert results[0].source_type == AssetType.IMAGE


def test_nasa_contract_maps_image_and_video_items() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_load_fixture("nasa.json"))

    provider = NasaSearchProvider(api_key="nasa-key", client=_mock_client(handler))
    results = provider.search("Mariana Trench", max_results=5)

    assert len(results) == 2
    assert results[0].source_type == AssetType.IMAGE
    assert results[0].url.endswith("~thumb.jpg")
    assert results[1].source_type == AssetType.VIDEO
    assert results[1].url == "https://images.nasa.gov/details/JPL_2020_Ocean_Clip"
    assert all(r.license_hint == "public_domain_nasa" for r in results)


def test_internet_archive_contract_maps_mediatype_and_license() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_load_fixture("internet_archive.json"))

    provider = InternetArchiveSearchProvider(client=_mock_client(handler))
    results = provider.search("Trieste", max_results=5)

    assert len(results) == 1
    assert results[0].url == "https://archive.org/details/trieste-dive-1960"
    assert results[0].source_type == AssetType.VIDEO
    assert results[0].license_hint == "https://creativecommons.org/publicdomain/mark/1.0/"


def test_loc_contract_maps_image_and_rights() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_load_fixture("loc.json"))

    provider = LibraryOfCongressSearchProvider(client=_mock_client(handler))
    results = provider.search("Guam map", max_results=5)

    assert len(results) == 1
    assert results[0].source_type == AssetType.IMAGE
    assert results[0].license_hint == "no_known_restrictions"


def test_provider_invalid_json_raises_search_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    provider = NasaSearchProvider(client=_mock_client(handler))
    with pytest.raises(SearchError, match="invalid JSON"):
        provider.search("moon")


def test_provider_401_raises_auth_error_and_redacts_secret() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key tvly-secret-123"})

    provider = TavilySearchProvider("tvly-secret-123", client=_mock_client(handler))
    with pytest.raises(SearchAuthError) as exc_info:
        provider.search("moon")

    assert "tvly-secret-123" not in str(exc_info.value)


def test_build_providers_skips_missing_keys_and_keeps_open_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PIXABAY_API_KEY", "pix-only")
    cfg = load_config(root_dir_override=tmp_path)

    providers = build_providers(cfg)
    names = [p.name for p in providers]

    assert names == ["pixabay", "wikimedia", "nasa", "internet_archive", "loc"]
    assert "SEARCH_API_KEY is not set" in caplog.text
    assert "YOUTUBE_API_KEY is not set" in caplog.text


def test_http_fixtures_are_valid_json() -> None:
    for path in HTTP_FIXTURES_DIR.glob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))
