"""Read-only manifest and filesystem consistency validator for Phase 5.

Role: Verify that a project's `manifest.json` matches its on-disk segment folders,
asset files, SHA-256 digests, and skipped-segment invariants without modifying disk.
Inputs: `manifest.json` path, `AppConfig`, and optional validation flags.
Outputs: A JSON-serializable `ValidationReport` separating errors from warnings.
"""

from __future__ import annotations

import hashlib
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from tx2assets.config import AppConfig
from tx2assets.schema import Manifest, Segment
from tx2assets.search.base import normalize_url_for_dedupe

_ALLOWED_SEGMENT_META_FILES: frozenset[str] = frozenset({"evidence.md"})


class Severity(StrEnum):
    """Severity level for consistency validation findings."""

    ERROR = "error"
    WARNING = "warning"


class ValidationIssue(BaseModel):
    """A single validation error or warning tied to a segment or path."""

    model_config = ConfigDict(extra="forbid")

    severity: Severity
    code: str
    segment_id: str | None = None
    path: str | None = None
    message: str


class ValidationReport(BaseModel):
    """Structured result returned by `validate_project`."""

    model_config = ConfigDict(extra="forbid")

    project: str
    manifest_path: str
    checked_segments: int = 0
    checked_files: int = 0
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        """Return all error-severity issues."""
        return [issue for issue in self.issues if issue.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        """Return all warning-severity issues."""
        return [issue for issue in self.issues if issue.severity is Severity.WARNING]

    @property
    def ok(self) -> bool:
        """Return True when validation found zero errors."""
        return not self.errors


def _is_temp_artifact(name: str) -> bool:
    """Return True for leftover `.tmp` files or `.tmp_ytdlp_*` staging directories."""
    lower = name.lower()
    return lower.endswith(".tmp") or lower.startswith(".tmp_ytdlp_")


def _is_safe_single_filename(name: str) -> bool:
    """Ensure `Asset.file` is a single safe path component with no traversal."""
    if not name or name in {".", ".."}:
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    path = Path(name)
    return not path.is_absolute() and path.name == name


def _paths_equal(a: Path, b: Path) -> bool:
    """Compare resolved paths robustly across OS casing conventions."""
    try:
        ra = str(a.resolve())
        rb = str(b.resolve())
    except OSError:
        return False
    return ra.casefold() == rb.casefold() if (":" in ra or ":" in rb) else ra == rb


def _is_within_dir(child: Path, parent: Path) -> bool:
    """Return True when `child` resolves strictly inside `parent`."""
    try:
        child_res = child.resolve()
        parent_res = parent.resolve()
    except OSError:
        return False
    try:
        rel = child_res.relative_to(parent_res)
    except ValueError:
        return False
    return len(rel.parts) > 0


def _compute_file_sha256(path: Path) -> str:
    """Stream a file in chunks and return its lowercase SHA-256 hex digest."""
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest().lower()


def _check_segment_location(
    segment: Segment,
    manifest: Manifest,
    config: AppConfig,
    issues: list[ValidationIssue],
) -> Path | None:
    """Validate `segment.asset_location` and return the safe on-disk segment directory."""
    expected_local = config.project_dir / segment.id
    raw_loc = segment.asset_location
    if not raw_loc:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="invalid_asset_location",
                segment_id=segment.id,
                message="Non-skipped segment is missing asset_location.",
            )
        )
        return None

    if "\\" in raw_loc:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="invalid_asset_location",
                segment_id=segment.id,
                path=raw_loc,
                message="asset_location must use POSIX forward slashes.",
            )
        )
        return None

    loc_path = Path(raw_loc)
    if loc_path.name != segment.id:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="invalid_asset_location",
                segment_id=segment.id,
                path=raw_loc,
                message=f"asset_location must end with segment id {segment.id!r}.",
            )
        )
        return None

    if _paths_equal(loc_path, expected_local) and _is_within_dir(loc_path, config.project_dir):
        return expected_local

    # Tolerate moved/copied projects whose asset_location still matches manifest.root/project/id.
    expected_manifest = Path(manifest.root) / manifest.project / segment.id
    if _paths_equal(loc_path, expected_manifest) and not _paths_equal(
        Path(manifest.root), config.root_dir
    ):
        return expected_local

    issues.append(
        ValidationIssue(
            severity=Severity.ERROR,
            code="invalid_asset_location",
            segment_id=segment.id,
            path=raw_loc,
            message=(
                f"asset_location escapes project directory {config.project_dir.as_posix()!r} "
                f"or does not match expected path {expected_local.as_posix()!r}."
            ),
        )
    )
    return None


def resolve_safe_segment_dir(
    segment: Segment, manifest: Manifest, config: AppConfig
) -> Path | None:
    """Return the validated local directory for an active segment, or `None` if unsafe/skipped."""
    if segment.skip:
        return None
    scratch: list[ValidationIssue] = []
    return _check_segment_location(segment, manifest, config, scratch)


