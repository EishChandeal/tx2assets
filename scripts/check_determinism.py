"""Check extraction determinism across 3 live runs via Jaccard overlap."""

from __future__ import annotations

import argparse
import sys
from itertools import combinations
from pathlib import Path

from tx2assets.config import ConfigError, load_config
from tx2assets.extract import ExtractionError, run_extraction
from tx2assets.llm import GeminiClient
from tx2assets.schema import Segment

_CATEGORIES = ("people", "places", "dates", "events", "organizations", "concepts")


def _segment_entity_set(segment: Segment) -> set[tuple[str, str]]:
    items: set[tuple[str, str]] = set()
    for cat in _CATEGORIES:
        for val in getattr(segment.entities, cat):
            cleaned = " ".join(val.lower().strip().split())
            if cleaned:
                items.add((cat, cleaned))
    return items


def jaccard_similarity(a: set[tuple[str, str]], b: set[tuple[str, str]]) -> float:
    """Compute Jaccard similarity between two entity sets (1.0 if both empty)."""
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure extraction determinism across 3 runs.")
    parser.add_argument(
        "--transcript",
        type=Path,
        default=Path("fixtures/transcripts/short.txt"),
        help="Path to transcript fixture.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Optional YAML config path.")
    parser.add_argument("--root", type=Path, default=Path("./projects"), help="Output root dir.")
    parser.add_argument("--project", type=str, default="determinism_check", help="Base project.")
    parser.add_argument("--runs", type=int, default=3, help="Number of runs (default: 3).")
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.8,
        help="Flag segments with average Jaccard below threshold (default: 0.8).",
    )
    args = parser.parse_args()

    try:
        base_config = load_config(
            args.config,
            root_dir_override=args.root,
            project_name_override=args.project,
        )
        api_key = base_config.require_gemini_api_key()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    runs: list[dict[str, set[tuple[str, str]]]] = []
    for run_idx in range(1, args.runs + 1):
        run_cfg = base_config.model_copy(update={"project_name": f"{args.project}_run{run_idx}"})
        client = GeminiClient(
            model=run_cfg.llm_model,
            api_key=api_key,
            max_retries=run_cfg.llm_max_retries,
            batch_size=run_cfg.llm_batch_size,
            timeout_s=float(run_cfg.request_timeout_s),
        )
        try:
            res = run_extraction(args.transcript, run_cfg, client)
        except ExtractionError as exc:
            print(f"Extraction error on run {run_idx}: {exc}", file=sys.stderr)
            return 1
        runs.append({seg.id: _segment_entity_set(seg) for seg in res.manifest.segments})

    segment_ids = list(runs[0].keys())
    flagged: list[str] = []
    averages: list[float] = []

    print(f"Determinism check ({base_config.llm_model}, {args.runs} runs) on {args.transcript}:")
    for seg_id in segment_ids:
        sets = [run[seg_id] for run in runs]
        pair_scores = [jaccard_similarity(a, b) for a, b in combinations(sets, 2)]
        avg_score = sum(pair_scores) / len(pair_scores) if pair_scores else 1.0
        averages.append(avg_score)
        marker = " [FLAGGED < threshold]" if avg_score < args.threshold else ""
        if marker:
            flagged.append(seg_id)
        print(f"  {seg_id}: avg_jaccard={avg_score:.3f}{marker}")

    overall_avg = sum(averages) / len(averages) if averages else 1.0
    print(f"\nOverall average Jaccard overlap: {overall_avg:.3f}")
    if flagged:
        print(f"Flagged segments (< {args.threshold}): {', '.join(flagged)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
