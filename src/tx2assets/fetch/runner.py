"""Phase 3 asset fetching, validation, failure logging, and resumable runner.

Role: Read Phase 2 candidates from `{project_dir}/search_results.json`, schedule
diverse candidates per segment, download assets into `{root}/{project}/{t_id}/`,
record failures in `Segment.unscraped`, and checkpoint `manifest.json` per item.
Inputs: `Manifest` path, `ProjectSearchResults` path, `AppConfig`, and downloaders.
Outputs: Downloaded asset files, updated `manifest.json`, and `FetchStageResult`.
"""

from __future__ import annotations

import logging
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from tx2assets.config import AppConfig
from tx2assets.fetch.article import PlaywrightRenderFn, download_article
from tx2assets.fetch.classifier import ClassifiedURL, DownloadKind, classify_url
from tx2assets.fetch.image import download_binary_asset
from tx2assets.fetch.media import MediaDownloader, YtDlpMediaDownloader, download_nasa_details
from tx2assets.fetch.result import FetchOutcome
from tx2assets.fetch.robots import DomainRateLimiter, RobotsChecker
from tx2assets.schema import Asset, AssetType, FailureReason, Manifest, Segment, UnscrapedItem
from tx2assets.search.base import SearchResult, normalize_url_for_dedupe
from tx2assets.search.runner import ProjectSearchResults

logger = logging.getLogger("tx2assets")

_TYPE_PRIORITY: tuple[AssetType, ...] = (
    AssetType.IMAGE,
    AssetType.VIDEO,
    AssetType.ARTICLE,
    AssetType.AUDIO,
    AssetType.OTHER,
)
# Authenticated/open media APIs return CDN download links explicitly for API clients
# (for instance Pixabay's robots.txt blocks web crawlers on /get/ even for API links).
_API_DIRECT_MEDIA_PROVIDERS: frozenset[str] = frozenset({"pixabay", "wikimedia", "nasa", "youtube"})


class FetchStageError(Exception):
    """Raised when Phase 3 cannot load the manifest or search_results.json."""


@dataclass(slots=True)
class FetchStageResult:
    """Summary metrics and updated manifest produced by `run_fetch`."""

    manifest: Manifest
    manifest_path: Path
    total_segments: int
    fetched_segments: int
    skipped_segments: int
    downloaded_count: int
    resumed_skipped_count: int
    unscraped_count: int
    estimated_candidates: int
    downloaded_by_type: dict[str, int] = field(default_factory=dict)
    unscraped_by_reason: dict[str, int] = field(default_factory=dict)


def schedule_diverse_candidates(
    candidates: Sequence[SearchResult],
    *,
    blocked_extensions: Sequence[str],
) -> list[tuple[SearchResult, ClassifiedURL]]:
    """Interleave candidates round-robin across asset types and providers.

    Keeping one type or social-login domain from starving a segment ensures the
    `max_downloads_per_segment` budget captures photos, video, and articles.
    """
    seen_urls: set[str] = set()
    primary_buckets: dict[AssetType, deque[tuple[SearchResult, ClassifiedURL]]] = defaultdict(deque)
    forum_tail: list[tuple[SearchResult, ClassifiedURL]] = []

    for item in candidates:
        norm = normalize_url_for_dedupe(item.url)
        if not norm or norm in seen_urls:
            continue
        seen_urls.add(norm)

        classified = classify_url(
            item.url,
            source_type_hint=item.source_type,
            blocked_extensions=blocked_extensions,
        )
        if classified.kind is DownloadKind.FORUM:
            forum_tail.append((item, classified))
        else:
            primary_buckets[classified.asset_type].append((item, classified))

    ordered: list[tuple[SearchResult, ClassifiedURL]] = []
    while any(primary_buckets.values()):
        for asset_type in _TYPE_PRIORITY:
            bucket = primary_buckets.get(asset_type)
            if bucket:
                ordered.append(bucket.popleft())

    ordered.extend(forum_tail)
    return ordered


def _segment_dir(segment: Segment, config: AppConfig) -> Path:
    if segment.asset_location:
        return Path(segment.asset_location)
    return config.project_dir / segment.id


