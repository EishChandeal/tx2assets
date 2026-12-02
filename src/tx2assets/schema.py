"""Pydantic v2 models for the tx2assets manifest.json (schema v1.0)."""

from __future__ import annotations

import os
import re
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION: Literal["1.0"] = "1.0"
SEGMENT_ID_PATTERN = re.compile(r"^t_\d{2,}$")


class _StrictModel(BaseModel):
    """Base model forbidding unknown/extra fields across the manifest schema."""

    model_config = ConfigDict(extra="forbid")


class AssetType(StrEnum):
    """Supported asset media categories."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    ARTICLE = "article"
    OTHER = "other"


class AssetRole(StrEnum):
    """Intended editorial role of an asset in video assembly."""

    BACKGROUND = "background"
    B_ROLL = "b_roll"
    EVIDENCE = "evidence"


class FailureReason(StrEnum):
    """Standardized reasons an item could not be scraped or downloaded."""

    PAYWALL = "paywall"
    LOGIN_REQUIRED = "login_required"
    ROBOTS_BLOCKED = "robots_blocked"
    TIMEOUT = "timeout"
    NOT_FOUND = "not_found"
    GEO_BLOCKED = "geo_blocked"
    UNSUPPORTED = "unsupported"
    TOO_LARGE = "too_large"
    OTHER = "other"


class Entities(_StrictModel):
    """Named entities and concepts extracted from a transcript segment."""

    people: list[str] = Field(default_factory=list)
    places: list[str] = Field(default_factory=list)
    dates: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    organizations: list[str] = Field(default_factory=list)
    concepts: list[str] = Field(default_factory=list)


class Asset(_StrictModel):
    """A downloaded or collected asset associated with a segment."""

    file: str
    type: AssetType
    source_url: str
    license: str = "unknown"
    relevance: float | None = Field(default=None, ge=0.0, le=1.0)
    role: AssetRole | None = None
    sha256: str | None = None


class UnscrapedItem(_StrictModel):
    """A source URL that could not be fetched or scraped."""

    url: str
    reason: FailureReason
    note: str | None = None


class RejectedAsset(_StrictModel):
    """A candidate asset rejected during filtering or ranking."""

    source_url: str
    reason: str


class Segment(_StrictModel):
    """A single transcript segment and its associated queries and assets."""

    id: str
    text: str
    skip: bool = False
    entities: Entities = Field(default_factory=Entities)
    visual_intent: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    asset_location: str | None = None
    assets: list[Asset] = Field(default_factory=list)
    unscraped: list[UnscrapedItem] = Field(default_factory=list)
    rejected: list[RejectedAsset] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def validate_segment_id(cls, value: str) -> str:
        """Ensure segment IDs follow the t_01, t_02, ... convention."""
        if not SEGMENT_ID_PATTERN.fullmatch(value):
            raise ValueError(
                f"Invalid segment id {value!r}: must match '^t_\\d{{2,}}$' (e.g. 't_01')."
            )
        return value


class Manifest(_StrictModel):
    """Top-level v1.0 manifest describing a project's segments and assets."""

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    project: str
    root: str
    segments: list[Segment] = Field(default_factory=list)

    @field_validator("segments")
    @classmethod
    def validate_unique_segment_ids(cls, segments: list[Segment]) -> list[Segment]:
        """Ensure all segment IDs in a manifest are unique."""
        seen: set[str] = set()
        for segment in segments:
            if segment.id in seen:
                raise ValueError(f"Duplicate segment id {segment.id!r} in manifest.")
            seen.add(segment.id)
        return segments

    def save(self, path: str | Path) -> Path:
        """Atomically serialize and write the manifest JSON to disk."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.model_dump_json(indent=2) + "\n"

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(payload)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        return target

    @classmethod
    def load(cls, path: str | Path) -> Manifest:
        """Load and validate a manifest JSON file from disk."""
        raw = Path(path).read_text(encoding="utf-8")
        return cls.model_validate_json(raw)
