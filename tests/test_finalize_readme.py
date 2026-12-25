"""Unit tests for Phase 5 project-level `README.md` generation."""

from __future__ import annotations

from pathlib import Path

from tx2assets.finalize.readme import render_project_readme, write_project_readme
from tx2assets.schema import (
    Asset,
    AssetRole,
    AssetType,
    FailureReason,
    Manifest,
    RejectedAsset,
    Segment,
    UnscrapedItem,
)


def test_renders_summary_navigation_and_attention_flags(tmp_path: Path) -> None:
    manifest = Manifest(
        project="demo_proj",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove in the bathyscaphe Trieste off Guam in 1960.",
                asset_location=(tmp_path / "demo_proj" / "t_01").as_posix(),
                assets=[
                    Asset(
                        file="01_pic.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://ex.org/1",
                        license="public_domain",
                        relevance=0.9,
                        role=AssetRole.EVIDENCE,
                    ),
                    Asset(
                        file="02_doc.md",
                        type=AssetType.ARTICLE,
                        source_url="https://ex.org/2",
                        license="unknown",
                        relevance=0.7,
                        role=AssetRole.EVIDENCE,
                    ),
                ],
                unscraped=[UnscrapedItem(url="https://ex.org/fail", reason=FailureReason.TIMEOUT)],
                rejected=[RejectedAsset(source_url="https://ex.org/rej", reason="low_relevance")],
            ),
            Segment(id="t_02", text="Pause and reflect.", skip=True),
            Segment(
                id="t_03",
                text="Empty active segment with no fetched assets.",
                asset_location=(tmp_path / "demo_proj" / "t_03").as_posix(),
            ),
        ],
    )

    md = render_project_readme(manifest)
    assert "# demo_proj" in md
    assert "| Active segments | 2 |" in md
    assert "| Skipped segments | 1 |" in md
    assert "| Kept assets | 2 |" in md
    assert "| Unscraped sources | 1 |" in md
    assert "| Rejected candidates | 1 |" in md
    assert "`article`: 1, `image`: 1" in md
    assert "`public_domain`: 1, `unknown`: 1" in md
    assert "[evidence.md](t_01/evidence.md)" in md
    assert "| `t_02` | `skipped` | 0 | 0 | 0 | — |" in md
    assert "`t_01`: 1 unscraped source(s), 1 asset(s) with `unknown` license" in md
    assert "`t_03`: 0 kept assets" in md

    readme_path = tmp_path / "README.md"
    assert write_project_readme(manifest, readme_path) == readme_path
    assert readme_path.read_text(encoding="utf-8") == md
