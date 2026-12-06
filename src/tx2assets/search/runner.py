"""Phase 2 query generation and multi-provider search runner.

Role: Populate `Segment.queries` in `manifest.json`, query enabled providers
through the shared disk cache and rate-limit/quota guards, save durable
candidates in `{project_dir}/search_results.json`, and write URL-only `evidence.md`.
Inputs: An existing `Manifest` (or path), `AppConfig`, and `SearchProvider` list.
Outputs: Updated `manifest.json`, `{project_dir}/search_results.json`, segment
`evidence.md` files, and a `SearchStageResult` summary.
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from tx2assets.config import AppConfig, redact_secrets
from tx2assets.query_builder import build_queries_for_segment
from tx2assets.schema import AssetType, Manifest, Segment
from tx2assets.search.base import (
    SearchAuthError,
    SearchError,
    SearchProvider,
    SearchResult,
    normalize_url_for_dedupe,
)
from tx2assets.search.cache import SearchCache
from tx2assets.search.evidence import write_segment_evidence_urls
from tx2assets.search.ratelimit import QuotaTracker

logger = logging.getLogger("tx2assets")

_VIDEO_INTENT_KEYWORDS: tuple[str, ...] = (
    "footage",
    "video",
    "clip",
    "documentary",
    "interview",
    "news",
    "film",
    "reel",
    "animation",
    "speech",
)


class SearchStageError(Exception):
    """Raised when the Phase 2 search stage cannot load inputs or run."""


class SegmentSearchResults(BaseModel):
    """Candidate search results collected for one transcript segment."""

    model_config = ConfigDict(extra="forbid")

    segment_id: str
    queries: list[str] = Field(default_factory=list)
    results: list[SearchResult] = Field(default_factory=list)


class ProjectSearchResults(BaseModel):
    """Durable project-level Phase 2 candidate index (`search_results.json`)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    project: str
    segments: list[SegmentSearchResults] = Field(default_factory=list)
    provider_errors: dict[str, str] = Field(default_factory=dict)

    def save(self, path: str | Path) -> Path:
        """Atomically serialize and write search_results.json to disk."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.model_dump_json(indent=2) + "\n"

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

    @classmethod
    def load(cls, path: str | Path) -> ProjectSearchResults:
        """Load and validate a project search_results.json file."""
        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))


@dataclass(slots=True)
class SearchStageResult:
    """Summary and outputs produced by `run_search`."""

    manifest: Manifest
    manifest_path: Path
    search_results_path: Path
    total_segments: int
    searched_segments: int
    skipped_segments: int
    total_queries: int
    total_candidates: int
    cache_hits: int
    network_calls: int
    estimated_network_calls: int
    provider_calls: dict[str, int] = field(default_factory=dict)
    provider_errors: dict[str, str] = field(default_factory=dict)


def _video_intent_score(segment: Segment) -> int:
    """Score how strongly a segment's visual_intent asks for video/footage."""
    joined = " ".join(segment.visual_intent).lower()
    return sum(1 for kw in _VIDEO_INTENT_KEYWORDS if kw in joined)


def _select_youtube_queries(
    segments: Sequence[Segment],
    config: AppConfig,
) -> dict[str, set[str]]:
    """Select high-value queries per segment for YouTube within its daily-safe cap.

    YouTube Data API v3 limits `search.list` to ~100 calls/day, so we restrict
    calls per segment and prioritize segments whose visual_intent asks for footage.
    """
    if AssetType.VIDEO not in config.allowed_asset_types:
        return {}

    cap = config.provider_max_calls_per_run.get("youtube")
    per_seg_limit = config.youtube_max_queries_per_segment
    candidates: list[tuple[int, int, str, list[str]]] = []

    for idx, seg in enumerate(segments):
        if seg.skip or not seg.queries:
            continue
        chosen = list(seg.queries[:per_seg_limit])
        candidates.append((_video_intent_score(seg), -idx, seg.id, chosen))

    # Higher video_intent score wins first; ties preserve natural segment order.
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

    selected: dict[str, set[str]] = {}
    remaining = cap
    for _, _, seg_id, chosen in candidates:
        if remaining is not None:
            if remaining <= 0:
                break
            chosen = chosen[:remaining]
            remaining -= len(chosen)
        if chosen:
            selected[seg_id] = set(chosen)
    return selected


def _filter_and_dedupe_results(
    items: Sequence[SearchResult],
    allowed_types: set[AssetType],
    seen_urls: set[str],
) -> list[SearchResult]:
    """Filter results by allowed_asset_types and deduplicate across providers/queries."""
    kept: list[SearchResult] = []
    for item in items:
        if item.source_type not in allowed_types:
            continue
        norm_url = normalize_url_for_dedupe(item.url)
        if norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        kept.append(item)
    return kept


