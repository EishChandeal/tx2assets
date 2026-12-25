"""Integration tests for the Phase 5 finalize runner."""

from __future__ import annotations

import hashlib
from pathlib import Path

from tx2assets.config import load_config
from tx2assets.finalize import run_finalize
from tx2assets.schema import Asset, AssetRole, AssetType, Manifest, Segment
from tx2assets.search import ProjectSearchResults, SegmentSearchResults
from tx2assets.search.base import SearchResult


def _make_project(tmp_path: Path, name: str = "fin_proj") -> tuple[Path, object]:
    cfg = load_config(root_dir_override=tmp_path, project_name_override=name)
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)
    payload = b"valid png bytes"
    (seg_dir / "01_photo.png").write_bytes(payload)
    (seg_dir / "evidence.md").write_text("# t_01\n\n- https://old.url\n", encoding="utf-8")

    m_path = Manifest(
        project=name,
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove in Trieste off Guam in 1960.",
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="01_photo.png",
                        type=AssetType.IMAGE,
                        source_url="https://commons.wikimedia.org/wiki/File:Trieste.png",
                        license="public_domain",
                        relevance=0.95,
                        role=AssetRole.EVIDENCE,
                        sha256=hashlib.sha256(payload).hexdigest(),
                    )
                ],
            ),
            Segment(id="t_02", text="Filler sentence.", skip=True),
        ],
    ).save(cfg.project_dir / "manifest.json")
    return m_path, cfg


def test_dry_run_makes_no_writes_and_live_run_is_idempotent(tmp_path: Path) -> None:
    m_path, cfg = _make_project(tmp_path)
    sr_path = ProjectSearchResults(
        project="fin_proj",
        segments=[
            SegmentSearchResults(
                segment_id="t_01",
                queries=["Trieste"],
                results=[
                    SearchResult(
                        url="https://commons.wikimedia.org/wiki/File:Trieste.png",
                        title="Trieste photo",
                        source_type=AssetType.IMAGE,
                        provider="wikimedia",
                        query="Trieste",
                    ),
                    SearchResult(
                        url="https://archive.org/details/extra_dive",
                        title="Extra dive video",
                        source_type=AssetType.VIDEO,
                        provider="internet_archive",
                        query="Trieste",
                    ),
                ],
            )
        ],
    ).save(cfg.search_results_path)

    ev_path = cfg.project_dir / "t_01" / "evidence.md"
    dry = run_finalize(m_path, cfg, search_results_path=sr_path, dry_run=True)
    assert dry.dry_run
    assert dry.report.ok
    assert not cfg.readme_path.exists()
    assert "- https://old.url" in ev_path.read_text(encoding="utf-8")

    run1 = run_finalize(m_path, cfg, search_results_path=sr_path)
    assert run1.report.ok
    assert run1.report.warnings == []
    assert cfg.readme_path.is_file()
    assert not (cfg.project_dir / "t_02").exists()
    ev1 = ev_path.read_text(encoding="utf-8")
    rm1 = cfg.readme_path.read_text(encoding="utf-8")
    assert "## Kept Assets (1)" in ev1
    assert "Show 1 unfetched search URL(s)" in ev1
    assert "[evidence.md](t_01/evidence.md)" in rm1

    run2 = run_finalize(m_path, cfg, search_results_path=sr_path)
    assert run2.report.ok
    assert ev_path.read_text(encoding="utf-8") == ev1
    assert cfg.readme_path.read_text(encoding="utf-8") == rm1


def test_tolerates_corrupt_search_results_json(tmp_path: Path) -> None:
    m_path, cfg = _make_project(tmp_path, name="corrupt_sr")
    cfg.search_results_path.write_text("{not valid json", encoding="utf-8")

    res = run_finalize(m_path, cfg)
    assert res.report.ok
    assert cfg.readme_path.is_file()
    assert "## Kept Assets (1)" in (cfg.project_dir / "t_01" / "evidence.md").read_text(
        encoding="utf-8"
    )


def test_skips_writing_for_unsafe_asset_location(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="unsafe_loc")
    outside = tmp_path / "outside" / "t_01"
    m_path = Manifest(
        project="unsafe_loc",
        root=tmp_path.as_posix(),
        segments=[
            Segment(id="t_01", text="Escaped segment.", asset_location=outside.as_posix()),
        ],
    ).save(cfg.project_dir / "manifest.json")

    res = run_finalize(m_path, cfg)
    assert not res.report.ok
    assert not outside.exists()
    assert any(i.code == "invalid_asset_location" for i in res.report.errors)
