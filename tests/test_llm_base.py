"""Tests for tx2assets.llm.base and tx2assets.llm.fake."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tx2assets.llm import (
    BatchExtractionResponse,
    FakeLLMClient,
    LLMAuthError,
    LLMClient,
    LLMInvalidResponseError,
    LLMRateLimitError,
    SegmentExtraction,
)
from tx2assets.segmenter import SegmentDraft


def test_fake_client_implements_protocol_and_extracts_entities() -> None:
    client = FakeLLMClient()
    assert isinstance(client, LLMClient)

    drafts = [
        SegmentDraft(
            id="t_01",
            text="On January 23, 1960, Dr. Auguste Piccard visited Guam for the U.S. Navy.",
        ),
        SegmentDraft(id="t_02", text="Wait a minute, think about how hard that felt."),
    ]

    results = client.extract(drafts)

    assert len(results) == 2
    assert results[0].segment_id == "t_01"
    assert results[0].skip is False
    assert "1960" in results[0].entities.dates
    assert "Dr. Auguste Piccard" in results[0].entities.people
    assert "Guam" in results[0].entities.places
    assert "U.S. Navy" in results[0].entities.organizations
    assert results[0].visual_intent

    assert results[1].segment_id == "t_02"
    assert results[1].skip is True
    assert results[1].visual_intent == []


def test_fake_client_failure_injections() -> None:
    rate_client = FakeLLMClient(rate_limit_failures=2)
    drafts = [SegmentDraft(id="t_01", text="In 1969 NASA launched Apollo 11.")]

    with pytest.raises(LLMRateLimitError):
        rate_client.extract(drafts)
    with pytest.raises(LLMRateLimitError):
        rate_client.extract(drafts)
    assert len(rate_client.extract(drafts)) == 1

    json_client = FakeLLMClient(invalid_json_failures=1)
    with pytest.raises(LLMInvalidResponseError):
        json_client.extract(drafts)
    assert len(json_client.extract(drafts)) == 1

    always_bad = FakeLLMClient(invalid_json_always=True)
    with pytest.raises(LLMInvalidResponseError):
        always_bad.extract(drafts)

    auth_client = FakeLLMClient(auth_error=True)
    with pytest.raises(LLMAuthError):
        auth_client.extract(drafts)

    seg_fail_client = FakeLLMClient(fail_segment_ids=["t_02"])
    assert (
        len(seg_fail_client.extract([SegmentDraft(id="t_01", text="In 1969 NASA ran tests.")])) == 1
    )
    with pytest.raises(LLMInvalidResponseError, match="t_02"):
        seg_fail_client.extract([SegmentDraft(id="t_02", text="In 1969 NASA ran tests.")])


def test_batch_extraction_response_forbids_extra_fields() -> None:
    with pytest.raises(ValidationError):
        SegmentExtraction(segment_id="t_01", unknown=True)  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        BatchExtractionResponse(segments=[], extra="nope")  # type: ignore[call-arg]
