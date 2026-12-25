"""End-to-end pipeline orchestrator for tx2assets (Phase 6).

Role: Run any contiguous slice of `extract -> search -> fetch -> rank -> finalize`
with upfront preflight checks, overwrite/reset guards, single-init logging compatibility,
read-only dry-run planning, per-stage timing, and copy-pasteable resume commands.
Inputs: `AppConfig`, optional `transcript_path`, stage-range bounds, and injectable clients.
Outputs: `PipelineResult` containing per-stage `StageOutcome` records and stage results.
"""

from __future__ import annotations

import logging
import math
import shlex
import shutil
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import httpx

from tx2assets.config import AppConfig, ConfigError
from tx2assets.extract import ExtractionError, ExtractionResult, run_extraction
from tx2assets.fetch import FetchStageError, FetchStageResult, run_fetch
from tx2assets.fetch.media import MediaDownloader
from tx2assets.finalize import FinalizeStageError, FinalizeStageResult, run_finalize
from tx2assets.llm import GeminiClient, LLMAuthError, LLMClient
from tx2assets.rank import (
    GeminiRelevanceScorer,
    HeuristicRelevanceScorer,
    RankStageError,
    RankStageResult,
    RelevanceScorer,
    run_rank,
)
from tx2assets.schema import SEGMENT_ID_PATTERN, Manifest
from tx2assets.search import (
    RateLimiter,
    SearchProvider,
    SearchStageError,
    SearchStageResult,
    build_providers,
    run_search,
)
from tx2assets.segmenter import segment_transcript

logger = logging.getLogger("tx2assets")

PIPELINE_STAGES: tuple[str, ...] = ("extract", "search", "fetch", "rank", "finalize")


class StageStatus(StrEnum):
    """Execution status recorded for each stage in a pipeline run."""

    COMPLETED = "completed"
    PLANNED = "planned"
    SKIPPED = "skipped"
    FAILED = "failed"


class PipelineError(Exception):
    """Raised when pipeline preflight checks, stage-range bounds, or guards fail."""


@dataclass(slots=True)
class StageOutcome:
    """Timing, status, and concise summary for one pipeline stage."""

    stage: str
    status: StageStatus
    duration_s: float = 0.0
    summary: str = ""
    error: str | None = None


@dataclass(slots=True)
class PipelineResult:
    """Aggregated outcome returned by `run_pipeline`."""

    project: str
    manifest_path: Path
    stages: list[StageOutcome] = field(default_factory=list)
    dry_run: bool = False
    failed_stage: str | None = None
    total_duration_s: float = 0.0
    extraction: ExtractionResult | None = None
    search: SearchStageResult | None = None
    fetch: FetchStageResult | None = None
    rank: RankStageResult | None = None
    finalize: FinalizeStageResult | None = None

    @property
    def ok(self) -> bool:
        """Return True when no stage failed and finalize (if run) reported zero errors."""
        if self.failed_stage is not None:
            return False
        if self.finalize is not None and not self.finalize.report.ok:
            return False
        return True


def resolve_stage_slice(
    from_stage: str | None = None,
    until_stage: str | None = None,
) -> tuple[str, ...]:
    """Resolve and validate the contiguous slice of pipeline stages to run."""
    start_idx = 0
    end_idx = len(PIPELINE_STAGES) - 1

    if from_stage is not None:
        if from_stage not in PIPELINE_STAGES:
            raise PipelineError(
                f"Unknown --from-stage {from_stage!r}; choose from {', '.join(PIPELINE_STAGES)}."
            )
        start_idx = PIPELINE_STAGES.index(from_stage)

    if until_stage is not None:
        if until_stage not in PIPELINE_STAGES:
            raise PipelineError(
                f"Unknown --until-stage {until_stage!r}; choose from {', '.join(PIPELINE_STAGES)}."
            )
        end_idx = PIPELINE_STAGES.index(until_stage)

    if start_idx > end_idx:
        raise PipelineError(
            f"Invalid stage range: --from-stage {from_stage!r} comes after "
            f"--until-stage {until_stage!r}."
        )

    return PIPELINE_STAGES[start_idx : end_idx + 1]


def _manifest_has_downstream_data(manifest_path: Path) -> bool:
    """Return True if an existing manifest already holds search/fetch/rank outputs."""
    try:
        manifest = Manifest.load(manifest_path)
    except Exception:
        return True
    return any(
        seg.queries or seg.assets or seg.unscraped or seg.rejected for seg in manifest.segments
    )


def _check_overwrite_guard(manifest_path: Path, config: AppConfig, *, force: bool) -> None:
    """Block accidental clobbering of populated manifests unless `--force` is passed."""
    if force or not manifest_path.is_file():
        return
    if _manifest_has_downstream_data(manifest_path):
        resume = build_resume_command("search", config)
        raise PipelineError(
            f"Existing manifest at {manifest_path} already contains pipeline outputs. "
            f"Pass --force to reset and re-extract, or resume with: {resume}"
        )


