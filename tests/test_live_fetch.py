"""Live smoke test for Phase 3 fetching across real public media and article URLs."""

from __future__ import annotations

from pathlib import Path

import pytest

from tx2assets.config import load_config
from tx2assets.fetch import run_fetch
from tx2assets.schema import AssetType, Manifest, Segment
from tx2assets.search import ProjectSearchResults, SegmentSearchResults
from tx2assets.search.base import SearchResult


@pytest.mark.live
def test_live_fetch_mixed_urls_downloads_and_classifies_failures(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="live_fetch").model_copy(
        update={"domain_min_delay_s": 0.2, "max_downloads_per_segment": 5}
    )
    proj_dir = cfg.project_dir
    m_path = Manifest(
        project="live_fetch",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Trieste dive",
                asset_location=(proj_dir / "t_01").as_posix(),
            )
        ],
    ).save(proj_dir / "manifest.json")
    sr_path = ProjectSearchResults(
        project="live_fetch",
        segments=[
            SegmentSearchResults(
                segment_id="t_01",
                queries=["Trieste"],
                results=[
                    SearchResult(
                        url="https://upload.wikimedia.org/wikipedia/commons/3/33/Bathyscaphe_Trieste_Piccard-Walsh.jpg",
                        title="Trieste Piccard Walsh",
                        source_type=AssetType.IMAGE,
                        provider="wikimedia",
                        query="Trieste",
                    ),
                    SearchResult(
                        url="https://en.wikipedia.org/wiki/Trieste_(bathyscaphe)",
                        title="Trieste Wikipedia",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste",
                    ),
                    SearchResult(
                        url="https://en.wikipedia.org/wiki/This_Page_Does_Not_Exist_Tx2assets_404",
                        title="Missing Page",
                        source_type=AssetType.ARTICLE,
                        provider="tavily",
                        query="Trieste",
                    ),
                ],
            )
        ],
    ).save(proj_dir / "search_results.json")

    res = run_fetch(m_path, sr_path, cfg)
    assert res.downloaded_count >= 1
    assert res.unscraped_count >= 1
