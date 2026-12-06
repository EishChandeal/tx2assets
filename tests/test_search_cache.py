"""Unit tests for query-hash disk cache and URL normalization."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from tx2assets.schema import AssetType
from tx2assets.search.base import SearchResult, normalize_url_for_dedupe
from tx2assets.search.cache import SearchCache


def _sample_results() -> list[SearchResult]:
    return [
        SearchResult(
            url="https://commons.wikimedia.org/wiki/File:Trieste.jpg",
            title="Bathyscaphe Trieste",
            snippet="Archival photo",
            source_type=AssetType.IMAGE,
            provider="wikimedia",
            query="bathyscaphe Trieste",
            license_hint="Public domain",
        )
    ]


def test_cache_hit_and_normalization(tmp_path: Path) -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    cache = SearchCache(tmp_path, ttl_hours=168, now_fn=lambda: now)

    results = _sample_results()
    cache.set("Wikimedia", "Bathyscaphe   Trieste", 5, results)

    # Whitespace/casing differences in provider or query must still hit the same key.
    hit = cache.get("wikimedia", "bathyscaphe trieste", 5)
    assert hit == results

    # Different max_results must not collide with the cached entry.
    assert cache.get("wikimedia", "bathyscaphe trieste", 10) is None


def test_cache_expires_after_ttl(tmp_path: Path) -> None:
    clock = [datetime(2026, 12, 7, 12, 0, tzinfo=UTC)]
    cache = SearchCache(tmp_path, ttl_hours=24, now_fn=lambda: clock[0])

    cache.set("pixabay", "deep sea", 5, _sample_results())
    assert cache.get("pixabay", "deep sea", 5) is not None

    clock[0] = clock[0] + timedelta(hours=25)
    assert cache.get("pixabay", "deep sea", 5) is None


def test_corrupt_cache_file_returns_none(tmp_path: Path) -> None:
    cache = SearchCache(tmp_path, ttl_hours=24)
    key = cache.make_key("tavily", "apollo 11", 5)
    bad_file = tmp_path / "tavily" / f"{key}.json"
    bad_file.parent.mkdir(parents=True, exist_ok=True)
    bad_file.write_text("{broken json", encoding="utf-8")

    assert cache.get("tavily", "apollo 11", 5) is None


def test_normalize_url_for_dedupe_preserves_video_id_and_strips_tracking() -> None:
    a = "HTTPS://www.youtube.com/watch?v=abc123&utm_source=newsletter#t=12"
    b = "https://www.youtube.com/watch?v=abc123"
    assert normalize_url_for_dedupe(a) == normalize_url_for_dedupe(b)
    assert "v=abc123" in normalize_url_for_dedupe(a)
