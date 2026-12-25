"""End-to-end offline tests for the Phase 6 pipeline orchestrator."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from PIL import Image

from tx2assets.config import load_config
from tx2assets.llm import FakeLLMClient
from tx2assets.pipeline import (
    PipelineError,
    StageStatus,
    build_resume_command,
    resolve_stage_slice,
    run_pipeline,
)
from tx2assets.rank import HeuristicRelevanceScorer
from tx2assets.schema import AssetType, Manifest, Segment
from tx2assets.search.base import SearchResult
from tx2assets.search.providers import FakeSearchProvider


def _jpeg_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (40, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def _mock_http_client(image_bytes: bytes) -> httpx.Client:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("robots.txt"):
            return httpx.Response(404)
        return httpx.Response(
            200,
            headers={"Content-Type": "image/jpeg"},
            content=image_bytes,
        )

    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_resolve_stage_slice_valid_and_invalid() -> None:
    assert resolve_stage_slice() == ("extract", "search", "fetch", "rank", "finalize")
    assert resolve_stage_slice(from_stage="search", until_stage="rank") == (
        "search",
        "fetch",
        "rank",
    )
    with pytest.raises(PipelineError, match="comes after"):
        resolve_stage_slice(from_stage="rank", until_stage="search")
    with pytest.raises(PipelineError, match="Unknown --from-stage"):
        resolve_stage_slice(from_stage="bogus")


def test_preflight_checks_inputs_keys_and_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cfg = load_config(root_dir_override=tmp_path, project_name_override="pf_proj")
    tx = tmp_path / "script.txt"
    tx.write_text("Jacques Piccard dove off Guam in 1960.", encoding="utf-8")

    with pytest.raises(PipelineError, match="required"):
        run_pipeline(cfg, transcript_path=None)

    with pytest.raises(PipelineError, match="not found"):
        run_pipeline(cfg, transcript_path=tmp_path / "missing.txt")

    with pytest.raises(PipelineError, match="GEMINI_API_KEY"):
        run_pipeline(cfg, transcript_path=tx, providers=[FakeSearchProvider("wikimedia")])

    with pytest.raises(PipelineError, match="No search providers"):
        run_pipeline(
            cfg,
            transcript_path=tx,
            no_llm=True,
            llm_client=FakeLLMClient(),
            providers=[],
        )

    with pytest.raises(PipelineError, match="Manifest not found"):
        run_pipeline(cfg, from_stage="search", providers=[FakeSearchProvider("wikimedia")])

    Manifest(project="pf_proj", root=tmp_path.as_posix(), segments=[]).save(
        cfg.project_dir / "manifest.json"
    )
    with pytest.raises(PipelineError, match="search_results.json not found"):
        run_pipeline(cfg, from_stage="fetch", until_stage="fetch")


def test_overwrite_guard_and_force_reset(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="guard_proj")
    tx = tmp_path / "script.txt"
    tx.write_text("Jacques Piccard dove off Guam in 1960.", encoding="utf-8")

    stale_dir = cfg.project_dir / "t_01"
    stale_dir.mkdir(parents=True)
    (stale_dir / "old_orphan.jpg").write_bytes(b"stale")
    (cfg.rejected_dir / "t_01").mkdir(parents=True)
    (cfg.rejected_dir / "t_01" / "old.jpg").write_bytes(b"stale")
    cfg.search_results_path.write_text("{}", encoding="utf-8")
    cfg.logs_dir.mkdir(parents=True)
    (cfg.logs_dir / "tx2assets.log").write_text("keep me", encoding="utf-8")

    Manifest(
        project="guard_proj",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Old.",
                queries=["old query"],
                asset_location=stale_dir.as_posix(),
            )
        ],
    ).save(cfg.project_dir / "manifest.json")

    with pytest.raises(PipelineError, match="--force"):
        run_pipeline(
            cfg,
            transcript_path=tx,
            llm_client=FakeLLMClient(),
            providers=[FakeSearchProvider("wikimedia")],
            scorer=HeuristicRelevanceScorer(),
        )

    fake_provider = FakeSearchProvider(
        "wikimedia",
        outcomes=[
            [
                SearchResult(
                    url="https://commons.wikimedia.org/wiki/File:Trieste.jpg",
                    title="Jacques Piccard Trieste Guam 1960",
                    source_type=AssetType.IMAGE,
                    provider="wikimedia",
                    query="q",
                    license_hint="Public domain",
                )
            ]
        ],
    )
    fake_llm = FakeLLMClient()
    with _mock_http_client(_jpeg_bytes()) as client:
        res = run_pipeline(
            cfg,
            transcript_path=tx,
            force=True,
            llm_client=fake_llm,
            providers=[fake_provider],
            scorer=HeuristicRelevanceScorer(),
            http_client=client,
        )

    assert res.ok
    assert not (stale_dir / "old_orphan.jpg").exists()
    assert not cfg.rejected_dir.exists()
    assert (cfg.logs_dir / "tx2assets.log").read_text(encoding="utf-8") == "keep me"


def test_dry_run_performs_zero_disk_writes(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="dry_pipe")
    tx = tmp_path / "script.txt"
    tx.write_text(
        "Jacques Piccard dove off Guam in 1960.\n\nThe Trieste reached Challenger Deep.",
        encoding="utf-8",
    )

    res = run_pipeline(
        cfg,
        transcript_path=tx,
        dry_run=True,
        providers=[FakeSearchProvider("wikimedia")],
        no_llm=True,
    )
    assert res.dry_run
    assert res.ok
    assert [s.status for s in res.stages] == [StageStatus.PLANNED] * 5
    assert "2 segment(s)" in res.stages[0].summary
    assert not cfg.project_dir.exists()


def test_full_end_to_end_pipeline_offline(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="e2e_proj")
    tx = tmp_path / "script.txt"
    tx.write_text("Jacques Piccard dove in Trieste off Guam in 1960.", encoding="utf-8")

    fake_llm = FakeLLMClient()
    fake_provider = FakeSearchProvider(
        "wikimedia",
        outcomes=[
            [
                SearchResult(
                    url="https://commons.wikimedia.org/wiki/File:Trieste.jpg",
                    title="Jacques Piccard Trieste Guam 1960",
                    source_type=AssetType.IMAGE,
                    provider="wikimedia",
                    query="Trieste",
                    license_hint="Public domain",
                )
            ]
        ],
    )
    started: list[str] = []
    with _mock_http_client(_jpeg_bytes()) as client:
        res = run_pipeline(
            cfg,
            transcript_path=tx,
            llm_client=fake_llm,
            providers=[fake_provider],
            scorer=HeuristicRelevanceScorer(),
            http_client=client,
            on_stage_start=started.append,
        )

    assert res.ok
    assert started == ["extract", "search", "fetch", "rank", "finalize"]
    assert all(s.status is StageStatus.COMPLETED for s in res.stages)
    assert res.total_duration_s >= 0.0
    assert cfg.readme_path.is_file()
    assert (cfg.project_dir / "t_01" / "evidence.md").is_file()
    assert res.finalize is not None and res.finalize.report.ok


def test_all_batches_failed_halts_before_search(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path, project_name_override="fail_ext")
    tx = tmp_path / "script.txt"
    tx.write_text("Jacques Piccard dove off Guam in 1960.", encoding="utf-8")
    fake_provider = FakeSearchProvider("wikimedia")

    res = run_pipeline(
        cfg,
        transcript_path=tx,
        llm_client=FakeLLMClient(invalid_json_always=True),
        providers=[fake_provider],
        scorer=HeuristicRelevanceScorer(),
    )

    assert not res.ok
    assert res.failed_stage == "extract"
    assert [s.stage for s in res.stages] == ["extract"]
    assert fake_provider.calls == []


def test_build_resume_command_quotes_spaces_and_preserves_flags(tmp_path: Path) -> None:
    space_root = tmp_path / "my video root"
    space_root.mkdir()
    cfg = load_config(root_dir_override=space_root, project_name_override="demo show")

    cmd_fetch = build_resume_command(
        "fetch",
        cfg,
        transcript_path=tmp_path / "ignored.txt",
        until_stage="finalize",
        use_cache=False,
        retry_failed=True,
        no_llm=True,
        strict=True,
    )
    assert "--from-stage fetch" in cmd_fetch
    assert "--until-stage finalize" in cmd_fetch
    assert "--no-cache" in cmd_fetch
    assert "--retry-failed" in cmd_fetch
    assert "--no-llm" in cmd_fetch
    assert "--strict" in cmd_fetch
    assert "ignored.txt" not in cmd_fetch
    assert "my video root" in cmd_fetch
    assert "demo show" in cmd_fetch