def _dispatch_download(
    candidate: SearchResult,
    classified: ClassifiedURL,
    *,
    target_dir: Path,
    index: int,
    config: AppConfig,
    client: httpx.Client,
    media_downloader: MediaDownloader,
    playwright_renderer: PlaywrightRenderFn | None,
) -> FetchOutcome:
    """Route a classified URL to its matching Phase 3 downloader."""
    max_bytes = config.max_file_size_mb * 1024 * 1024
    user_agent = config.wikimedia_user_agent
    label = candidate.title or classified.asset_type.value

    if classified.kind is DownloadKind.UNSUPPORTED:
        return FetchOutcome.fail(
            FailureReason.UNSUPPORTED,
            classified.reason or "unsupported_url",
        )

    if classified.kind in (DownloadKind.IMAGE, DownloadKind.DIRECT_MEDIA):
        return download_binary_asset(
            candidate.url,
            asset_type=classified.asset_type,
            target_dir=target_dir,
            index=index,
            label=label,
            client=client,
            user_agent=user_agent,
            max_bytes=max_bytes,
            allowed_image_extensions=config.allowed_image_extensions,
        )

    if classified.kind is DownloadKind.NASA_DETAILS:
        return download_nasa_details(
            candidate.url,
            asset_type=classified.asset_type,
            target_dir=target_dir,
            index=index,
            label=label,
            client=client,
            user_agent=user_agent,
            max_bytes=max_bytes,
        )

    if classified.kind is DownloadKind.PLATFORM_MEDIA:
        return media_downloader.download(
            candidate.url,
            asset_type=classified.asset_type,
            target_dir=target_dir,
            index=index,
            label=label,
        )

    return download_article(
        candidate.url,
        target_dir=target_dir,
        index=index,
        label=label,
        client=client,
        user_agent=user_agent,
        max_bytes=max_bytes,
        timeout_s=float(config.request_timeout_s),
        enable_playwright_fallback=config.enable_playwright_fallback,
        playwright_renderer=playwright_renderer,
    )