def _is_within_project_dir(target: Path, project_dir: Path) -> bool:
    """Return True if `target` resolves strictly inside `project_dir`."""
    try:
        rel = target.resolve().relative_to(project_dir.resolve())
    except (OSError, ValueError):
        return False
    return len(rel.parts) > 0


def _reset_project_outputs(config: AppConfig) -> None:
    """Remove stale generated outputs inside `project_dir` when `--force` re-extracts.

    Preserves `logs/` and any unrelated user files outside `t_XX/`, `.rejected/`,
    `search_results.json`, and `README.md`.
    """
    proj_dir = config.project_dir
    if not proj_dir.is_dir():
        return

    for entry in list(proj_dir.iterdir()):
        if not _is_within_project_dir(entry, proj_dir):
            continue
        if entry.is_dir() and (
            SEGMENT_ID_PATTERN.fullmatch(entry.name) or entry.name == ".rejected"
        ):
            shutil.rmtree(entry)
        elif entry.is_file() and entry.name in {"search_results.json", "README.md"}:
            entry.unlink(missing_ok=True)


def build_resume_command(
    stage: str,
    config: AppConfig,
    *,
    transcript_path: Path | None = None,
    config_path: Path | None = None,
    until_stage: str | None = None,
    use_cache: bool = True,
    retry_failed: bool = False,
    no_llm: bool = False,
    strict: bool = False,
) -> str:
    """Build a shell-safe command line to resume the pipeline from `stage`."""
    parts = ["python", "run.py"]
    if stage == "extract" and transcript_path is not None:
        parts.append(str(transcript_path))
    parts.extend(["--stage", "all"])
    if stage != "extract":
        parts.extend(["--from-stage", stage])
    if until_stage is not None:
        parts.extend(["--until-stage", until_stage])
    if config_path is not None:
        parts.extend(["--config", str(config_path)])
    parts.extend(["--root", config.root_dir.as_posix(), "--project", config.project_name])
    if not use_cache:
        parts.append("--no-cache")
    if retry_failed:
        parts.append("--retry-failed")
    if no_llm:
        parts.append("--no-llm")
    if strict:
        parts.append("--strict")
    return shlex.join(parts)


def preflight_pipeline(
    config: AppConfig,
    stages: Sequence[str],
    *,
    transcript_path: Path | None = None,
    dry_run: bool = False,
    force: bool = False,
    no_llm: bool = False,
    llm_client: LLMClient | None = None,
    providers: Sequence[SearchProvider] | None = None,
    scorer: RelevanceScorer | None = None,
    providers_factory: Callable[[AppConfig], list[SearchProvider]] | None = None,
) -> list[SearchProvider]:
    """Validate inputs, overwrite guards, and credentials before any stage executes.

    Returns the initialized search providers (if `search` is selected and live) so the
    caller reuses them without initializing providers twice.
    """
    manifest_path = config.project_dir / "manifest.json"
    if "extract" in stages:
        if transcript_path is None:
            raise PipelineError("A transcript file path is required when running stage 'extract'.")
        tx_path = transcript_path.expanduser()
        if not tx_path.exists():
            raise PipelineError(f"Transcript file not found: {tx_path}")
        if not tx_path.is_file():
            raise PipelineError(f"Transcript path is not a file: {tx_path}")
        if not dry_run:
            _check_overwrite_guard(manifest_path, config, force=force)
    else:
        if not manifest_path.is_file():
            raise PipelineError(
                f"Manifest not found at {manifest_path}. Run extract first or omit --from-stage."
            )
        if (
            "fetch" in stages
            and "search" not in stages
            and not config.search_results_path.is_file()
        ):
            raise PipelineError(
                f"search_results.json not found at {config.search_results_path}. "
                "Run search first or start from --from-stage search."
            )

    if dry_run:
        return list(providers) if providers is not None else []

    if ("extract" in stages and llm_client is None) or (
        "rank" in stages and scorer is None and not no_llm
    ):
        try:
            config.require_gemini_api_key()
        except ConfigError as exc:
            raise PipelineError(str(exc)) from exc

    active_providers: list[SearchProvider] = []
    if "search" in stages:
        if providers is not None:
            active_providers = list(providers)
        else:
            factory = providers_factory or (lambda cfg: build_providers(cfg, RateLimiter()))
            active_providers = factory(config)
        if not active_providers:
            raise PipelineError(
                "No search providers could be initialized. "
                "Check enabled_search_providers and API keys in .env."
            )

    return active_providers


