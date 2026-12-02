"""LLM client protocol, extraction schemas, and error hierarchy."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from tx2assets.schema import Entities
from tx2assets.segmenter import SegmentDraft


class LLMError(Exception):
    """Base error for LLM extraction failures."""


class LLMRateLimitError(LLMError):
    """Raised when the LLM API rate limit or quota is exceeded (HTTP 429)."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LLMInvalidResponseError(LLMError):
    """Raised when an LLM response is malformed, unparseable, or incomplete."""


class LLMAuthError(LLMError):
    """Raised when LLM authentication or authorization fails (HTTP 401/403)."""


class SegmentExtraction(BaseModel):
    """Structured extraction output returned by an LLM for a single segment."""

    model_config = ConfigDict(extra="forbid")

    segment_id: str = Field(description="Exact segment ID from the input batch, e.g. 't_01'.")
    entities: Entities = Field(
        default_factory=Entities,
        description="Concrete named entities and concepts mentioned in the segment.",
    )
    visual_intent: list[str] = Field(
        default_factory=list,
        description="1 to 3 short visual asset descriptions (empty if skip=true).",
    )
    skip: bool = Field(
        default=False,
        description="True only when the segment has no concrete, searchable entities.",
    )


class BatchExtractionResponse(BaseModel):
    """Top-level structured JSON response for a batch of segments."""

    model_config = ConfigDict(extra="forbid")

    segments: list[SegmentExtraction] = Field(
        description="Extraction results, one per input segment in the batch."
    )


@runtime_checkable
class LLMClient(Protocol):
    """Protocol implemented by all entity-extraction LLM clients."""

    def extract(self, segments: list[SegmentDraft]) -> list[SegmentExtraction]:
        """Extract entities, visual intent, and skip flags for a batch of segments."""
        ...
