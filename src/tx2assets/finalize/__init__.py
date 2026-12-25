"""Phase 5 finalization package: evidence tables, project README, and validation."""

from tx2assets.finalize.validator import (
    Severity,
    ValidationIssue,
    ValidationReport,
    validate_project,
)

__all__ = [
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "validate_project",
]
