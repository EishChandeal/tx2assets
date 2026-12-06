"""Unit and 30-pair benchmark tests for Phase 4 relevance scorers."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tx2assets.llm.base import LLMAuthError
from tx2assets.rank.scorer import (
    AssetCandidateInput,
    BatchRankingResponse,
    GeminiRelevanceScorer,
    HeuristicRelevanceScorer,
    SegmentRankingInput,
)
from tx2assets.schema import Asset, AssetRole, AssetType, Entities, Segment

RANKING_BENCHMARK_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "golden" / "ranking_pairs.json"
)


def test_heuristic_scorer_beats_irrelevant_on_30_labeled_pairs() -> None:
    data = json.loads(RANKING_BENCHMARK_PATH.read_text(encoding="utf-8"))
    pairs = data["pairs"]
    assert len(pairs) == 30

    scorer = HeuristicRelevanceScorer()
    relevant_scores: list[float] = []
    irrelevant_scores: list[float] = []

    for pair in pairs:
        seg = Segment(
            id="t_01",
            text=pair["segment_text"],
            entities=Entities(**pair["entities"]),
            visual_intent=pair["visual_intent"],
        )
        asset = Asset(
            file="item.bin",
            type=AssetType(pair["asset_type"]),
            source_url="https://example.org/item",
        )
        cand = AssetCandidateInput(
            asset_index=0,
            asset=asset,
            title=pair["title"],
            snippet=pair["snippet"],
        )
        scored = scorer.score_segment(SegmentRankingInput(segment=seg, items=[cand]))[0]
        if pair["relevant"]:
            relevant_scores.append(scored.relevance)
        else:
            irrelevant_scores.append(scored.relevance)

    # Every relevant pair should beat irrelevant pairs on average and achieve high pairwise AUC.
    wins = sum(1 for rel in relevant_scores for irr in irrelevant_scores if rel > irr)
    auc = wins / (len(relevant_scores) * len(irrelevant_scores))
    assert auc >= 0.90
    assert min(relevant_scores) > sum(irrelevant_scores) / len(irrelevant_scores)


def test_gemini_scorer_batches_segments_and_falls_back_on_malformed_json() -> None:
    class _FakeModels:
        def __init__(self, responses: list[str]) -> None:
            self.responses = list(responses)
            self.calls = 0

        def generate_content(self, **_kwargs: object) -> object:
            self.calls += 1
            return SimpleNamespace(text=self.responses.pop(0))

    seg1 = Segment(
        id="t_01",
        text="Jacques Piccard dove near Guam in 1960.",
        entities=Entities(people=["Jacques Piccard"], places=["Guam"], dates=["1960"]),
    )
    seg2 = Segment(
        id="t_02",
        text="Lt. Don Walsh piloted Trieste.",
        entities=Entities(people=["Don Walsh"]),
    )
    inputs = [
        SegmentRankingInput(
            segment=seg1,
            items=[
                AssetCandidateInput(
                    asset_index=0,
                    asset=Asset(file="a.jpg", type=AssetType.IMAGE, source_url="https://x.org/1"),
                    title="Trieste Guam 1960",
                )
            ],
        ),
        SegmentRankingInput(
            segment=seg2,
            items=[
                AssetCandidateInput(
                    asset_index=0,
                    asset=Asset(file="b.mp4", type=AssetType.VIDEO, source_url="https://x.org/2"),
                    title="Don Walsh interview",
                )
            ],
        ),
    ]

    valid_json = BatchRankingResponse.model_validate(
        {
            "segments": [
                {
                    "segment_id": "t_01",
                    "assets": [
                        {
                            "asset_index": 0,
                            "relevance": 0.92,
                            "role": "evidence",
                            "reason": "Direct match",
                        }
                    ],
                },
                {
                    "segment_id": "t_02",
                    "assets": [
                        {
                            "asset_index": 0,
                            "relevance": 0.88,
                            "role": "b_roll",
                            "reason": "Interview clip",
                        }
                    ],
                },
            ]
        }
    ).model_dump_json()

    fake_models = _FakeModels(["{not valid json", valid_json])
    scorer = GeminiRelevanceScorer(
        api_key="test-key",
        batch_size=5,
        max_retries=1,
        base_delay_s=0.0,
        client=SimpleNamespace(models=fake_models),
    )

    scores = scorer.score_segments(inputs)
    assert fake_models.calls == 2
    assert scores["t_01"][0].relevance == 0.92
    assert scores["t_01"][0].role is AssetRole.EVIDENCE
    assert scores["t_02"][0].relevance == 0.88
    assert scores["t_02"][0].role is AssetRole.B_ROLL

    # When retries are exhausted on malformed JSON, scorer falls back cleanly to heuristics.
    always_bad = _FakeModels(["bad1", "bad2"])
    fallback_scorer = GeminiRelevanceScorer(
        api_key="test-key",
        max_retries=1,
        base_delay_s=0.0,
        client=SimpleNamespace(models=always_bad),
    )
    fallback_scores = fallback_scorer.score_segments(inputs)
    assert len(fallback_scores["t_01"]) == 1
    assert fallback_scores["t_01"][0].reason == "heuristic_entity_overlap"

    with pytest.raises(LLMAuthError):
        GeminiRelevanceScorer(api_key="   ")
