"""Live Gemini smoke test for Phase 4 relevance ranking."""

from __future__ import annotations

import os

import pytest
from dotenv import load_dotenv

from tx2assets.config import DEFAULT_LLM_MODEL
from tx2assets.rank import AssetCandidateInput, GeminiRelevanceScorer, SegmentRankingInput
from tx2assets.schema import Asset, AssetType, Entities, Segment


@pytest.mark.live
def test_live_gemini_ranking_distinguishes_relevant_from_irrelevant() -> None:
    load_dotenv(override=False)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        pytest.skip("GEMINI_API_KEY is not set; skipping live Gemini ranking test.")

    scorer = GeminiRelevanceScorer(model=DEFAULT_LLM_MODEL, api_key=api_key, max_retries=2)
    seg = Segment(
        id="t_01",
        text=(
            "On January 23, 1960, Jacques Piccard climbed inside a cramped steel sphere "
            "aboard the bathyscaphe Trieste off the coast of Guam."
        ),
        entities=Entities(
            people=["Jacques Piccard"],
            places=["Guam"],
            dates=["January 23, 1960"],
            concepts=["bathyscaphe Trieste", "steel sphere"],
        ),
        visual_intent=["archival photo", "submarine footage"],
    )
    items = [
        AssetCandidateInput(
            asset_index=0,
            asset=Asset(file="trieste.mp4", type=AssetType.VIDEO, source_url="https://ex.org/1"),
            title="Bathyscaphe Trieste simulated dive 1960",
            snippet="Jacques Piccard and Don Walsh descend off Guam.",
            provider="youtube",
        ),
        AssetCandidateInput(
            asset_index=1,
            asset=Asset(file="sphere.md", type=AssetType.ARTICLE, source_url="https://ex.org/2"),
            title="How to make large steel sphere",
            snippet="Sheet metal spinning tutorial for decorative garden sculptures.",
            provider="tavily",
        ),
    ]

    scores = scorer.score_segments([SegmentRankingInput(segment=seg, items=items)])["t_01"]
    assert len(scores) == 2
    assert scores[0].relevance > scores[1].relevance
    assert scores[0].relevance >= 0.7
    assert scores[1].relevance <= 0.3
