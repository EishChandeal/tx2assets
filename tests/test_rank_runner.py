"""Integration tests for Phase 4 rank runner: capping, archiving, and idempotency."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from tx2assets.config import load_config
from tx2assets.rank import run_rank
from tx2assets.schema import Asset, AssetType, Entities, Manifest, Segment
from tx2assets.search import ProjectSearchResults, SegmentSearchResults
from tx2assets.search.base import SearchResult


def _make_distinct_image(path: Path, seed: int) -> None:
    img = Image.new("RGB", (120, 90), ((seed * 41) % 255, (seed * 73) % 255, (seed * 29) % 255))
    draw = ImageDraw.Draw(img)
    # Draw distinct grid cells per seed bitmask so every image has a unique phash/dhash.
    for bit in range(9):
        if (seed + 1) & (1 << (bit % 5)) or (bit == seed % 9):
            gx = (bit % 3) * 40
            gy = (bit // 3) * 30
            color = ((bit * 60 + seed * 30) % 255, (255 - seed * 20) % 255, (bit * 40) % 255)
            if (seed + bit) % 2 == 0:
                draw.rectangle([gx + 2, gy + 2, gx + 36, gy + 26], fill=color)
            else:
                draw.ellipse([gx + 2, gy + 2, gx + 36, gy + 26], fill=color)
    img.save(path, format="PNG")


def test_rank_runner_caps_20_candidates_archives_overflow_and_is_idempotent(
    tmp_path: Path,
) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="rank_cap").model_copy(
        update={"max_assets_per_segment": 6, "max_articles_per_segment": 2}
    )
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)

    assets: list[Asset] = []
    search_items: list[SearchResult] = []

    # 12 distinct relevant images + 8 relevant articles = 20 candidates
    for i in range(12):
        fname = f"{i + 1:02d}_trieste_{i}.png"
        _make_distinct_image(seg_dir / fname, i)
        url = f"https://commons.wikimedia.org/wiki/File:Trieste_{i}.png"
        assets.append(Asset(file=fname, type=AssetType.IMAGE, source_url=url))
        search_items.append(
            SearchResult(
                url=url,
                title=f"Jacques Piccard bathyscaphe Trieste Guam 1960 photo {i}",
                snippet="Archival deep sea photograph",
                source_type=AssetType.IMAGE,
                provider="wikimedia",
                query="Trieste Guam",
                license_hint="Public domain",
            )
        )

    for j in range(8):
        fname = f"{13 + j:02d}_article_{j}.md"
        (seg_dir / fname).write_text(
            f"Jacques Piccard bathyscaphe Trieste Guam 1960 Challenger Deep report #{j}.",
            encoding="utf-8",
        )
        url = f"https://news.example.org/trieste_{j}"
        assets.append(Asset(file=fname, type=AssetType.ARTICLE, source_url=url))
        search_items.append(
            SearchResult(
                url=url,
                title=f"Jacques Piccard bathyscaphe Trieste Guam 1960 article {j}",
                snippet="Historical Challenger Deep overview",
                source_type=AssetType.ARTICLE,
                provider="tavily",
                query="Trieste Guam",
            )
        )

    m_path = Manifest(
        project="rank_cap",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove in the bathyscaphe Trieste off Guam in 1960.",
                entities=Entities(
                    people=["Jacques Piccard"],
                    places=["Guam"],
                    dates=["1960"],
                    concepts=["bathyscaphe Trieste"],
                ),
                asset_location=seg_dir.as_posix(),
                assets=assets,
            ),
            Segment(id="t_02", text="Pause and think.", skip=True),
        ],
    ).save(cfg.project_dir / "manifest.json")

    sr_path = ProjectSearchResults(
        project="rank_cap",
        segments=[
            SegmentSearchResults(segment_id="t_01", queries=["Trieste"], results=search_items)
        ],
    ).save(cfg.search_results_path)

    res1 = run_rank(m_path, cfg, search_results_path=sr_path)
    assert res1.kept_assets == 6
    assert res1.rejected_total == 14

    seg1 = res1.manifest.segments[0]
    assert len(seg1.assets) == 6
    # Visual-first article cap keeps articles <= 2 when visuals exist.
    assert sum(1 for a in seg1.assets if a.type is AssetType.ARTICLE) <= 2
    assert all(a.relevance is not None and a.role is not None for a in seg1.assets)
    # Only the 6 kept asset files remain inside t_01/.
    on_disk = sorted(p.name for p in seg_dir.iterdir() if p.is_file())
    assert on_disk == sorted(a.file for a in seg1.assets)
    # Overflow files are archived outside t_01/ for re-ranking.
    assert (cfg.rejected_dir / "t_01" / "archived.json").is_file()

    # Tune cap up to 8 and rerun: archived candidates must restore with zero re-downloads.
    cfg_expanded = cfg.model_copy(update={"max_assets_per_segment": 8})
    res2 = run_rank(m_path, cfg_expanded, search_results_path=sr_path)
    assert res2.kept_assets == 8
    assert len(res2.manifest.segments[0].assets) == 8
    assert len([p for p in seg_dir.iterdir() if p.is_file()]) == 8


def test_rank_runner_filters_low_relevance_and_dry_run_touches_nothing(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="rank_floor").model_copy(
        update={"min_relevance_score": 0.3}
    )
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)
    (seg_dir / "good.md").write_text(
        "Jacques Piccard bathyscaphe Trieste Guam 1960.", encoding="utf-8"
    )
    (seg_dir / "junk.md").write_text("Garden gnome ceramic manufacturing tips.", encoding="utf-8")

    m_path = Manifest(
        project="rank_floor",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove in the bathyscaphe Trieste off Guam in 1960.",
                entities=Entities(people=["Jacques Piccard"], places=["Guam"], dates=["1960"]),
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="good.md",
                        type=AssetType.ARTICLE,
                        source_url="https://ex.org/good",
                    ),
                    Asset(
                        file="junk.md",
                        type=AssetType.ARTICLE,
                        source_url="https://ex.org/junk",
                    ),
                ],
            )
        ],
    ).save(cfg.project_dir / "manifest.json")

    sr_path = ProjectSearchResults(
        project="rank_floor",
        segments=[
            SegmentSearchResults(
                segment_id="t_01",
                queries=["Trieste"],
                results=[
                    SearchResult(
                        url="https://ex.org/good",
                        title="Jacques Piccard Trieste Guam 1960",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste",
                    ),
                    SearchResult(
                        url="https://ex.org/junk",
                        title="Garden gnomes guide",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste",
                    ),
                ],
            )
        ],
    ).save(cfg.search_results_path)

    dry = run_rank(m_path, cfg, search_results_path=sr_path, dry_run=True)
    assert dry.estimated_llm_calls == 1
    assert (seg_dir / "junk.md").is_file()

    live = run_rank(m_path, cfg, search_results_path=sr_path)
    assert live.kept_assets == 1
    assert live.manifest.segments[0].assets[0].file == "good.md"
    assert live.manifest.segments[0].assets[0].license == "unknown"
    assert live.manifest.segments[0].rejected[0].reason == "low_relevance"
    assert not (seg_dir / "junk.md").exists()


def test_rank_runner_skips_weak_deferred_articles_during_backfill(tmp_path: Path) -> None:
    """Articles past max_articles_per_segment only backfill when relevance >= 0.5."""
    from tx2assets.rank.scorer import AssetScore
    from tx2assets.schema import AssetRole

    cfg = load_config(root_dir_override=tmp_path, project_name_override="rank_backfill").model_copy(
        update={
            "max_assets_per_segment": 6,
            "max_articles_per_segment": 2,
            "min_relevance_score": 0.25,
        }
    )
    seg_dir = cfg.project_dir / "t_01"
    seg_dir.mkdir(parents=True)

    scores = [0.9, 0.85, 0.65, 0.30, 0.25]
    assets: list[Asset] = []
    for i, _ in enumerate(scores):
        fname = f"art_{i}.md"
        (seg_dir / fname).write_text(f"Article body {i}.", encoding="utf-8")
        assets.append(
            Asset(file=fname, type=AssetType.ARTICLE, source_url=f"https://ex.org/art_{i}")
        )

    class _FixedScorer:
        def score_segments(self, inputs):
            return {
                inp.segment.id: [
                    AssetScore(relevance=val, role=AssetRole.EVIDENCE) for val in scores
                ]
                for inp in inputs
            }

    m_path = Manifest(
        project="rank_backfill",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Example segment.",
                asset_location=seg_dir.as_posix(),
                assets=assets,
            )
        ],
    ).save(cfg.project_dir / "manifest.json")

    res = run_rank(m_path, cfg, scorer=_FixedScorer())
    kept_files = [a.file for a in res.manifest.segments[0].assets]
    assert kept_files == ["art_0.md", "art_1.md", "art_2.md"]
    assert res.rejected_by_reason == {"low_relevance": 2}
