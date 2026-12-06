"""Shared Phase 3 download result dataclass.

Role: Provide one structured return object (`FetchOutcome`) used by all Phase 3
downloaders (image, media, article) so `runner.py` handles success and failure uniformly.
Inputs: Saved filename, `AssetType`, SHA-256 digest, or `FailureReason` + note.
Outputs: Immutable `FetchOutcome` instances.
"""

from __future__ import annotations

from dataclasses import dataclass

from tx2assets.schema import AssetType, FailureReason


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    """Normalized result returned by any Phase 3 single-URL downloader."""

    success: bool
    file: str | None = None
    asset_type: AssetType | None = None
    sha256: str | None = None
    failure_reason: FailureReason | None = None
    failure_note: str | None = None

    @classmethod
    def ok(cls, *, file: str, asset_type: AssetType, sha256: str) -> FetchOutcome:
        return cls(success=True, file=file, asset_type=asset_type, sha256=sha256)

    @classmethod
    def fail(cls, reason: FailureReason, note: str | None = None) -> FetchOutcome:
        return cls(success=False, failure_reason=reason, failure_note=note)
