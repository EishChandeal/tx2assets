"""Command-line interface for tx2assets.

Role: Parse CLI flags, load configuration, configure logging, and run the
requested pipeline stage (`extract`, `search`, `fetch`, or `rank`).
Inputs: Command-line arguments (`transcript`, `--root`, `--project`, `--stage`, etc.).
Outputs: Process exit code (`0` on success, non-zero on errors) and summary text.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tx2assets import __version__
from tx2assets.config import AppConfig, ConfigError, load_config
from tx2assets.extract import ExtractionError, ExtractionResult, run_extraction
from tx2assets.fetch import FetchStageError, FetchStageResult, run_fetch
from tx2assets.llm import GeminiClient, LLMAuthError, LLMClient
from tx2assets.logging_setup import setup_logging
from tx2assets.rank import (
    GeminiRelevanceScorer,
    HeuristicRelevanceScorer,
    RankStageError,
    RankStageResult,
    RelevanceScorer,
    run_rank,
)
from tx2assets.search import (
    RateLimiter,
    SearchProvider,
    SearchStageError,
    SearchStageResult,
    build_providers,
    run_search,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tx2assets",
        description="Prepare asset manifests and media folders from a video transcript.",
    )
    parser.add_argument(
        "transcript",
        nargs="?",
        type=Path,
        default=None,
        help="Path to the input transcript text file (required for --stage extract).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Override root output directory from config.",
    )
    parser.add_argument(
        "--project",
        type=str,
        default=None,
        help="Override project name from config.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to YAML configuration file.",
    )
    parser.add_argument(
        "--stage",
        choices=("extract", "search", "fetch", "rank"),
        default="extract",
        help="Pipeline stage to execute (default: extract).",
    )
    parser.add_argument(
        "--segmentation",
        choices=("paragraph", "sentence"),
        default=None,
        help="Override transcript segmentation mode (paragraph or sentence).",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Bypass cached search responses during the search stage.",
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Retry previously unscraped URLs during --stage fetch.",
    )
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Use deterministic heuristic scoring instead of Gemini during --stage rank.",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable debug-level console logging.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run offline planning/query generation without external APIs or logs.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def create_llm_client(config: AppConfig) -> LLMClient:
    """Instantiate the configured Gemini LLMClient after verifying GEMINI_API_KEY."""
    api_key = config.require_gemini_api_key()
    return GeminiClient(
        model=config.llm_model,
        api_key=api_key,
        max_retries=config.llm_max_retries,
        batch_size=config.llm_batch_size,
        timeout_s=float(config.request_timeout_s),
    )


def create_search_providers(config: AppConfig) -> list[SearchProvider]:
    """Instantiate enabled Phase 2 search providers with a shared RateLimiter."""
    return build_providers(config, rate_limiter=RateLimiter())


def create_rank_scorer(config: AppConfig, *, no_llm: bool = False) -> RelevanceScorer:
    """Instantiate the Phase 4 relevance scorer (Gemini by default, or heuristic)."""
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


def _format_summary(result: ExtractionResult, *, dry_run: bool) -> str:
    """Format the CLI extraction summary block."""
    lines = [
        "Extraction summary (dry-run):" if dry_run else "Extraction summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Extracted          : {result.extracted_count}",
        f"  Skipped            : {result.skipped_count}",
        f"  Failed             : {result.failed_count}",
    ]
    if dry_run:
        lines.append(f"  Estimated API calls: {result.estimated_api_calls}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_rank_summary(result: RankStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 4 rank summary block."""
    lines = [
        "Rank summary (dry-run):" if dry_run else "Rank summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Ranked segments    : {result.ranked_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Estimated LLM calls: {result.estimated_llm_calls}")
    else:
        lines.extend(
            [
                f"  Kept assets        : {result.kept_assets}",
                f"  Rejected           : {result.rejected_total}",
            ]
        )
        if result.rejected_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.rejected_by_reason.items()))
            lines.append(f"  Rejection reasons  : {reasons}")
        if result.licenses_by_tag:
            licenses = ", ".join(f"{k}={v}" for k, v in sorted(result.licenses_by_tag.items()))
            lines.append(f"  Licenses           : {licenses}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_fetch_summary(result: FetchStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 3 fetch summary block."""
    lines = [
        "Fetch summary (dry-run):" if dry_run else "Fetch summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Active segments    : {result.fetched_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Planned downloads  : {result.estimated_candidates}")
    else:
        lines.extend(
            [
                f"  Downloaded         : {result.downloaded_count}",
                f"  Resumed (existing) : {result.resumed_skipped_count}",
                f"  Unscraped          : {result.unscraped_count}",
            ]
        )
        if result.downloaded_by_type:
            breakdown = ", ".join(f"{k}={v}" for k, v in sorted(result.downloaded_by_type.items()))
            lines.append(f"  By type            : {breakdown}")
        if result.unscraped_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.unscraped_by_reason.items()))
            lines.append(f"  Failure reasons    : {reasons}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_rank_summary(result: RankStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 4 rank summary block."""
    lines = [
        "Rank summary (dry-run):" if dry_run else "Rank summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Ranked segments    : {result.ranked_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Estimated LLM calls: {result.estimated_llm_calls}")
    else:
        lines.extend(
            [
                f"  Kept assets        : {result.kept_assets}",
                f"  Rejected           : {result.rejected_total}",
            ]
        )
        if result.rejected_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.rejected_by_reason.items()))
            lines.append(f"  Rejection reasons  : {reasons}")
        if result.licenses_by_tag:
            licenses = ", ".join(f"{k}={v}" for k, v in sorted(result.licenses_by_tag.items()))
            lines.append(f"  Licenses           : {licenses}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_search_summary(result: SearchStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 2 search summary block."""
    lines = [
        "Search summary (dry-run):" if dry_run else "Search summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Searched           : {result.searched_segments}",
        f"  Skipped            : {result.skipped_segments}",
        f"  Queries generated  : {result.total_queries}",
    ]
    if dry_run:
        lines.append(f"  Estimated calls    : {result.estimated_network_calls}")
    else:
        lines.extend(
            [
                f"  Candidates found   : {result.total_candidates}",
                f"  Cache hits         : {result.cache_hits}",
                f"  Network calls      : {result.network_calls}",
                f"  Provider errors    : {len(result.provider_errors)}",
                f"  Search results     : {result.search_results_path}",
            ]
        )
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_rank_summary(result: RankStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 4 rank summary block."""
    lines = [
        "Rank summary (dry-run):" if dry_run else "Rank summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Ranked segments    : {result.ranked_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Estimated LLM calls: {result.estimated_llm_calls}")
    else:
        lines.extend(
            [
                f"  Kept assets        : {result.kept_assets}",
                f"  Rejected           : {result.rejected_total}",
            ]
        )
        if result.rejected_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.rejected_by_reason.items()))
            lines.append(f"  Rejection reasons  : {reasons}")
        if result.licenses_by_tag:
            licenses = ", ".join(f"{k}={v}" for k, v in sorted(result.licenses_by_tag.items()))
            lines.append(f"  Licenses           : {licenses}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_fetch_summary(result: FetchStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 3 fetch summary block."""
    lines = [
        "Fetch summary (dry-run):" if dry_run else "Fetch summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Active segments    : {result.fetched_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Planned downloads  : {result.estimated_candidates}")
    else:
        lines.extend(
            [
                f"  Downloaded         : {result.downloaded_count}",
                f"  Resumed (existing) : {result.resumed_skipped_count}",
                f"  Unscraped          : {result.unscraped_count}",
            ]
        )
        if result.downloaded_by_type:
            breakdown = ", ".join(f"{k}={v}" for k, v in sorted(result.downloaded_by_type.items()))
            lines.append(f"  By type            : {breakdown}")
        if result.unscraped_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.unscraped_by_reason.items()))
            lines.append(f"  Failure reasons    : {reasons}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _format_rank_summary(result: RankStageResult, *, dry_run: bool) -> str:
    """Format the CLI Phase 4 rank summary block."""
    lines = [
        "Rank summary (dry-run):" if dry_run else "Rank summary:",
        f"  Segments total     : {result.total_segments}",
        f"  Ranked segments    : {result.ranked_segments}",
        f"  Skipped            : {result.skipped_segments}",
    ]
    if dry_run:
        lines.append(f"  Estimated LLM calls: {result.estimated_llm_calls}")
    else:
        lines.extend(
            [
                f"  Kept assets        : {result.kept_assets}",
                f"  Rejected           : {result.rejected_total}",
            ]
        )
        if result.rejected_by_reason:
            reasons = ", ".join(f"{k}={v}" for k, v in sorted(result.rejected_by_reason.items()))
            lines.append(f"  Rejection reasons  : {reasons}")
        if result.licenses_by_tag:
            licenses = ", ".join(f"{k}={v}" for k, v in sorted(result.licenses_by_tag.items()))
            lines.append(f"  Licenses           : {licenses}")
    lines.append(f"  Manifest           : {result.manifest_path}")
    return "\n".join(lines)


def _run_extract_stage(args: argparse.Namespace, config: AppConfig) -> int:
    if args.transcript is None:
        print("Error: A transcript file path is required for --stage extract.", file=sys.stderr)
        return 1

    transcript_path: Path = args.transcript.expanduser()
    if not transcript_path.exists():
        print(f"Error: Transcript file not found: {transcript_path}", file=sys.stderr)
        return 1
    if not transcript_path.is_file():
        print(f"Error: Transcript path is not a file: {transcript_path}", file=sys.stderr)
        return 1

    llm_client: LLMClient | None = None
    if not args.dry_run:
        try:
            llm_client = create_llm_client(config)
        except (ConfigError, LLMAuthError) as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 1

    logs_dir = None if args.dry_run else config.logs_dir
    logger = setup_logging(logs_dir=logs_dir, verbose=args.verbose)
    logger.debug(
        "Running stage=%s model=%s segmentation=%s root=%s project=%s dry_run=%s",
        args.stage,
        config.llm_model,
        config.segmentation_mode,
        config.root_dir,
        config.project_name,
        args.dry_run,
    )

    try:
        result = run_extraction(
            transcript_path,
            config,
            llm_client=llm_client,
            dry_run=args.dry_run,
        )
    except ExtractionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(_format_summary(result, dry_run=args.dry_run))
    if result.all_batches_failed:
        logger.error("All %d extraction batch(es) failed.", result.total_batches)
        return 1
    return 0


def _run_search_stage(args: argparse.Namespace, config: AppConfig) -> int:
    logs_dir = None if args.dry_run else config.logs_dir
    logger = setup_logging(logs_dir=logs_dir, verbose=args.verbose)
    providers = create_search_providers(config)

    if not providers and not args.dry_run:
        print(
            "Configuration error: No search providers could be initialized. "
            "Check enabled_search_providers and API keys in .env.",
            file=sys.stderr,
        )
        return 1

    manifest_path = config.project_dir / "manifest.json"
    logger.debug(
        "Running stage=%s manifest=%s providers=%s use_cache=%s dry_run=%s",
        args.stage,
        manifest_path,
        [p.name for p in providers],
        not args.no_cache,
        args.dry_run,
    )

    try:
        result = run_search(
            manifest_path,
            config,
            providers,
            dry_run=args.dry_run,
            use_cache=not args.no_cache,
        )
    except SearchStageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(_format_search_summary(result, dry_run=args.dry_run))
    return 0


def _run_fetch_stage(args: argparse.Namespace, config: AppConfig) -> int:
    logs_dir = None if args.dry_run else config.logs_dir
    logger = setup_logging(logs_dir=logs_dir, verbose=args.verbose)
    manifest_path = config.project_dir / "manifest.json"
    search_results_path = config.search_results_path

    logger.debug(
        "Running stage=%s manifest=%s retry_failed=%s dry_run=%s",
        args.stage,
        manifest_path,
        args.retry_failed,
        args.dry_run,
    )

    try:
        result = run_fetch(
            manifest_path,
            search_results_path,
            config,
            dry_run=args.dry_run,
            retry_failed=args.retry_failed,
        )
    except FetchStageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(_format_fetch_summary(result, dry_run=args.dry_run))
    return 0


def _run_rank_stage(args: argparse.Namespace, config: AppConfig) -> int:
    logs_dir = None if args.dry_run else config.logs_dir
    logger = setup_logging(logs_dir=logs_dir, verbose=args.verbose)
    manifest_path = config.project_dir / "manifest.json"

    scorer: RelevanceScorer | None = None
    if not args.dry_run:
        try:
            scorer = create_rank_scorer(config, no_llm=args.no_llm)
        except (ConfigError, LLMAuthError) as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 1

    logger.debug(
        "Running stage=%s manifest=%s no_llm=%s dry_run=%s",
        args.stage,
        manifest_path,
        args.no_llm,
        args.dry_run,
    )

    try:
        result = run_rank(
            manifest_path,
            config,
            scorer=scorer,
            dry_run=args.dry_run,
        )
    except (RankStageError, LLMAuthError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(_format_rank_summary(result, dry_run=args.dry_run))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tx2assets CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(
            args.config,
            root_dir_override=args.root,
            project_name_override=args.project,
            segmentation_mode_override=args.segmentation,
        )
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    if args.stage == "search":
        return _run_search_stage(args, config)
    if args.stage == "fetch":
        return _run_fetch_stage(args, config)
    if args.stage == "rank":
        return _run_rank_stage(args, config)
    return _run_extract_stage(args, config)


if __name__ == "__main__":
    raise SystemExit(main())
