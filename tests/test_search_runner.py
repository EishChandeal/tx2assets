"""Integration tests for Phase 2 search runner, caching, gating, and evidence.md."""

from __future__ import annotations

from pathlib import Path

import pytest

from tx2assets.config import load_config
from tx2assets.schema import AssetType, Entities, Manifest, Segment
from tx2assets.search import (
    ProjectSearchResults,
    SearchAuthError,
    SearchError,
    SearchStageError,
    run_search,
)
from tx2assets.search.providers import FakeSearchProvider


def _sample_manifest(root: Path, project: str = "proj") -> Manifest:
    proj_dir = root / project
    return Manifest(
        project=project,
        root=root.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove in the bathyscaphe Trieste off Guam in 1960.",
                skip=False,
                entities=Entities(
                    people=["Jacques Piccard"],
                    places=["Guam"],
                    dates=["1960"],
                    concepts=["bathyscaphe Trieste"],
                ),
                visual_intent=["archival photo", "map of Guam"],
                asset_location=(proj_dir / "t_01").as_posix(),
            ),
            Segment(
                id="t_02",
                text="Pause and think about that.",
                skip=True,
                entities=Entities(),
                visual_intent=[],
                asset_location=None,
            ),
            Segment(
                id="t_03",
                text="Lt. Don Walsh checked the Trieste gauges in the Mariana Trench.",
                skip=False,
                entities=Entities(
                    people=["Don Walsh"],
                    places=["Mariana Trench"],
                    concepts=["Trieste"],
                ),
                visual_intent=["archival video footage"],
                asset_location=(proj_dir / "t_03").as_posix(),
            ),
        ],
    )


def test_run_search_writes_queries_candidates_evidence_and_hits_cache(tmp_path: Path) -> None:
    root = tmp_path / "my video projects"
    cfg = load_config(root_dir_override=root, project_name_override="trieste demo")
    manifest_path = cfg.project_dir / "manifest.json"
    _sample_manifest(root, "trieste demo").save(manifest_path)

    wiki = FakeSearchProvider("wikimedia", source_type=AssetType.IMAGE, license_hint="CC0")
    yt = FakeSearchProvider("youtube", source_type=AssetType.VIDEO)

    first = run_search(manifest_path, cfg, [wiki, yt])

    assert first.searched_segments == 2
    assert first.skipped_segments == 1
    assert first.total_queries >= 4
    assert first.network_calls > 0
    assert first.cache_hits == 0
    assert first.total_candidates > 0

    saved_manifest = Manifest.load(manifest_path)
    assert saved_manifest.segments[0].queries
    assert saved_manifest.segments[1].queries == []
    assert saved_manifest.segments[2].queries

    # Skipped segment must not have a folder; active segments get URL-only evidence.md.
    assert not (cfg.project_dir / "t_02").exists()
    ev_t01 = cfg.project_dir / "t_01" / "evidence.md"
    assert ev_t01.is_file()
    ev_lines = [ln for ln in ev_t01.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert ev_lines[0] == "# t_01"
    assert all(ln.startswith("- https://") for ln in ev_lines[1:])

    saved_candidates = ProjectSearchResults.load(cfg.search_results_path)
    assert [seg.segment_id for seg in saved_candidates.segments] == ["t_01", "t_03"]
    assert all(seg.results for seg in saved_candidates.segments)

    # Second run must hit the shared disk cache and make zero provider calls.
    wiki.calls.clear()
    yt.calls.clear()
    second = run_search(manifest_path, cfg, [wiki, yt])
    assert second.network_calls == 0
    assert second.cache_hits > 0
    assert wiki.calls == []
    assert yt.calls == []


def test_one_provider_failing_does_not_block_others(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="fault_tol")
    manifest_path = cfg.project_dir / "manifest.json"
    _sample_manifest(tmp_path, "fault_tol").save(manifest_path)

    broken_auth = FakeSearchProvider(
        "tavily",
        outcomes=[SearchAuthError("Bad token tvly-secret-token")],
    )
    flaky = FakeSearchProvider(
        "loc",
        outcomes=[SearchError("Upstream 500"), SearchError("Upstream 500")],
    )
    healthy = FakeSearchProvider("wikimedia", source_type=AssetType.IMAGE, license_hint="CC-BY")

    result = run_search(manifest_path, cfg, [broken_auth, flaky, healthy], use_cache=False)

    assert "tavily" in result.provider_errors
    assert "loc" in result.provider_errors
    assert result.total_candidates > 0
    assert len(broken_auth.calls) == 1  # disabled immediately after auth failure
    assert "Authentication failed for tavily" in caplog.text


def test_youtube_gating_limits_to_one_query_and_prioritizes_video_intent(tmp_path: Path) -> None:
    cfg = load_config(
        root_dir_override=tmp_path,
        project_name_override="yt_gate",
    ).model_copy(update={"provider_max_calls_per_run": {"youtube": 1}})

    manifest = _sample_manifest(tmp_path, "yt_gate")
    yt = FakeSearchProvider("youtube", source_type=AssetType.VIDEO)

    result = run_search(manifest, cfg, [yt], use_cache=False)

    # t_03 has visual_intent=["archival video footage"] so it beats t_01 for the single YT slot.
    assert result.provider_calls["youtube"] == 1
    assert len(yt.calls) == 1
    assert "Walsh" in yt.calls[0][0] or "Mariana" in yt.calls[0][0] or "Trieste" in yt.calls[0][0]


def test_search_dry_run_makes_zero_network_calls_and_no_folders(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="dry_search")
    manifest_path = cfg.project_dir / "manifest.json"
    _sample_manifest(tmp_path, "dry_search").save(manifest_path)

    wiki = FakeSearchProvider("wikimedia")
    res = run_search(manifest_path, cfg, [wiki], dry_run=True)

    assert res.network_calls == 0
    assert res.estimated_network_calls > 0
    assert wiki.calls == []
    assert not (cfg.project_dir / "t_01").exists()
    assert not cfg.search_results_path.exists()
    assert Manifest.load(manifest_path).segments[0].queries


def test_missing_manifest_raises_search_stage_error(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="missing")
    with pytest.raises(SearchStageError, match="Manifest not found"):
        run_search(cfg.project_dir / "manifest.json", cfg, [])
