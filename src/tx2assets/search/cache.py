"""Disk-backed query-hash cache for Phase 2 search results.

Role: Save search API responses keyed by `(provider, normalized_query, max_results)`
so reruns make zero network calls and honor provider caching rules (e.g. Pixabay).
Inputs: Provider name, query string, max_results, and `SearchResult` lists.
Outputs: Cached `list[SearchResult]` on fresh hits, or `None` on miss/expiry.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from tx2assets.search.base import SearchResult

logger = logging.getLogger("tx2assets")


class _CacheEntry(BaseModel):
    """On-disk JSON wrapper storing cache timestamp alongside normalized results."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    query: str
    max_results: int
    cached_at: datetime
    results: list[SearchResult]


def _default_now() -> datetime:
    return datetime.now(UTC)


class SearchCache:
    """File-per-query JSON cache using SHA-256 keys and atomic writes."""

    def __init__(
        self,
        cache_dir: str | Path,
        *,
        ttl_hours: int = 168,
        now_fn: Callable[[], datetime] = _default_now,
    ) -> None:
        if ttl_hours < 1:
            raise ValueError("ttl_hours must be >= 1.")
        self.cache_dir = Path(cache_dir)
        self.ttl_hours = ttl_hours
        self._now_fn = now_fn

    @staticmethod
    def make_key(provider: str, query: str, max_results: int) -> str:
        """Compute a deterministic SHA-256 key for a normalized query request."""
        canonical = json.dumps(
            {
                "provider": provider.strip().lower(),
                "query": " ".join(query.lower().split()),
                "max_results": max_results,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _entry_path(self, provider: str, query: str, max_results: int) -> Path:
        safe_provider = provider.strip().lower()
        key = self.make_key(safe_provider, query, max_results)
        return self.cache_dir / safe_provider / f"{key}.json"

    def get(self, provider: str, query: str, max_results: int) -> list[SearchResult] | None:
        """Return cached results if present and within TTL, otherwise `None`."""
        path = self._entry_path(provider, query, max_results)
        if not path.is_file():
            return None

        try:
            raw = path.read_text(encoding="utf-8")
            entry = _CacheEntry.model_validate_json(raw)
        except (OSError, ValidationError, ValueError) as exc:
            logger.debug("Ignoring unreadable cache entry %s: %s", path, exc)
            return None

        cached_at = entry.cached_at
        if cached_at.tzinfo is None:
            cached_at = cached_at.replace(tzinfo=UTC)

        expires_at = cached_at + timedelta(hours=self.ttl_hours)
        if self._now_fn() >= expires_at:
            return None

        return entry.results

    def set(
        self,
        provider: str,
        query: str,
        max_results: int,
        results: list[SearchResult],
    ) -> Path:
        """Atomically persist search results to the cache directory."""
        target = self._entry_path(provider, query, max_results)
        target.parent.mkdir(parents=True, exist_ok=True)

        entry = _CacheEntry(
            provider=provider.strip().lower(),
            query=" ".join(query.split()),
            max_results=max_results,
            cached_at=self._now_fn(),
            results=results,
        )
        payload = entry.model_dump_json(indent=2) + "\n"

        # Write to a sibling temp file first so an interrupted run never leaves partial JSON.
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        return target