def run_search(
    manifest_or_path: Manifest | str | Path,
    config: AppConfig,
    providers: Sequence[SearchProvider],
    *,
    dry_run: bool = False,
    use_cache: bool = True,
    cache: SearchCache | None = None,
) -> SearchStageResult:
    """Generate queries for non-skipped segments, run searches, and save outputs."""
    manifest_path = config.project_dir / "manifest.json"
    if isinstance(manifest_or_path, Manifest):
        manifest = manifest_or_path.model_copy(deep=True)
    else:
        source_path = Path(manifest_or_path)
        manifest_path = source_path
        if not source_path.is_file():
            raise SearchStageError(
                f"Manifest not found at {source_path}. Run extraction first before --stage search."
            )
        try:
            manifest = Manifest.load(source_path)
        except Exception as exc:
            raise SearchStageError(f"Failed to load manifest {source_path}: {exc}") from exc

    searched_segments = 0
    skipped_segments = 0
    total_queries = 0

    for segment in manifest.segments:
        if segment.skip:
            segment.queries = []
            skipped_segments += 1
            continue
        segment.queries = build_queries_for_segment(
            segment,
            min_queries=config.min_queries_per_segment,
            max_queries=config.max_queries_per_segment,
        )
        searched_segments += 1
        total_queries += len(segment.queries)

    active_cache = cache or SearchCache(
        config.resolved_search_cache_dir,
        ttl_hours=config.search_cache_ttl_hours,
    )
    youtube_allowed = _select_youtube_queries(manifest.segments, config)
    allowed_types = set(config.allowed_asset_types)
    secrets = config.all_secrets()

    estimated_calls = 0
    for segment in manifest.segments:
        if segment.skip:
            continue
        for query in segment.queries:
            for provider in providers:
                if provider.name == "youtube" and query not in youtube_allowed.get(
                    segment.id, set()
                ):
                    continue
                if use_cache and active_cache.get(
                    provider.name, query, config.max_results_per_query
                ):
                    continue
                estimated_calls += 1

    if dry_run:
        manifest.save(manifest_path)
        logger.info(
            "Search dry run complete: %d segments, %d queries, estimated %d network call(s).",
            searched_segments,
            total_queries,
            estimated_calls,
        )
        return SearchStageResult(
            manifest=manifest,
            manifest_path=manifest_path,
            search_results_path=config.search_results_path,
            total_segments=len(manifest.segments),
            searched_segments=searched_segments,
            skipped_segments=skipped_segments,
            total_queries=total_queries,
            total_candidates=0,
            cache_hits=0,
            network_calls=0,
            estimated_network_calls=estimated_calls,
        )

    quota = QuotaTracker(config.provider_max_calls_per_run)
    disabled_providers: set[str] = set()
    provider_errors: dict[str, str] = {}
    cache_hits = 0
    network_calls = 0
    total_candidates = 0
    segment_entries: list[SegmentSearchResults] = []

    for segment in manifest.segments:
        if segment.skip:
            continue

        seen_urls: set[str] = set()
        segment_results: list[SearchResult] = []

        for query in segment.queries:
            for provider in providers:
                pname = provider.name
                if pname == "youtube" and query not in youtube_allowed.get(segment.id, set()):
                    continue
                if pname in disabled_providers:
                    continue

                raw_items: list[SearchResult] | None = None
                if use_cache:
                    raw_items = active_cache.get(pname, query, config.max_results_per_query)
                    if raw_items is not None:
                        cache_hits += 1

                if raw_items is None:
                    if not quota.can_call(pname):
                        msg = f"Per-run call cap reached ({quota.cap(pname)})."
                        logger.warning("Disabling %s for remainder of run: %s", pname, msg)
                        provider_errors.setdefault(pname, msg)
                        disabled_providers.add(pname)
                        continue

                    try:
                        quota.record_call(pname)
                        network_calls += 1
                        raw_items = provider.search(query, max_results=config.max_results_per_query)
                        if use_cache:
                            active_cache.set(pname, query, config.max_results_per_query, raw_items)
                    except SearchAuthError as exc:
                        safe_msg = redact_secrets(str(exc), secrets)
                        logger.error("Authentication failed for %s: %s", pname, safe_msg)
                        provider_errors[pname] = safe_msg
                        disabled_providers.add(pname)
                        continue
                    except SearchError as exc:
                        safe_msg = redact_secrets(str(exc), secrets)
                        logger.warning(
                            "Provider %s failed for query %r: %s", pname, query, safe_msg
                        )
                        provider_errors[pname] = safe_msg
                        continue

                segment_results.extend(
                    _filter_and_dedupe_results(raw_items, allowed_types, seen_urls)
                )

        total_candidates += len(segment_results)
        segment_entries.append(
            SegmentSearchResults(
                segment_id=segment.id,
                queries=list(segment.queries),
                results=segment_results,
            )
        )
        write_segment_evidence_urls(
            segment,
            segment_results,
            fallback_dir=config.project_dir / segment.id,
        )

    project_results = ProjectSearchResults(
        project=manifest.project,
        segments=segment_entries,
        provider_errors=provider_errors,
    )
    project_results.save(config.search_results_path)
    manifest.save(manifest_path)

    provider_calls = {p.name: quota.used(p.name) for p in providers if quota.used(p.name) > 0}

    return SearchStageResult(
        manifest=manifest,
        manifest_path=manifest_path,
        search_results_path=config.search_results_path,
        total_segments=len(manifest.segments),
        searched_segments=searched_segments,
        skipped_segments=skipped_segments,
        total_queries=total_queries,
        total_candidates=total_candidates,
        cache_hits=cache_hits,
        network_calls=network_calls,
        estimated_network_calls=estimated_calls,
        provider_calls=provider_calls,
        provider_errors=provider_errors,
    )
