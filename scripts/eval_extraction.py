"""Evaluate live Gemini entity extraction against a hand-labeled golden file."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from tx2assets.config import ConfigError, load_config
from tx2assets.extract import ExtractionError, run_extraction
from tx2assets.llm import GeminiClient

_CATEGORIES = ("people", "places", "dates")
_LEADING_ARTICLES_TITLES = re.compile(r"^(?:the|dr|lt|mr|mrs|ms)\s+")
_PUNCT_RE = re.compile(r"[^\w\s]")
_SPACE_RE = re.compile(r"\s+")


def normalize_entity(value: str) -> str:
    """Lightly normalize an entity string for golden comparison."""
    cleaned = _PUNCT_RE.sub("", value.lower())
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    while True:
        updated = _LEADING_ARTICLES_TITLES.sub("", cleaned).strip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def _compute_metrics(expected: set[str], predicted: set[str]) -> tuple[int, int, int]:
    tp = len(expected & predicted)
    fp = len(predicted - expected)
    fn = len(expected - predicted)
    return tp, fp, fn


def _safe_ratio(numerator: int, denominator: int) -> float:
    return 1.0 if denominator == 0 else numerator / denominator


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate entity extraction against golden labels."
    )
    parser.add_argument(
        "--transcript",
        type=Path,
        default=Path("fixtures/transcripts/short.txt"),
        help="Path to transcript fixture.",
    )
    parser.add_argument(
        "--golden",
        type=Path,
        default=Path("fixtures/golden/short.expected.json"),
        help="Path to golden JSON labels.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Optional YAML config path.")
    parser.add_argument("--root", type=Path, default=Path("./projects"), help="Output root dir.")
    parser.add_argument("--project", type=str, default="eval_short", help="Project name.")
    parser.add_argument(
        "--target-recall",
        type=float,
        default=0.85,
        help="Minimum overall recall target (default: 0.85).",
    )
    args = parser.parse_args()

    try:
        config = load_config(
            args.config,
            root_dir_override=args.root,
            project_name_override=args.project,
        )
        api_key = config.require_gemini_api_key()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    golden_data = json.loads(args.golden.read_text(encoding="utf-8"))
    expected_by_id = {seg["id"]: seg for seg in golden_data["segments"]}

    client = GeminiClient(
        model=config.llm_model,
        api_key=api_key,
        max_retries=config.llm_max_retries,
        batch_size=config.llm_batch_size,
        timeout_s=float(config.request_timeout_s),
    )

    try:
        result = run_extraction(args.transcript, config, client)
    except ExtractionError as exc:
        print(f"Extraction error: {exc}", file=sys.stderr)
        return 1

    totals = {cat: [0, 0, 0] for cat in _CATEGORIES}
    misses: list[str] = []
    extras: list[str] = []

    for seg in result.manifest.segments:
        golden_seg = expected_by_id.get(seg.id, {c: [] for c in _CATEGORIES})
        for cat in _CATEGORIES:
            exp_raw = golden_seg.get(cat, [])
            pred_raw = getattr(seg.entities, cat)
            exp_norm = {normalize_entity(v) for v in exp_raw if normalize_entity(v)}
            pred_norm = {normalize_entity(v) for v in pred_raw if normalize_entity(v)}

            tp, fp, fn = _compute_metrics(exp_norm, pred_norm)
            totals[cat][0] += tp
            totals[cat][1] += fp
            totals[cat][2] += fn

            for miss in sorted(exp_norm - pred_norm):
                misses.append(f"{seg.id} [{cat}]: {miss}")
            for extra in sorted(pred_norm - exp_norm):
                extras.append(f"{seg.id} [{cat}]: {extra}")

    total_tp = sum(v[0] for v in totals.values())
    total_fp = sum(v[1] for v in totals.values())
    total_fn = sum(v[2] for v in totals.values())

    print(f"Evaluation report ({config.llm_model}) on {args.transcript}:")
    for cat in _CATEGORIES:
        tp, fp, fn = totals[cat]
        recall = _safe_ratio(tp, tp + fn)
        precision = _safe_ratio(tp, tp + fp)
        print(
            f"  {cat:<8} recall={recall:.1%} precision={precision:.1%} (tp={tp}, fp={fp}, fn={fn})"
        )

    overall_recall = _safe_ratio(total_tp, total_tp + total_fn)
    overall_precision = _safe_ratio(total_tp, total_tp + total_fp)
    print(
        f"  OVERALL  recall={overall_recall:.1%} precision={overall_precision:.1%} "
        f"(tp={total_tp}, fp={total_fp}, fn={total_fn})"
    )

    print("\nMisses (FN):")
    print("  (none)" if not misses else "\n".join(f"  - {item}" for item in misses))
    print("\nExtras (FP):")
    print("  (none)" if not extras else "\n".join(f"  - {item}" for item in extras))

    if overall_recall < args.target_recall:
        print(
            f"\nRecall {overall_recall:.1%} is below target {args.target_recall:.1%}.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
