"""Unit tests for the Phase 5 read-only consistency validator."""

from __future__ import annotations

import hashlib
from pathlib import Path

from tx2assets.config import load_config
from tx2assets.finalize.validator import Severity, validate_project
from tx2assets.schema import Asset, AssetRole, AssetType, Manifest, Segment


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_clean_project(tmp_path: Path, project: str = "clean_proj") -> tuple[Path, object]:
    cfg = load_config(root_dir_override=tmp_path, project_name_override=project)
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)
    payload = b"hello valid image bytes"
    (seg_dir / "01_pic.jpg").write_bytes(payload)
    (seg_dir / "evidence.md").write_text("# t_01\n", encoding="utf-8")
    (cfg.project_dir / "README.md").write_text("# clean_proj\n", encoding="utf-8")
    # Project-root metadata dirs must be ignored by segment checks.
    (cfg.rejected_dir / "t_01").mkdir(parents=True)
    (cfg.logs_dir).mkdir(parents=True)

    m_path = Manifest(
        project=project,
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove off Guam in 1960.",
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="01_pic.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://commons.wikimedia.org/wiki/File:Pic.jpg",
                        license="public_domain",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                        sha256=_sha256(payload),
                    )
                ],
            ),
            Segment(id="t_02", text="Pause and think.", skip=True),
        ],
    ).save(cfg.project_dir / "manifest.json")
    return m_path, cfg


def test_clean_project_passes_with_zero_issues(tmp_path: Path) -> None:
    m_path, cfg = _build_clean_project(tmp_path)
    report = validate_project(m_path, cfg, require_docs=True)
    assert report.ok
    assert report.errors == []
    assert report.warnings == []
    assert report.checked_segments == 2
    assert report.checked_files == 1


def test_missing_or_invalid_manifest_reports_error(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="bad_m")
    missing_report = validate_project(cfg.project_dir / "manifest.json", cfg)
    assert not missing_report.ok
    assert missing_report.errors[0].code == "manifest_invalid"

    bad_path = cfg.project_dir / "manifest.json"
    bad_path.parent.mkdir(parents=True)
    bad_path.write_text('{"schema_version": "2.0"}', encoding="utf-8")
    bad_report = validate_project(bad_path, cfg)
    assert not bad_report.ok
    assert bad_report.errors[0].code == "manifest_invalid"


def test_detects_skipped_segment_violations(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="skip_bad")
    skip_dir = cfg.project_dir / "t_01"
    skip_dir.mkdir(parents=True)
    m_path = Manifest(
        project="skip_bad",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Filler.",
                skip=True,
                queries=["should not exist"],
                asset_location=skip_dir.as_posix(),
                assets=[
                    Asset(
                        file="x.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://example.org/x.jpg",
                        license="public_domain",
                        relevance=0.5,
                        role=AssetRole.BACKGROUND,
                    )
                ],
            )
        ],
    ).save(cfg.project_dir / "manifest.json")

    report = validate_project(m_path, cfg)
    codes = {i.code for i in report.errors}
    assert "skipped_segment_dirty" in codes
    assert "skipped_segment_dir_exists" in codes


def test_detects_missing_empty_corrupt_and_traversal_files(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="file_bad")
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)
    (seg_dir / "empty.jpg").write_bytes(b"")
    (seg_dir / "wrong.jpg").write_bytes(b"actual bytes")

    m_path = Manifest(
        project="file_bad",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Example.",
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="../escape.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/1",
                        license="cc0",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                    ),
                    Asset(
                        file="missing.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/2",
                        license="cc0",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                    ),
                    Asset(
                        file="empty.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/3",
                        license="cc0",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                    ),
                    Asset(
                        file="wrong.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/4",
                        license="cc0",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                        sha256="0" * 64,
                    ),
                ],
            )
        ],
    ).save(cfg.project_dir / "manifest.json")

    report = validate_project(m_path, cfg)
    codes = {i.code for i in report.errors}
    assert {
        "invalid_asset_filename",
        "missing_asset_file",
        "empty_asset_file",
        "sha256_mismatch",
    } <= codes