def run_fetch(
    manifest_path: str | Path,
    search_results_path: str | Path,
    config: AppConfig,
    *,
    dry_run: bool = False,
    retry_failed: bool = False,
    http_client: httpx.Client | None = None,
    media_downloader: MediaDownloader | None = None,
    robots_checker: RobotsChecker | None = None,
    domain_limiter: DomainRateLimiter | None = None,
    playwright_renderer: PlaywrightRenderFn | None = None,
) -> FetchStageResult:
    """Download candidate assets per segment with validation and per-item checkpointing."""
    m_path = Path(manifest_path)
    sr_path = Path(search_results_path)

    if not m_path.is_file():
        raise FetchStageError(f"Manifest not found at {m_path}. Run extract/search first.")
    if not sr_path.is_file():
        raise FetchStageError(
            f"Search results not found at {sr_path}. Run --stage search before --stage fetch."
        )

    try:
        manifest = Manifest.load(m_path)
        search_results = ProjectSearchResults.load(sr_path)
    except Exception as exc:
        raise FetchStageError(f"Failed to load Phase 3 inputs: {exc}") from exc

    candidates_by_seg = {seg.segment_id: seg.results for seg in search_results.segments}
    allowed_types = set(config.allowed_asset_types)

    estimated_candidates = 0
    fetched_segments = 0
    skipped_segments = 0

    for seg in manifest.segments:
        if seg.skip:
            skipped_segments += 1
            continue
        fetched_segments += 1
        scheduled = schedule_diverse_candidates(
            candidates_by_seg.get(seg.id, []),
            blocked_extensions=config.blocked_extensions,
        )
        estimated_candidates += min(len(scheduled), config.max_downloads_per_segment)

    if dry_run:
        logger.info(
            "Fetch dry run: %d active segment(s), up to %d candidate download(s).",
            fetched_segments,
            estimated_candidates,
        )
        return FetchStageResult(
            manifest=manifest,
            manifest_path=m_path,
            total_segments=len(manifest.segments),
            fetched_segments=fetched_segments,
            skipped_segments=skipped_segments,
            downloaded_count=0,
            resumed_skipped_count=0,
            unscraped_count=0,
            estimated_candidates=estimated_candidates,
        )

    owns_client = http_client is None
    client = http_client or httpx.Client(
        timeout=float(config.request_timeout_s),
        follow_redirects=True,
        max_redirects=5,
    )
    owns_robots = robots_checker is None
    robots = robots_checker or RobotsChecker(
        client=client,
        user_agent=config.wikimedia_user_agent,
        enabled=config.respect_robots_txt,
    )
    limiter = domain_limiter or DomainRateLimiter(min_delay_s=config.domain_min_delay_s)
    yt_downloader = media_downloader or YtDlpMediaDownloader(
        max_duration_s=config.max_video_duration_s,
        max_bytes=config.max_file_size_mb * 1024 * 1024,
        timeout_s=float(config.request_timeout_s),
    )

    downloaded_count = 0
    resumed_skipped_count = 0
    unscraped_count = 0
    downloaded_by_type: dict[str, int] = {}
    unscraped_by_reason: dict[str, int] = {}

    try:
        for segment in manifest.segments:
            if segment.skip:
                continue

            seg_dir = _segment_dir(segment, config)
            seg_dir.mkdir(parents=True, exist_ok=True)

            # Drop stale asset entries whose files were deleted from disk so resume repairs them.
            valid_assets = [asset for asset in segment.assets if (seg_dir / asset.file).is_file()]
            if len(valid_assets) != len(segment.assets):
                segment.assets = valid_assets
                manifest.save(m_path)

            done_urls = {normalize_url_for_dedupe(a.source_url) for a in segment.assets}
            if retry_failed:
                segment.unscraped = []
                manifest.save(m_path)
            else:
                done_urls.update(normalize_url_for_dedupe(u.url) for u in segment.unscraped)

            scheduled = schedule_diverse_candidates(
                candidates_by_seg.get(segment.id, []),
                blocked_extensions=config.blocked_extensions,
            )

            next_index = len(segment.assets) + 1
            for candidate, classified in scheduled:
                if len(segment.assets) >= config.max_downloads_per_segment:
                    break

                norm_url = normalize_url_for_dedupe(candidate.url)
                if norm_url in done_urls:
                    resumed_skipped_count += 1
                    continue

                if classified.asset_type not in allowed_types:
                    segment.unscraped.append(
                        UnscrapedItem(
                            url=candidate.url,
                            reason=FailureReason.UNSUPPORTED,
                            note=f"disallowed_asset_type:{classified.asset_type.value}",
                        )
                    )
                    done_urls.add(norm_url)
                    manifest.save(m_path)
                    continue

                if (
                    classified.kind is not DownloadKind.UNSUPPORTED
                    and candidate.provider not in _API_DIRECT_MEDIA_PROVIDERS
                    and not robots.is_allowed(candidate.url)
                ):
                    segment.unscraped.append(
                        UnscrapedItem(
                            url=candidate.url,
                            reason=FailureReason.ROBOTS_BLOCKED,
                            note="disallowed_by_robots_txt",
                        )
                    )
                    done_urls.add(norm_url)
                    manifest.save(m_path)
                    continue

                if classified.kind not in (DownloadKind.UNSUPPORTED, DownloadKind.PLATFORM_MEDIA):
                    limiter.wait(candidate.url)

                outcome = _dispatch_download(
                    candidate,
                    classified,
                    target_dir=seg_dir,
                    index=next_index,
                    config=config,
                    client=client,
                    media_downloader=yt_downloader,
                    playwright_renderer=playwright_renderer,
                )

                if outcome.success and outcome.file and outcome.asset_type:
                    segment.assets.append(
                        Asset(
                            file=outcome.file,
                            type=outcome.asset_type,
                            source_url=candidate.url,
                            license="unknown",
                            sha256=outcome.sha256,
                        )
                    )
                    next_index += 1
                    downloaded_count += 1
                    tkey = outcome.asset_type.value
                    downloaded_by_type[tkey] = downloaded_by_type.get(tkey, 0) + 1
                else:
                    reason = outcome.failure_reason or FailureReason.OTHER
                    segment.unscraped.append(
                        UnscrapedItem(
                            url=candidate.url,
                            reason=reason,
                            note=outcome.failure_note,
                        )
                    )
                    unscraped_count += 1
                    rkey = reason.value
                    unscraped_by_reason[rkey] = unscraped_by_reason.get(rkey, 0) + 1

                done_urls.add(norm_url)
                # Save after every item so crashes mid-segment never leave orphan files.
                manifest.save(m_path)

    finally:
        if owns_robots:
            robots.close()
        if owns_client:
            client.close()

    return FetchStageResult(
        manifest=manifest,
        manifest_path=m_path,
        total_segments=len(manifest.segments),
        fetched_segments=fetched_segments,
        skipped_segments=skipped_segments,
        downloaded_count=downloaded_count,
        resumed_skipped_count=resumed_skipped_count,
        unscraped_count=unscraped_count,
        estimated_candidates=estimated_candidates,
        downloaded_by_type=downloaded_by_type,
        unscraped_by_reason=unscraped_by_reason,
    )
