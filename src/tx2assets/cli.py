"""Command-line interface for tx2assets."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tx2assets import __version__
from tx2assets.config import ConfigError, load_config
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
        "--verbose",
        "-v",
        action="store_true",
        help="Enable debug-level console logging.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and transcript without creating output files.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tx2assets CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(
            args.config,
            root_dir_override=args.root,
            project_name_override=args.project,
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

    logs_dir = None if args.dry_run else config.logs_dir
    logger = setup_logging(logs_dir=logs_dir, verbose=args.verbose)

    logger.debug(
        "Validated config (root=%s, project=%s, dry_run=%s) and transcript=%s",
        config.root_dir,
        config.project_name,
        args.dry_run,
        transcript_path.resolve(),
    )
    logger.info("Phase 0: no pipeline stages implemented yet")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
