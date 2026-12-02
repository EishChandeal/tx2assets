"""Live integration test for GeminiClient (skipped unless GEMINI_API_KEY is set)."""

from __future__ import annotations

import os

import pytest
from dotenv import load_dotenv

from tx2assets.config import DEFAULT_LLM_MODEL
from tx2assets.llm import GeminiClient, SegmentExtraction
from tx2assets.segmenter import SegmentDraft


@pytest.mark.live
def test_live_gemini_extraction_validates() -> None:
    load_dotenv(override=False)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        pytest.skip("GEMINI_API_KEY is not set; skipping live Gemini API test.")

    client = GeminiClient(model=DEFAULT_LLM_MODEL, api_key=api_key, batch_size=2, max_retries=2)
    drafts = [
        SegmentDraft(
            id="t_01",
            text=(
                "On January 23, 1960, Jacques Piccard and Lt. Don Walsh "
                "dove to Guam's Challenger Deep."
            ),
        ),
        SegmentDraft(
            id="t_02",
            text="Let us pause and think about what that felt like.",
        ),
    ]

    results = client.extract(drafts)

    assert len(results) == 2
    assert all(isinstance(item, SegmentExtraction) for item in results)
    assert [item.segment_id for item in results] == ["t_01", "t_02"]
    assert results[0].skip is False
    assert results[0].entities.people or results[0].entities.places or results[0].entities.dates