def _validate_skipped_segment(
    segment: Segment,
    config: AppConfig,
    issues: list[ValidationIssue],
) -> None:
    if segment.asset_location is not None:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="skipped_segment_dirty",
                segment_id=segment.id,
                path=segment.asset_location,
                message="Skipped segment must have asset_location set to null.",
            )
        )
    if segment.assets:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="skipped_segment_dirty",
                segment_id=segment.id,
                message=f"Skipped segment must have no assets (found {len(segment.assets)}).",
            )
        )
    if segment.queries:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="skipped_segment_dirty",
                segment_id=segment.id,
                message=f"Skipped segment must have no queries (found {len(segment.queries)}).",
            )
        )
    seg_dir = config.project_dir / segment.id
    if seg_dir.exists():
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="skipped_segment_dir_exists",
                segment_id=segment.id,
                path=seg_dir.as_posix(),
                message="Skipped segment must not have a folder on disk.",
            )
        )


def _validate_active_segment(
    segment: Segment,
    manifest: Manifest,
    config: AppConfig,
    issues: list[ValidationIssue],
    *,
    check_hashes: bool,
    require_docs: bool,
    orphan_is_error: bool,
) -> int:
    """Validate one active segment and return the number of asset files verified."""
    seg_dir = _check_segment_location(segment, manifest, config, issues)
    if seg_dir is None:
        return 0

    if not segment.assets:
        issues.append(
            ValidationIssue(
                severity=Severity.WARNING,
                code="empty_segment_assets",
                segment_id=segment.id,
                message="Non-skipped segment has zero kept assets.",
            )
        )

    if len(segment.assets) > config.max_assets_per_segment:
        issues.append(
            ValidationIssue(
                severity=Severity.WARNING,
                code="segment_over_cap",
                segment_id=segment.id,
                message=(
                    f"Segment has {len(segment.assets)} assets, exceeding "
                    f"max_assets_per_segment={config.max_assets_per_segment}."
                ),
            )
        )

    if not seg_dir.exists():
        severity = Severity.ERROR if segment.assets else Severity.WARNING
        issues.append(
            ValidationIssue(
                severity=severity,
                code="missing_segment_dir",
                segment_id=segment.id,
                path=seg_dir.as_posix(),
                message="Segment folder does not exist on disk.",
            )
        )
        return 0

    if require_docs and not (seg_dir / "evidence.md").is_file():
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="missing_evidence_md",
                segment_id=segment.id,
                path=(seg_dir / "evidence.md").as_posix(),
                message="Expected per-segment evidence.md file is missing.",
            )
        )

    checked_files = 0
    seen_files: set[str] = set()
    seen_urls: set[str] = set()
    allowed_types = set(config.allowed_asset_types)

    for asset in segment.assets:
        if asset.type not in allowed_types:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    code="disallowed_asset_type",
                    segment_id=segment.id,
                    path=asset.file,
                    message=f"Asset type {asset.type.value!r} is not in allowed_asset_types.",
                )
            )
        if asset.relevance is None or asset.role is None:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    code="unranked_asset",
                    segment_id=segment.id,
                    path=asset.file,
                    message="Asset is missing relevance score or editorial role (run rank stage).",
                )
            )
        if asset.license == "unknown":
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    code="unknown_license",
                    segment_id=segment.id,
                    path=asset.file,
                    message=f"Asset license is unknown ({asset.source_url}).",
                )
            )

        norm_url = normalize_url_for_dedupe(asset.source_url)
        if norm_url:
            if norm_url in seen_urls:
                issues.append(
                    ValidationIssue(
                        severity=Severity.WARNING,
                        code="duplicate_source_url",
                        segment_id=segment.id,
                        path=asset.file,
                        message=f"Duplicate source_url in segment: {asset.source_url}",
                    )
                )
            seen_urls.add(norm_url)

        if not _is_safe_single_filename(asset.file):
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="invalid_asset_filename",
                    segment_id=segment.id,
                    path=asset.file,
                    message="Asset.file must be a single safe filename inside the segment folder.",
                )
            )
            continue

        if asset.file in seen_files:
            issues.append(
                ValidationIssue(
                    severity=Severity.WARNING,
                    code="duplicate_asset_file",
                    segment_id=segment.id,
                    path=asset.file,
                    message=f"Duplicate Asset.file reference in segment: {asset.file!r}.",
                )
            )
        seen_files.add(asset.file)

        file_path = seg_dir / asset.file
        if not _is_within_dir(file_path, seg_dir):
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="invalid_asset_filename",
                    segment_id=segment.id,
                    path=asset.file,
                    message="Asset.file resolves outside its segment directory.",
                )
            )
            continue

        if not file_path.is_file():
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="missing_asset_file",
                    segment_id=segment.id,
                    path=file_path.as_posix(),
                    message=f"Referenced asset file is missing: {asset.file!r}.",
                )
            )
            continue

        checked_files += 1
        try:
            size = file_path.stat().st_size
        except OSError as exc:
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="missing_asset_file",
                    segment_id=segment.id,
                    path=file_path.as_posix(),
                    message=f"Unable to stat asset file: {exc}",
                )
            )
            continue

        if size == 0:
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="empty_asset_file",
                    segment_id=segment.id,
                    path=file_path.as_posix(),
                    message=f"Asset file is empty (0 bytes): {asset.file!r}.",
                )
            )
            continue

        if check_hashes and asset.sha256:
            try:
                actual_sha = _compute_file_sha256(file_path)
            except OSError as exc:
                issues.append(
                    ValidationIssue(
                        severity=Severity.ERROR,
                        code="sha256_mismatch",
                        segment_id=segment.id,
                        path=file_path.as_posix(),
                        message=f"Unable to read asset file for SHA-256 check: {exc}",
                    )
                )
            else:
                if actual_sha != asset.sha256.lower():
                    issues.append(
                        ValidationIssue(
                            severity=Severity.ERROR,
                            code="sha256_mismatch",
                            segment_id=segment.id,
                            path=file_path.as_posix(),
                            message=(
                                f"SHA-256 mismatch for {asset.file!r}: "
                                f"expected {asset.sha256.lower()}, got {actual_sha}."
                            ),
                        )
                    )

    # Scan for leftover temp artifacts and unexpected orphan files/subdirectories.
    orphan_severity = Severity.ERROR if orphan_is_error else Severity.WARNING
    for entry in sorted(seg_dir.iterdir(), key=lambda p: p.name):
        if _is_temp_artifact(entry.name):
            issues.append(
                ValidationIssue(
                    severity=Severity.ERROR,
                    code="leftover_temp_artifact",
                    segment_id=segment.id,
                    path=entry.as_posix(),
                    message=f"Leftover temporary artifact found: {entry.name!r}.",
                )
            )
            continue
        if entry.name in _ALLOWED_SEGMENT_META_FILES or entry.name in seen_files:
            continue
        issues.append(
            ValidationIssue(
                severity=orphan_severity,
                code="orphan_file",
                segment_id=segment.id,
                path=entry.as_posix(),
                message=(
                    f"Unexpected entry in segment folder not listed in manifest: {entry.name!r}."
                ),
            )
        )

    return checked_files


