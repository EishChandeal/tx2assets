"""Phase 4 asset ranking, exact/perceptual deduplication, and license tagging.

Role: Cleanly deduplicate downloaded assets per segment, normalize license
metadata without marking unknown sources free, score relevance, assign editorial
roles, and enforce `max_assets_per_segment` caps.
Inputs: `manifest.json`, `{project_dir}/search_results.json`, and `AppConfig`.
Outputs: Ranked, deduplicated, license-tagged `Segment.assets`, `Segment.rejected`,
and archived overflow files in `{project_dir}/.rejected/{t_id}/`.
"""

from tx2assets.rank.dedupe import DedupeResult, dedupe_segment_assets
from tx2assets.rank.license import license_bonus, normalize_license
from tx2assets.rank.runner import RankStageError, RankStageResult, run_rank
from tx2assets.rank.scorer import (
    AssetCandidateInput,
    AssetScore,
    GeminiRelevanceScorer,
    HeuristicRelevanceScorer,
    RelevanceScorer,
    SegmentRankingInput,
)

__all__ = [
    "AssetCandidateInput",
    "AssetScore",
    "DedupeResult",
    "GeminiRelevanceScorer",
    "HeuristicRelevanceScorer",
    "RankStageError",
    "RankStageResult",
    "RelevanceScorer",
    "SegmentRankingInput",
    "dedupe_segment_assets",
    "license_bonus",
    "normalize_license",
    "run_rank",
]
