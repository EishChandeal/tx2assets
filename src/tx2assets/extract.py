"""Phase 1 transcript segmentation and entity extraction pipeline."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

from tx2assets.config import AppConfig
from tx2assets.llm.base import LLMAuthError, LLMClient, LLMError, SegmentExtraction
from tx2assets.schema import Entities, Manifest, Segment
from tx2assets.segmenter import SegmentDraft, segment_transcript

logger = logging.getLogger("tx2assets")


class ExtractionError(Exception):
    """Raised when the transcript cannot be read or contains no extractable content."""


@dataclass(slots=True)
class ExtractionResult:
    """Summary and manifest produced by `run_extraction`."""

    manifest: Manifest
    manifest_path: Path
    total_segments: int
    extracted_count: int
    skipped_count: int
    failed_count: int
    total_batches: int
    failed_batches: int
    estimated_api_calls: int
    failed_segment_ids: list[str] = field(default_factory=list)

    @property
    def all_batches_failed(self) -> bool:
        """Return True if at least one LLM batch was attempted and every batch failed."""
        return self.total_batches > 0 and self.failed_batches == self.total_batches


def _entities_are_empty(entities: Entities) -> bool:
    """Return True if every entity category list is empty."""
    return not any(
        (
            entities.people,
            entities.places,
            entities.dates,
            entities.events,
            entities.organizations,
            entities.concepts,
        )
    )


def _read_transcript(transcript_path: Path) -> str:
    """Read a UTF-8 transcript (tolerating BOM) and ensure it is non-empty."""
    path = transcript_path.expanduser()
    if not path.exists():
        raise ExtractionError(f"Transcript file not found: {path}")
    if not path.is_file():
        raise ExtractionError(f"Transcript path is not a file: {path}")

    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ExtractionError(f"Failed to read transcript {path}: {exc}") from exc

    if not text.strip():
        raise ExtractionError(f"Transcript file is empty: {path}")
    return text


def _asset_location_for(config: AppConfig, segment_id: str) -> str:
    """Return POSIX-style `{root}/{project}/{id}` path string without creating folders."""
    return (config.project_dir / segment_id).as_posix()


def _build_segment_from_extraction(
    draft: SegmentDraft,
    extraction: SegmentExtraction,
    config: AppConfig,
) -> Segment:
    """Convert an LLM extraction into a schema-valid Segment."""
    skip = extraction.skip or _entities_are_empty(extraction.entities)
    visual_intent = [] if skip else list(extraction.visual_intent)
    asset_location = None if skip else _asset_location_for(config, draft.id)

    return Segment(
        id=draft.id,
        text=draft.text,
        skip=skip,
        entities=extraction.entities,
        visual_intent=visual_intent,
        queries=[],
        asset_location=asset_location,
        assets=[],
        unscraped=[],
        rejected=[],
    )


def _build_unextracted_segment(draft: SegmentDraft, config: AppConfig) -> Segment:
    """Build a fallback Segment (`skip=False`, empty entities) for dry-run or failures."""
    return Segment(
        id=draft.id,
        text=draft.text,
        skip=False,
        entities=Entities(),
        visual_intent=[],
        queries=[],
        asset_location=_asset_location_for(config, draft.id),
        assets=[],
        unscraped=[],
        rejected=[],
    )


def run_extraction(
    transcript_path: str | Path,
    config: AppConfig,
    llm_client: LLMClient | None = None,
    *,
    dry_run: bool = False,
) -> ExtractionResult:
    """Segment a transcript, run batched entity extraction, and save manifest.json."""
    text = _read_transcript(Path(transcript_path))
    drafts = segment_transcript(
        text,
        mode=config.segmentation_mode,
        min_chars=config.min_segment_chars,
    )
    if not drafts:
        raise ExtractionError(f"Transcript produced no usable segments: {transcript_path}")

    estimated_calls = math.ceil(len(drafts) / config.llm_batch_size)
    manifest_path = config.project_dir / "manifest.json"

    if dry_run:
        segments = [_build_unextracted_segment(draft, config) for draft in drafts]
        manifest = Manifest(
            project=config.project_name,
            root=config.root_dir.as_posix(),
            segments=segments,
        )
        manifest.save(manifest_path)
        logger.info(
            "Dry run complete: %d segments, estimated %d API call(s); wrote %s",
            len(segments),
            estimated_calls,
            manifest_path,
        )
        return ExtractionResult(
            manifest=manifest,
            manifest_path=manifest_path,
            total_segments=len(segments),
            extracted_count=0,
            skipped_count=0,
            failed_count=0,
            total_batches=0,
            failed_batches=0,
            estimated_api_calls=estimated_calls,
        )

    if llm_client is None:
        raise ValueError("llm_client is required when dry_run is False.")

    segments_out: list[Segment] = []
    extracted_count = 0
    skipped_count = 0
    failed_count = 0
    failed_segment_ids: list[str] = []
    total_batches = estimated_calls
    failed_batches = 0

    batches = [
        drafts[i : i + config.llm_batch_size] for i in range(0, len(drafts), config.llm_batch_size)
    ]

    for batch_index, batch in enumerate(batches):
        batch_ids = [draft.id for draft in batch]
        try:
            extractions = llm_client.extract(batch)
            by_id = {item.segment_id: item for item in extractions}
            missing = [seg_id for seg_id in batch_ids if seg_id not in by_id]
            if missing:
                raise LLMError(f"Missing extraction for segment_id(s): {', '.join(missing)}")
        except LLMAuthError as exc:
            logger.error("LLM authentication failed on batch %d: %s", batch_index + 1, exc)
            for remaining_batch in batches[batch_index:]:
                failed_batches += 1
                for draft in remaining_batch:
                    segments_out.append(_build_unextracted_segment(draft, config))
                    failed_count += 1
                    failed_segment_ids.append(draft.id)
            break
        except LLMError as exc:
            failed_batches += 1
            logger.warning(
                "Batch failed permanently for segment(s) [%s]: %s",
                ", ".join(batch_ids),
                exc,
            )
            for draft in batch:
                segments_out.append(_build_unextracted_segment(draft, config))
                failed_count += 1
                failed_segment_ids.append(draft.id)
            continue

        for draft in batch:
            segment = _build_segment_from_extraction(draft, by_id[draft.id], config)
            segments_out.append(segment)
            if segment.skip:
                skipped_count += 1
            else:
                extracted_count += 1

    manifest = Manifest(
        project=config.project_name,
        root=config.root_dir.as_posix(),
        segments=segments_out,
    )
    manifest.save(manifest_path)

    return ExtractionResult(
        manifest=manifest,
        manifest_path=manifest_path,
        total_segments=len(segments_out),
        extracted_count=extracted_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        total_batches=total_batches,
        failed_batches=failed_batches,
        estimated_api_calls=estimated_calls,
        failed_segment_ids=failed_segment_ids,
    )