def _estimate_dry_run_stages(
    config: AppConfig,
    stages: Sequence[str],
    *,
    transcript_path: Path | None,
    no_llm: bool,
    providers: Sequence[SearchProvider] | None,
    providers_factory: Callable[[AppConfig], list[SearchProvider]] | None,
) -> list[StageOutcome]:
    outcomes: list[StageOutcome] = []
    est_segments = 0

    if "extract" in stages and transcript_path is not None:
        raw = transcript_path.expanduser().read_text(encoding="utf-8-sig")
        if not raw.strip():
            raise PipelineError(f"Transcript file is empty: {transcript_path}")
        drafts = segment_transcript(
            raw,
            mode=config.segmentation_mode,
            min_chars=config.min_segment_chars,
        )
        est_segments = len(drafts)
    else:
        manifest_path = config.project_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                manifest = Manifest.load(manifest_path)
                est_segments = sum(1 for s in manifest.segments if not s.skip)
            except Exception:
                est_segments = 0

    batch_size = max(1, config.llm_batch_size)
    est_batches = math.ceil(est_segments / batch_size) if est_segments else 0

    for stage in stages:
        if stage == "extract":
            summary = f"{est_segments} segment(s), ~{est_batches} Gemini batch(es)"
        elif stage == "search":
            if providers is not None:
                p_count = len(providers)
            else:
                factory = providers_factory or (lambda cfg: build_providers(cfg, RateLimiter()))
                p_count = len(factory(config))
            summary = f"{p_count} provider(s) configured"
        elif stage == "fetch":
            summary = f"up to {config.max_downloads_per_segment} download(s)/segment"
        elif stage == "rank":
            scorer_label = "heuristic" if no_llm else f"Gemini (~{est_batches} batch(es))"
            summary = f"scorer={scorer_label}, cap={config.max_assets_per_segment}/segment"
        else:
            summary = "write evidence.md + README.md + validate"
        outcomes.append(StageOutcome(stage=stage, status=StageStatus.PLANNED, summary=summary))

    return outcomes


def _build_default_llm_client(config: AppConfig) -> LLMClient:
    api_key = config.require_gemini_api_key()
    return GeminiClient(
        model=config.llm_model,
        api_key=api_key,
        max_retries=config.llm_max_retries,
        batch_size=config.llm_batch_size,
        timeout_s=float(config.request_timeout_s),
    )


def _build_default_scorer(config: AppConfig, *, no_llm: bool) -> RelevanceScorer:
    if no_llm:
        return HeuristicRelevanceScorer()
    api_key = config.require_gemini_api_key()
    return GeminiRelevanceScorer(
        model=config.llm_model,
        api_key=api_key,
        batch_size=config.llm_batch_size,
        max_retries=config.llm_max_retries,
        timeout_s=float(config.request_timeout_s),
    )


