"""Phase 5 finalization runner: evidence tables, project README, and validation.

Role: Replace Phase 2 URL-only `evidence.md` files with full provenance tables,
write deterministic project-level `README.md`, and run streaming consistency validation.
Inputs: `manifest.json`, optional `search_results.json`, `AppConfig`, and flags.
Outputs: Written Markdown files, `ValidationReport`, and `FinalizeStageResult`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from tx2assets.config import AppConfig
from tx2assets.finalize.evidence import write_segment_evidence
from tx2assets.finalize.readme import write_project_readme
from tx2assets.finalize.validator import (
    ValidationReport,
    resolve_safe_segment_dir,
    validate_project,
)
from tx2assets.schema import Manifest
from tx2assets.search.base import SearchResult
from tx2assets.search.runner import ProjectSearchResults

logger = logging.getLogger("tx2assets")


class FinalizeStageError(Exception):
    """Raised when Phase 5 cannot load or validate `manifest.json`."""


@dataclass(slots=True)
class FinalizeStageResult:
    """Summary metrics, written paths, and validation report from `run_finalize`."""

    manifest: Manifest
    manifest_path: Path
    readme_path: Path
    report: ValidationReport
    evidence_paths: list[Path] = field(default_factory=list)
    dry_run: bool = False


def _load_search_results_map(sr_path: Path) -> dict[str, list[SearchResult]]:
    if not sr_path.is_file():
        return {}
    try:
        sr_obj = ProjectSearchResults.load(sr_path)
    except Exception as exc:
        logger.warning("Ignoring unreadable search_results.json (%s): %s", sr_path, exc)
        return {}
    return {seg.segment_id: list(seg.results) for seg in sr_obj.segments}


def run_finalize(
    manifest_path: str | Path,
    config: AppConfig,
    *,
    search_results_path: str | Path | None = None,
    dry_run: bool = False,
    include_unfetched: bool = True,
    orphan_is_error: bool = True,
    check_hashes: bool = True,
) -> FinalizeStageResult:
    """Generate final evidence tables + project README and validate consistency."""
    m_path = Path(manifest_path)
    if not m_path.is_file():
        raise FinalizeStageError(f"Manifest not found at {m_path}. Run extract first.")

    try:
        manifest = Manifest.load(m_path)
    except Exception as exc:
        raise FinalizeStageError(f"Failed to load manifest {m_path}: {exc}") from exc

    sr_path = Path(search_results_path) if search_results_path else config.search_results_path
    search_by_seg = _load_search_results_map(sr_path)

    planned_evidence: list[Path] = []
    evidence_paths: list[Path] = []
    readme_path = config.readme_path

    if dry_run:
        for segment in manifest.segments:
            seg_dir = resolve_safe_segment_dir(segment, manifest, config)
            if seg_dir is not None:
                planned_evidence.append(seg_dir / "evidence.md")
        report = validate_project(
            m_path,
            config,
            check_hashes=check_hashes,
            require_docs=False,
            orphan_is_error=orphan_is_error,
        )
        return FinalizeStageResult(
            manifest=manifest,
            manifest_path=m_path,
            readme_path=readme_path,
            report=report,
            evidence_paths=planned_evidence,
            dry_run=True,
        )

    for segment in manifest.segments:
        seg_dir = resolve_safe_segment_dir(segment, manifest, config)
        if seg_dir is None:
            if not segment.skip:
                logger.warning(
                    "Skipping evidence.md write for %s due to unsafe or missing asset_location.",
                    segment.id,
                )
            continue
        written = write_segment_evidence(
            segment,
            target_dir=seg_dir,
            search_results=search_by_seg.get(segment.id),
            include_unfetched=include_unfetched,
        )
        if written is not None:
            evidence_paths.append(written)

    write_project_readme(manifest, readme_path)

    report = validate_project(
        m_path,
        config,
        check_hashes=check_hashes,
        require_docs=True,
        orphan_is_error=orphan_is_error,
    )
    return FinalizeStageResult(
        manifest=manifest,
        manifest_path=m_path,
        readme_path=readme_path,
        report=report,
        evidence_paths=evidence_paths,
        dry_run=False,
    )
