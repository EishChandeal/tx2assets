"""Phase 4 ranking, deduplication, license tagging, and capping runner.

Role: Join downloaded assets with Phase 2 search metadata, normalize licenses,
deduplicate exact/near-duplicate files, score relevance via Gemini or heuristics,
cap each segment at `max_assets_per_segment`, and archive rejected files cleanly.
Inputs: `manifest.json`, optional `search_results.json`, `AppConfig`, and scorer.
Outputs: Updated `manifest.json`, archived overflow files, and `RankStageResult`.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from tx2assets.config import AppConfig
from tx2assets.rank.dedupe import dedupe_segment_assets
from tx2assets.rank.license import license_bonus, normalize_license
from tx2assets.rank.scorer import (
    AssetCandidateInput,
    AssetScore,
    HeuristicRelevanceScorer,
    RelevanceScorer,
    SegmentRankingInput,
)
from tx2assets.schema import Asset, AssetType, Manifest, RejectedAsset, Segment
from tx2assets.search.base import SearchResult, normalize_url_for_dedupe
from tx2assets.search.runner import ProjectSearchResults

logger = logging.getLogger("tx2assets")

_RETAINED_REJECTION_REASONS: frozenset[str] = frozenset(
    {"duplicate_sha256", "near_duplicate_image", "corrupt_image", "missing_file"}
)


class RankStageError(Exception):
    """Raised when Phase 4 cannot load `manifest.json` or initialize ranking."""


class _ArchivedIndex(BaseModel):
    """Stores rejected non-duplicate assets archived outside `{t_id}/` for re-ranking."""

    model_config = ConfigDict(extra="forbid")

    assets: list[Asset] = Field(default_factory=list)


@dataclass(slots=True)
class RankStageResult:
    """Summary metrics and updated manifest produced by `run_rank`."""

    manifest: Manifest
    manifest_path: Path
    total_segments: int
    ranked_segments: int
    skipped_segments: int
    kept_assets: int
    rejected_total: int
    rejected_by_reason: dict[str, int] = field(default_factory=dict)
    licenses_by_tag: dict[str, int] = field(default_factory=dict)
    estimated_llm_calls: int = 0


def _segment_dir(segment: Segment, config: AppConfig) -> Path:
    if segment.asset_location:
        return Path(segment.asset_location)
    return config.project_dir / segment.id


def _read_article_excerpt(path: Path, max_chars: int = 500) -> str:
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return " ".join(text.split())[:max_chars]


def _restore_archived_candidates(
    segment: Segment,
    seg_dir: Path,
    archive_dir: Path,
) -> list[Asset]:
    """Restore previously archived non-duplicate assets so `--stage rank` is idempotent."""
    index_path = archive_dir / "archived.json"
    if not index_path.is_file():
        return list(segment.assets)

    try:
        archived = _ArchivedIndex.model_validate_json(index_path.read_text(encoding="utf-8"))
    except Exception:
        return list(segment.assets)

    seg_dir.mkdir(parents=True, exist_ok=True)
    existing_urls = {normalize_url_for_dedupe(a.source_url) for a in segment.assets}
    restored: list[Asset] = list(segment.assets)

    for item in archived.assets:
        src = archive_dir / item.file
        dst = seg_dir / item.file
        norm_url = normalize_url_for_dedupe(item.source_url)
        if src.is_file() and not dst.exists() and norm_url not in existing_urls:
            shutil.move(str(src), str(dst))
            restored.append(item)
            existing_urls.add(norm_url)

    index_path.unlink(missing_ok=True)
    # Remove transient cap/low-relevance rejections; keep permanent dedupe/corrupt records.
    segment.rejected = [
        rej for rej in segment.rejected if rej.reason in _RETAINED_REJECTION_REASONS
    ]
    return restored


def _archive_or_delete_file(
    src_path: Path,
    *,
    archive_dir: Path,
    archive: bool,
) -> None:
    if not src_path.is_file():
        return
    if archive:
        archive_dir.mkdir(parents=True, exist_ok=True)
        dst_path = archive_dir / src_path.name
        if dst_path.exists():
            dst_path.unlink()
        shutil.move(str(src_path), str(dst_path))
    else:
        src_path.unlink(missing_ok=True)


def _select_top_assets(
    scored_assets: Sequence[tuple[Asset, AssetScore]],
    config: AppConfig,
) -> tuple[list[Asset], list[tuple[Asset, str]]]:
    """Filter by relevance floor, apply visual-first cap, and return `(kept, rejected)`."""
    eligible: list[tuple[float, float, int, Asset]] = []
    rejected: list[tuple[Asset, str]] = []

    for idx, (asset, score) in enumerate(scored_assets):
        updated = asset.model_copy(update={"relevance": score.relevance, "role": score.role})
        if score.relevance < config.min_relevance_score:
            rejected.append((updated, "low_relevance"))
            continue
        bonus = license_bonus(updated.license, prefer_open=config.prefer_open_licenses)
        eligible.append((score.relevance + bonus, score.relevance, idx, updated))

    # Highest combined score wins; ties favor raw relevance then original order.
    eligible.sort(key=lambda row: (row[0], row[1], -row[2]), reverse=True)

    cap = config.max_assets_per_segment
    article_cap = config.max_articles_per_segment

    kept: list[Asset] = []
    deferred_articles: list[Asset] = []
    article_count = 0

    for _, _, _, asset in eligible:
        if len(kept) >= cap:
            rejected.append((asset, "exceeded_segment_cap"))
            continue

        if asset.type is AssetType.ARTICLE and article_count >= article_cap:
            deferred_articles.append(asset)
            continue

        kept.append(asset)
        if asset.type is AssetType.ARTICLE:
            article_count += 1

    # Backfill empty slots with deferred articles only when visuals are scarce AND
    # the article meets a stronger relevance floor so weak off-topic hits don't dilute a segment.
    backfill_floor = max(config.min_relevance_score, 0.5)
    for art in deferred_articles:
        if len(kept) < cap and (art.relevance or 0.0) >= backfill_floor:
            kept.append(art)
        else:
            reason = (
                "low_relevance"
                if len(kept) < cap and (art.relevance or 0.0) < backfill_floor
                else "exceeded_segment_cap"
            )
            rejected.append((art, reason))

    return kept, rejected


def run_rank(
    manifest_path: str | Path,
    config: AppConfig,
    *,
    search_results_path: str | Path | None = None,
    scorer: RelevanceScorer | None = None,
    dry_run: bool = False,
) -> RankStageResult:
    """Deduplicate, license-tag, score, and cap downloaded assets per segment."""
    m_path = Path(manifest_path)
    if not m_path.is_file():
        raise RankStageError(f"Manifest not found at {m_path}. Run extract/search/fetch first.")

    sr_path = Path(search_results_path) if search_results_path else config.search_results_path
    search_lookup: dict[str, dict[str, SearchResult]] = {}
    if sr_path.is_file():
        try:
            sr_obj = ProjectSearchResults.load(sr_path)
            for seg_sr in sr_obj.segments:
                search_lookup[seg_sr.segment_id] = {
                    normalize_url_for_dedupe(item.url): item for item in seg_sr.results
                }
        except Exception as exc:
            logger.warning("Ignoring unreadable search_results.json (%s): %s", sr_path, exc)

    try:
        manifest = Manifest.load(m_path)
    except Exception as exc:
        raise RankStageError(f"Failed to load manifest {m_path}: {exc}") from exc

    active_segments = [seg for seg in manifest.segments if not seg.skip]
    skipped_segments = len(manifest.segments) - len(active_segments)

    if dry_run:
        est_calls = (
            max(1, (len(active_segments) + config.llm_batch_size - 1) // config.llm_batch_size)
            if active_segments
            else 0
        )
        return RankStageResult(
            manifest=manifest,
            manifest_path=m_path,
            total_segments=len(manifest.segments),
            ranked_segments=len(active_segments),
            skipped_segments=skipped_segments,
            kept_assets=sum(len(s.assets) for s in active_segments),
            rejected_total=sum(len(s.rejected) for s in active_segments),
            estimated_llm_calls=est_calls,
        )

    active_scorer = scorer or HeuristicRelevanceScorer()

    # Stage 1 per segment: restore archived candidates, normalize licenses, and dedupe BEFORE LLM.
    prepared: dict[str, list[Asset]] = {}
    ranking_inputs: list[SegmentRankingInput] = []
    rejected_by_reason: dict[str, int] = {}

    for segment in active_segments:
        seg_dir = _segment_dir(segment, config)
        archive_dir = config.rejected_dir / segment.id
        pool = _restore_archived_candidates(segment, seg_dir, archive_dir)
        seg_sr_map = search_lookup.get(segment.id, {})

        licensed_pool: list[Asset] = []
        for asset in pool:
            sr_item = seg_sr_map.get(normalize_url_for_dedupe(asset.source_url))
            license_tag = normalize_license(
                provider=sr_item.provider if sr_item else None,
                license_hint=sr_item.license_hint if sr_item else None,
                source_url=asset.source_url,
            )
            licensed_pool.append(asset.model_copy(update={"license": license_tag}))

        dedupe_res = dedupe_segment_assets(
            licensed_pool,
            seg_dir,
            phash_max_distance=config.phash_max_distance,
            dhash_max_distance=config.dhash_max_distance,
        )
        segment.rejected.extend(dedupe_res.rejected)

        kept_paths = {seg_dir / a.file for a in dedupe_res.kept}
        for rem_path in dedupe_res.removed_files:
            if rem_path not in kept_paths:
                rem_path.unlink(missing_ok=True)

        prepared[segment.id] = dedupe_res.kept
        cand_inputs: list[AssetCandidateInput] = []
        for idx, asset in enumerate(dedupe_res.kept):
            sr_item = seg_sr_map.get(normalize_url_for_dedupe(asset.source_url))
            excerpt = (
                _read_article_excerpt(seg_dir / asset.file)
                if asset.type is AssetType.ARTICLE
                else ""
            )
            cand_inputs.append(
                AssetCandidateInput(
                    asset_index=idx,
                    asset=asset,
                    title=sr_item.title if sr_item else "",
                    snippet=sr_item.snippet if sr_item else "",
                    provider=sr_item.provider if sr_item else "",
                    article_excerpt=excerpt,
                )
            )
        ranking_inputs.append(SegmentRankingInput(segment=segment, items=cand_inputs))

    # Stage 2: Score all deduplicated assets in batches.
    scores_by_seg = active_scorer.score_segments(ranking_inputs)

    kept_total = 0
    rejected_total = 0
    licenses_by_tag: dict[str, int] = {}

    # Stage 3: Filter, apply visual-first cap, archive/remove rejected files, and persist.
    for segment in active_segments:
        seg_dir = _segment_dir(segment, config)
        archive_dir = config.rejected_dir / segment.id
        deduped_assets = prepared.get(segment.id, [])
        seg_scores = scores_by_seg.get(segment.id, [])

        paired = list(zip(deduped_assets, seg_scores, strict=True))
        kept, dropped = _select_top_assets(paired, config)
        segment.assets = kept

        archived_records: list[Asset] = []
        kept_files = {a.file for a in kept}

        for dropped_asset, reason in dropped:
            segment.rejected.append(
                RejectedAsset(source_url=dropped_asset.source_url, reason=reason)
            )
            if dropped_asset.file not in kept_files:
                _archive_or_delete_file(
                    seg_dir / dropped_asset.file,
                    archive_dir=archive_dir,
                    archive=config.archive_rejected_files,
                )
                if config.archive_rejected_files:
                    archived_records.append(dropped_asset)

        if config.archive_rejected_files and archived_records:
            archive_dir.mkdir(parents=True, exist_ok=True)
            index_tmp = archive_dir / ".archived.json.tmp"
            index_tmp.write_text(
                _ArchivedIndex(assets=archived_records).model_dump_json(indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(index_tmp, archive_dir / "archived.json")

        kept_total += len(kept)
        for asset in kept:
            licenses_by_tag[asset.license] = licenses_by_tag.get(asset.license, 0) + 1

        rejected_total += len(segment.rejected)
        for rej in segment.rejected:
            rejected_by_reason[rej.reason] = rejected_by_reason.get(rej.reason, 0) + 1

    manifest.save(m_path)
    return RankStageResult(
        manifest=manifest,
        manifest_path=m_path,
        total_segments=len(manifest.segments),
        ranked_segments=len(active_segments),
        skipped_segments=skipped_segments,
        kept_assets=kept_total,
        rejected_total=rejected_total,
        rejected_by_reason=rejected_by_reason,
        licenses_by_tag=licenses_by_tag,
    )