def test_detects_temp_artifacts_and_orphan_severity(tmp_path: Path) -> None:
    m_path, cfg = _build_clean_project(tmp_path, project="orphan_proj")
    seg_dir = cfg.project_dir / "t_01"
    (seg_dir / "stray.png").write_bytes(b"abc")
    (seg_dir / "partial.jpg.tmp").write_bytes(b"tmp")
    (seg_dir / ".tmp_ytdlp_xyz").mkdir()

    strict_report = validate_project(m_path, cfg, orphan_is_error=True)
    assert any(
        i.code == "orphan_file" and i.severity is Severity.ERROR for i in strict_report.issues
    )
    assert sum(1 for i in strict_report.issues if i.code == "leftover_temp_artifact") == 2

    warn_report = validate_project(m_path, cfg, orphan_is_error=False)
    assert any(
        i.code == "orphan_file" and i.severity is Severity.WARNING for i in warn_report.issues
    )


def test_warns_on_moved_root_duplicates_unranked_and_unknown_license(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="warn_proj").model_copy(
        update={"max_assets_per_segment": 1, "allowed_asset_types": [AssetType.IMAGE]}
    )
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)
    (seg_dir / "dup.md").write_text("content", encoding="utf-8")
    old_root = tmp_path / "elsewhere"

    m_path = Manifest(
        project="warn_proj",
        root=old_root.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Example.",
                asset_location=(old_root / "warn_proj" / "t_01").as_posix(),
                assets=[
                    Asset(
                        file="dup.md",
                        type=AssetType.ARTICLE,
                        source_url="https://ex.org/post?utm_source=x",
                    ),
                    Asset(
                        file="dup.md",
                        type=AssetType.ARTICLE,
                        source_url="https://ex.org/post",
                    ),
                ],
            ),
            Segment(
                id="t_02",
                text="Empty active segment.",
                asset_location=(old_root / "warn_proj" / "t_02").as_posix(),
            ),
        ],
    ).save(cfg.project_dir / "manifest.json")

    report = validate_project(m_path, cfg)
    assert report.ok
    warn_codes = {i.code for i in report.warnings}
    assert {
        "root_mismatch",
        "segment_over_cap",
        "disallowed_asset_type",
        "unranked_asset",
        "unknown_license",
        "duplicate_source_url",
        "duplicate_asset_file",
        "empty_segment_assets",
    } <= warn_codes


def test_require_docs_reports_missing_readme_and_evidence(tmp_path: Path) -> None:
    m_path, cfg = _build_clean_project(tmp_path, project="docs_proj")
    (cfg.project_dir / "README.md").unlink()
    (cfg.project_dir / "t_01" / "evidence.md").unlink()

    report = validate_project(m_path, cfg, require_docs=True)
    err_codes = {i.code for i in report.errors}
    assert {"missing_project_readme", "missing_evidence_md"} <= err_codes


def test_warns_on_duplicate_sha256_across_segments(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="xseg_dup")
    payload = b"shared archival photo bytes"
    digest = _sha256(payload)
    for seg_id in ("t_01", "t_02"):
        seg_dir = cfg.project_dir / seg_id
        seg_dir.mkdir(parents=True)
        (seg_dir / "shared.jpg").write_bytes(payload)

    m_path = Manifest(
        project="xseg_dup",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="First mention.",
                asset_location=(cfg.project_dir / "t_01").as_posix(),
                assets=[
                    Asset(
                        file="shared.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/a.jpg",
                        license="public_domain",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                        sha256=digest,
                    )
                ],
            ),
            Segment(
                id="t_02",
                text="Second mention.",
                asset_location=(cfg.project_dir / "t_02").as_posix(),
                assets=[
                    Asset(
                        file="shared.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/b.jpg",
                        license="public_domain",
                        relevance=0.85,
                        role=AssetRole.EVIDENCE,
                        sha256=digest,
                    )
                ],
            ),
        ],
    ).save(cfg.project_dir / "manifest.json")

    report = validate_project(m_path, cfg)
    assert report.ok
    assert any(
        i.code == "duplicate_across_segments" and i.segment_id == "t_02" for i in report.warnings
    )
