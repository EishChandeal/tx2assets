"""Unit tests for Phase 5 per-segment `evidence.md` generation."""

from __future__ import annotations

from pathlib import Path

from tx2assets.finalize.evidence import render_segment_evidence, write_segment_evidence
from tx2assets.schema import (
    Asset,
    AssetRole,
    AssetType,
    Entities,
    FailureReason,
    RejectedAsset,
    Segment,
    UnscrapedItem,
)
from tx2assets.search.base import SearchResult


def test_renders_full_tables_and_escapes_markdown_chars() -> None:
    seg = Segment(
        id="t_01",
        text="Line one\nLine two off Guam.",
        entities=Entities(people=["Jacques Piccard"], places=["Guam"]),
        visual_intent=["archival photo"],
        queries=["Jacques Piccard Guam"],
        assets=[
            Asset(
                file="01_pic.jpg",
                type=AssetType.IMAGE,
                source_url="https://en.wikipedia.org/wiki/Trieste_(1960)",
                license="public_domain",
                relevance=0.92,
                role=AssetRole.EVIDENCE,
            )
        ],
        unscraped=[
            UnscrapedItem(
                url="https://paywall.example/story?a=1|2",
                reason=FailureReason.PAYWALL,
                note="Paywall | blocked\nplease subscribe",
            )
        ],
        rejected=[
            RejectedAsset(
                source_url="https://noise.example/sphere",
                reason="low_relevance",
            )
        ],
    )
    search_items = [
        SearchResult(
            url="https://en.wikipedia.org/wiki/Trieste_(1960)",
            title="Already kept",
            source_type=AssetType.IMAGE,
            provider="wikimedia",
            query="q",
        ),
        SearchResult(
            url="https://archive.org/details/extra_item",
            title="Extra | Title\nHere",
            source_type=AssetType.VIDEO,
            provider="internet_archive",
            query="q",
        ),
    ]

    md = render_segment_evidence(seg, search_results=search_items, include_unfetched=True)
    assert "# t_01" in md
    assert "> Line one\n> Line two off Guam." in md
    assert "[01_pic.jpg](01_pic.jpg)" in md
    assert "0.92" in md
    assert "Trieste_%281960%29" in md
    assert "Paywall \\| blocked please subscribe" in md
    assert "<https://paywall.example/story?a=1%7C2>" in md
    assert "<details>" in md
    assert "Show 1 unfetched search URL(s)" in md
    assert "Extra \\| Title Here" in md
    assert "Already kept" not in md

    md_no_extra = render_segment_evidence(seg, search_results=search_items, include_unfetched=False)
    assert "<details>" not in md_no_extra


def test_overwrites_phase2_evidence_atomically_and_skips_skipped_segments(tmp_path: Path) -> None:
    seg_dir = tmp_path / "t_01"
    seg_dir.mkdir()
    (seg_dir / "evidence.md").write_text("# t_01\n\n- https://old.example/url\n", encoding="utf-8")

    active = Segment(id="t_01", text="Active segment.")
    out_path = write_segment_evidence(active, target_dir=seg_dir)
    assert out_path == seg_dir / "evidence.md"
    rendered = out_path.read_text(encoding="utf-8")
    assert "## Kept Assets (0)" in rendered
    assert "_None._" in rendered
    assert "https://old.example/url" not in rendered

    skip_dir = tmp_path / "t_02"
    skipped = Segment(id="t_02", text="Filler.", skip=True)
    assert write_segment_evidence(skipped, target_dir=skip_dir) is None
    assert not skip_dir.exists()
