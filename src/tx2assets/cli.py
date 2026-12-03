"""Command-line interface for tx2assets."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tx2assets import __version__
from tx2assets.config import AppConfig, ConfigError, load_config
from tx2assets.extract import ExtractionError, ExtractionResult, run_extraction
from tx2assets.llm import GeminiClient, LLMAuthError, LLMClient
from tx2assets.logging_setup import setup_logging


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="tx2assets",
        description="Prepare asset manifests and media folders from a video transcript.",
    )
    parser.add_argument(
        "transcript",
        type=Path,
        help="Path to the input transcript text file.",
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
        choices=("extract",),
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
        "--verbose",
        "-v",
        action="store_true",
        help="Enable debug-level console logging.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Segment transcript and write manifest without calling the LLM or creating logs.",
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


def _format_summary(result: ExtractionResult, *, dry_run: bool) -> str:
    """Format the CLI summary block."""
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

    summary = _format_summary(result, dry_run=args.dry_run)
    print(summary)

    if result.all_batches_failed:
        logger.error("All %d extraction batch(es) failed.", result.total_batches)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