def validate_project(
    manifest_path: str | Path,
    config: AppConfig,
    *,
    check_hashes: bool = True,
    require_docs: bool = False,
    orphan_is_error: bool = True,
) -> ValidationReport:
    """Validate manifest schema, skipped invariants, and on-disk segment integrity."""
    m_path = Path(manifest_path)
    issues: list[ValidationIssue] = []

    if not m_path.is_file():
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="manifest_invalid",
                path=m_path.as_posix(),
                message=f"Manifest file not found: {m_path}.",
            )
        )
        return ValidationReport(
            project=config.project_name,
            manifest_path=m_path.as_posix(),
            issues=issues,
        )

    try:
        manifest = Manifest.load(m_path)
    except Exception as exc:
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="manifest_invalid",
                path=m_path.as_posix(),
                message=f"Failed to load or validate manifest.json: {exc}",
            )
        )
        return ValidationReport(
            project=config.project_name,
            manifest_path=m_path.as_posix(),
            issues=issues,
        )

    if not _paths_equal(Path(manifest.root), config.root_dir):
        issues.append(
            ValidationIssue(
                severity=Severity.WARNING,
                code="root_mismatch",
                path=manifest.root,
                message=(
                    f"manifest.root ({manifest.root!r}) differs from configured root_dir "
                    f"({config.root_dir.as_posix()!r}); validating under project directory."
                ),
            )
        )

    if require_docs and not (config.project_dir / "README.md").is_file():
        issues.append(
            ValidationIssue(
                severity=Severity.ERROR,
                code="missing_project_readme",
                path=(config.project_dir / "README.md").as_posix(),
                message="Expected project README.md is missing.",
            )
        )

    checked_files = 0
    seen_sha_by_segment: dict[str, str] = {}
    for segment in manifest.segments:
        if segment.skip:
            _validate_skipped_segment(segment, config, issues)
        else:
            checked_files += _validate_active_segment(
                segment,
                manifest,
                config,
                issues,
                check_hashes=check_hashes,
                require_docs=require_docs,
                orphan_is_error=orphan_is_error,
            )
            for asset in segment.assets:
                if not asset.sha256:
                    continue
                digest = asset.sha256.lower()
                first_seg = seen_sha_by_segment.get(digest)
                if first_seg is None:
                    seen_sha_by_segment[digest] = segment.id
                elif first_seg != segment.id:
                    issues.append(
                        ValidationIssue(
                            severity=Severity.WARNING,
                            code="duplicate_across_segments",
                            segment_id=segment.id,
                            path=asset.file,
                            message=(
                                f"Asset matches SHA-256 already kept in segment {first_seg!r}."
                            ),
                        )
                    )

    return ValidationReport(
        project=manifest.project,
        manifest_path=m_path.as_posix(),
        checked_segments=len(manifest.segments),
        checked_files=checked_files,
        issues=issues,
    )
