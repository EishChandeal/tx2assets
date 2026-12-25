"""Phase 5 finalization package: evidence tables, project README, and validation."""

from tx2assets.finalize.evidence import render_segment_evidence, write_segment_evidence
from tx2assets.finalize.readme import render_project_readme, write_project_readme
from tx2assets.finalize.runner import FinalizeStageError, FinalizeStageResult, run_finalize
from tx2assets.finalize.validator import (
    Severity,
    ValidationIssue,
    ValidationReport,
    resolve_safe_segment_dir,
    validate_project,
)

__all__ = [
    "FinalizeStageError",
    "FinalizeStageResult",
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "render_project_readme",
    "render_segment_evidence",
    "resolve_safe_segment_dir",
    "run_finalize",
    "validate_project",
    "write_project_readme",
    "write_segment_evidence",
]