def run_pipeline(
    config: AppConfig,
    *,
    transcript_path: Path | None = None,
    from_stage: str | None = None,
    until_stage: str | None = None,
    dry_run: bool = False,
    force: bool = False,
    use_cache: bool = True,
    retry_failed: bool = False,
    no_llm: bool = False,
    strict: bool = False,
    orphan_is_error: bool = True,
    llm_client: LLMClient | None = None,
    providers: Sequence[SearchProvider] | None = None,
    providers_factory: Callable[[AppConfig], list[SearchProvider]] | None = None,
    scorer: RelevanceScorer | None = None,
    http_client: httpx.Client | None = None,
    media_downloader: MediaDownloader | None = None,
    on_stage_start: Callable[[str], None] | None = None,
) -> PipelineResult:
    """Execute a contiguous range of tx2assets stages with preflight and timing."""
    selected = resolve_stage_slice(from_stage=from_stage, until_stage=until_stage)
    manifest_path = config.project_dir / "manifest.json"
    result = PipelineResult(
        project=config.project_name,
        manifest_path=manifest_path,
        dry_run=dry_run,
    )

    active_providers = preflight_pipeline(
        config,
        selected,
        transcript_path=transcript_path,
        dry_run=dry_run,
        force=force,
        no_llm=no_llm,
        llm_client=llm_client,
        providers=providers,
        scorer=scorer,
        providers_factory=providers_factory,
    )

    if dry_run:
        result.stages = _estimate_dry_run_stages(
            config,
            selected,
            transcript_path=transcript_path,
            no_llm=no_llm,
            providers=providers,
            providers_factory=providers_factory,
        )
        return result

    if force and "extract" in selected:
        _reset_project_outputs(config)

    active_llm = llm_client
    active_scorer = scorer
    overall_start = time.monotonic()

    for stage in selected:
        if on_stage_start is not None:
            on_stage_start(stage)
        stage_start = time.monotonic()
        logger.info("Pipeline stage started: %s", stage)

        try:
            if stage == "extract":
                assert transcript_path is not None
                if active_llm is None:
                    active_llm = _build_default_llm_client(config)
                ext = run_extraction(transcript_path, config, llm_client=active_llm, dry_run=False)
                result.extraction = ext
                elapsed = time.monotonic() - stage_start
                if ext.all_batches_failed:
                    msg = f"All {ext.total_batches} extraction batch(es) failed."
                    result.stages.append(
                        StageOutcome(
                            stage=stage,
                            status=StageStatus.FAILED,
                            duration_s=elapsed,
                            summary=f"{ext.total_segments} segment(s), 0 extracted",
                            error=msg,
                        )
                    )
                    result.failed_stage = stage
                    break
                if ext.failed_batches:
                    logger.warning(
                        "Extraction completed with %d/%d failed batch(es); continuing.",
                        ext.failed_batches,
                        ext.total_batches,
                    )
                result.stages.append(
                    StageOutcome(
                        stage=stage,
                        status=StageStatus.COMPLETED,
                        duration_s=elapsed,
                        summary=(
                            f"{ext.extracted_count} extracted, {ext.skipped_count} skipped, "
                            f"{ext.failed_count} failed"
                        ),
                    )
                )

            elif stage == "search":
                sr = run_search(
                    manifest_path,
                    config,
                    active_providers,
                    dry_run=False,
                    use_cache=use_cache,
                )
                result.search = sr
                elapsed = time.monotonic() - stage_start
                result.stages.append(
                    StageOutcome(
                        stage=stage,
                        status=StageStatus.COMPLETED,
                        duration_s=elapsed,
                        summary=(
                            f"{sr.total_queries} queries, {sr.total_candidates} candidates, "
                            f"{len(sr.provider_errors)} provider error(s)"
                        ),
                    )
                )

            elif stage == "fetch":
                fr = run_fetch(
                    manifest_path,
                    config.search_results_path,
                    config,
                    dry_run=False,
                    retry_failed=retry_failed,
                    http_client=http_client,
                    media_downloader=media_downloader,
                )
                result.fetch = fr
                elapsed = time.monotonic() - stage_start
                result.stages.append(
                    StageOutcome(
                        stage=stage,
                        status=StageStatus.COMPLETED,
                        duration_s=elapsed,
                        summary=(
                            f"{fr.downloaded_count} downloaded, "
                            f"{fr.resumed_skipped_count} resumed, {fr.unscraped_count} unscraped"
                        ),
                    )
                )

            elif stage == "rank":
                if active_scorer is None:
                    active_scorer = _build_default_scorer(config, no_llm=no_llm)
                rr = run_rank(manifest_path, config, scorer=active_scorer, dry_run=False)
                result.rank = rr
                elapsed = time.monotonic() - stage_start
                result.stages.append(
                    StageOutcome(
                        stage=stage,
                        status=StageStatus.COMPLETED,
                        duration_s=elapsed,
                        summary=f"{rr.kept_assets} kept, {rr.rejected_total} rejected",
                    )
                )

            else:  # finalize
                fin = run_finalize(
                    manifest_path,
                    config,
                    dry_run=False,
                    orphan_is_error=orphan_is_error,
                )
                result.finalize = fin
                elapsed = time.monotonic() - stage_start
                err_count = len(fin.report.errors)
                warn_count = len(fin.report.warnings)
                summary = (
                    f"{len(fin.evidence_paths)} evidence, {err_count} error(s), "
                    f"{warn_count} warning(s)"
                )
                if err_count or (strict and warn_count):
                    reason = (
                        f"Validation reported {err_count} error(s)."
                        if err_count
                        else f"Strict mode failed on {warn_count} warning(s)."
                    )
                    result.stages.append(
                        StageOutcome(
                            stage=stage,
                            status=StageStatus.FAILED,
                            duration_s=elapsed,
                            summary=summary,
                            error=reason,
                        )
                    )
                    result.failed_stage = stage
                    break
                result.stages.append(
                    StageOutcome(
                        stage=stage,
                        status=StageStatus.COMPLETED,
                        duration_s=elapsed,
                        summary=summary,
                    )
                )

        except (
            ExtractionError,
            SearchStageError,
            FetchStageError,
            RankStageError,
            FinalizeStageError,
            LLMAuthError,
            ConfigError,
        ) as exc:
            elapsed = time.monotonic() - stage_start
            result.stages.append(
                StageOutcome(
                    stage=stage,
                    status=StageStatus.FAILED,
                    duration_s=elapsed,
                    error=str(exc),
                )
            )
            result.failed_stage = stage
            logger.error("Pipeline stage %s failed: %s", stage, exc)
            break

    result.total_duration_s = time.monotonic() - overall_start
    return result
