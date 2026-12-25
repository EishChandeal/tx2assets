"""Tests for tx2assets.cli, logging_setup, and run.py entrypoint."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from tx2assets import __version__
from tx2assets.cli import main
from tx2assets.config import AppConfig, SegmentationMode
from tx2assets.llm import FakeLLMClient
from tx2assets.schema import AssetType, Entities, Manifest


def test_help_exits_zero_and_mentions_key_options(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    for flag in (
        "transcript",
        "--root",
        "--project",
        "--config",
        "--stage",
        "--segmentation",
        "--verbose",
        "--dry-run",
        "--version",
    ):
        assert flag in out


def test_version_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in (captured.out + captured.err)


def test_missing_transcript_returns_nonzero_and_clear_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "does_not_exist.txt"
    exit_code = main([str(missing), "--root", str(tmp_path)])

    assert exit_code != 0
    err = capsys.readouterr().err
    assert "Transcript file not found" in err


def test_directory_as_transcript_returns_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main([str(tmp_path), "--root", str(tmp_path)])

    assert exit_code != 0
    err = capsys.readouterr().err
    assert "not a file" in err


def test_invalid_config_returns_nonzero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    transcript = tmp_path / "sample.txt"
    transcript.write_text("Hello world.", encoding="utf-8")

    exit_code = main([str(transcript), "--config", str(tmp_path / "missing.yaml")])

    assert exit_code != 0
    err = capsys.readouterr().err
    assert "Configuration error" in err


def test_missing_gemini_api_key_exits_nonzero_with_actionable_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    transcript = tmp_path / "sample.txt"
    transcript.write_text("On January 23, 1960, Trieste dove near Guam.", encoding="utf-8")

    exit_code = main([str(transcript), "--root", str(tmp_path), "--project", "nokey"])

    assert exit_code != 0
    err = capsys.readouterr().err
    assert "GEMINI_API_KEY" in err
    assert ".env" in err
    assert "Traceback" not in err
    assert not (tmp_path / "nokey" / "logs").exists()


def test_dry_run_makes_zero_llm_calls_writes_manifest_and_skips_logs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    called = False

    def fail_if_called(_config: AppConfig) -> FakeLLMClient:
        nonlocal called
        called = True
        return FakeLLMClient()

    monkeypatch.setattr("tx2assets.cli.create_llm_client", fail_if_called)

    cli_root = tmp_path / "dry_root"
    transcript = tmp_path / "sample.txt"
    transcript.write_text(
        "On January 23, 1960, Jacques Piccard dove near Guam.\n\n"
        "The bathyscaphe Trieste reached the Challenger Deep.",
        encoding="utf-8",
    )

    with caplog.at_level(logging.INFO, logger="tx2assets"):
        exit_code = main(
            [str(transcript), "--root", str(cli_root), "--project", "demo", "--dry-run"]
        )

    assert exit_code == 0
    assert called is False
    assert not (cli_root / "demo" / "logs").exists()
    manifest_path = cli_root / "demo" / "manifest.json"
    assert manifest_path.is_file()
    manifest = Manifest.load(manifest_path)
    assert len(manifest.segments) == 2
    assert all(seg.entities == Entities() for seg in manifest.segments)

    out = capsys.readouterr().out
    assert "Segments total     : 2" in out
    assert "Estimated API calls: 1" in out
    assert "Dry run complete: 2 segments, estimated 1 API call(s)" in caplog.text


def test_root_and_segmentation_overrides_reach_config_and_print_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    observed_configs: list[AppConfig] = []

    def fake_factory(config: AppConfig) -> FakeLLMClient:
        observed_configs.append(config)
        return FakeLLMClient()

    monkeypatch.setattr("tx2assets.cli.create_llm_client", fake_factory)

    yaml_root = tmp_path / "yaml_root"
    cli_root = tmp_path / "cli_root"

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        f"root_dir: '{yaml_root}'\nproject_name: from_yaml\nsegmentation_mode: paragraph\n",
        encoding="utf-8",
    )

    transcript = tmp_path / "sample.txt"
    transcript.write_text(
        "Dr. Auguste Piccard built Trieste in 1953. Wait a second, think about that.",
        encoding="utf-8",
    )

    exit_code = main(
        [
            str(transcript),
            "--config",
            str(cfg_file),
            "--root",
            str(cli_root),
            "--project",
            "demo",
            "--segmentation",
            "sentence",
            "--verbose",
        ]
    )

    assert exit_code == 0
    assert len(observed_configs) == 1
    assert observed_configs[0].root_dir == cli_root.resolve()
    assert observed_configs[0].segmentation_mode == SegmentationMode.SENTENCE

    expected_log = cli_root / "demo" / "logs" / "tx2assets.log"
    assert expected_log.is_file()
    assert not (yaml_root / "from_yaml").exists()

    out = capsys.readouterr().out
    assert "Segments total     : 2" in out
    assert "Extracted          : 1" in out
    assert "Skipped            : 1" in out
    assert "Failed             : 0" in out
    assert str(cli_root / "demo" / "manifest.json") in out


def test_all_batches_failed_returns_nonzero_while_partial_returns_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcript = tmp_path / "sample.txt"
    transcript.write_text(
        "First segment in 1960.\n\nSecond segment in 1973.",
        encoding="utf-8",
    )
    cfg_file = tmp_path / "cfg.yaml"
    cfg_file.write_text("llm_batch_size: 1\n", encoding="utf-8")

    monkeypatch.setattr(
        "tx2assets.cli.create_llm_client",
        lambda _c: FakeLLMClient(invalid_json_always=True),
    )
    assert main([str(transcript), "--config", str(cfg_file), "--root", str(tmp_path)]) == 1

    monkeypatch.setattr(
        "tx2assets.cli.create_llm_client",
        lambda _c: FakeLLMClient(fail_segment_ids=["t_02"]),
    )
    assert main([str(transcript), "--config", str(cfg_file), "--root", str(tmp_path)]) == 0


def test_empty_transcript_returns_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("tx2assets.cli.create_llm_client", lambda _c: FakeLLMClient())
    empty = tmp_path / "empty.txt"
    empty.write_text("   \n", encoding="utf-8")

    exit_code = main([str(empty), "--root", str(tmp_path), "--project", "empty"])
    assert exit_code == 1
    assert "empty" in capsys.readouterr().err


def test_run_py_dry_run_entrypoint(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    transcript = tmp_path / "sample.txt"
    transcript.write_text("Entrypoint smoke test with plenty of text.", encoding="utf-8")
    out_root = tmp_path / "projects"

    result = subprocess.run(
        [
            sys.executable,
            str(repo_root / "run.py"),
            str(transcript),
            "--root",
            str(out_root),
            "--project",
            "smoke",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "Extraction summary (dry-run):" in result.stdout
    assert (out_root / "smoke" / "manifest.json").is_file()
    assert not (out_root / "smoke" / "logs").exists()


def test_cli_stage_extract_requires_transcript(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(["--root", str(tmp_path), "--project", "no_tx"])
    assert exit_code == 1
    assert "transcript file path is required" in capsys.readouterr().err


def test_cli_stage_search_runs_on_existing_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tx2assets.schema import Segment
    from tx2assets.search.providers import FakeSearchProvider

    proj_dir = tmp_path / "cli_search"
    Manifest(
        project="cli_search",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove near Guam in 1960.",
                entities=Entities(people=["Jacques Piccard"], places=["Guam"], dates=["1960"]),
                visual_intent=["archival photo"],
                asset_location=(proj_dir / "t_01").as_posix(),
            )
        ],
    ).save(proj_dir / "manifest.json")

    fake_provider = FakeSearchProvider("wikimedia")
    monkeypatch.setattr("tx2assets.cli.create_search_providers", lambda _c: [fake_provider])

    exit_code = main(
        ["--stage", "search", "--root", str(tmp_path), "--project", "cli_search", "--no-cache"]
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Search summary:" in out
    assert "Candidates found" in out
    assert (proj_dir / "t_01" / "evidence.md").is_file()
    assert (proj_dir / "search_results.json").is_file()


def test_cli_stage_search_dry_run_skips_network_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tx2assets.schema import Segment
    from tx2assets.search.providers import FakeSearchProvider

    proj_dir = tmp_path / "cli_dry_search"
    Manifest(
        project="cli_dry_search",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Neil Armstrong landed Apollo 11 in 1969.",
                entities=Entities(people=["Neil Armstrong"], events=["Apollo 11"], dates=["1969"]),
                visual_intent=["moon photo"],
                asset_location=(proj_dir / "t_01").as_posix(),
            )
        ],
    ).save(proj_dir / "manifest.json")

    fake_provider = FakeSearchProvider("wikimedia")
    monkeypatch.setattr("tx2assets.cli.create_search_providers", lambda _c: [fake_provider])

    exit_code = main(
        ["--stage", "search", "--root", str(tmp_path), "--project", "cli_dry_search", "--dry-run"]
    )

    assert exit_code == 0
    assert fake_provider.calls == []
    assert not (proj_dir / "logs").exists()
    assert not (proj_dir / "t_01").exists()
    assert "Search summary (dry-run):" in capsys.readouterr().out


def test_cli_stage_search_missing_manifest_returns_nonzero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tx2assets.search.providers import FakeSearchProvider

    monkeypatch.setattr(
        "tx2assets.cli.create_search_providers", lambda _c: [FakeSearchProvider("wikimedia")]
    )
    exit_code = main(["--stage", "search", "--root", str(tmp_path), "--project", "missing_proj"])
    assert exit_code == 1
    assert "Manifest not found" in capsys.readouterr().err


def test_cli_stage_fetch_dry_run_and_live_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tx2assets.fetch import FetchStageResult
    from tx2assets.schema import Segment
    from tx2assets.search import ProjectSearchResults, SegmentSearchResults
    from tx2assets.search.base import SearchResult

    proj_dir = tmp_path / "cli_fetch"
    Manifest(
        project="cli_fetch",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Trieste dive",
                asset_location=(proj_dir / "t_01").as_posix(),
            )
        ],
    ).save(proj_dir / "manifest.json")
    ProjectSearchResults(
        project="cli_fetch",
        segments=[
            SegmentSearchResults(
                segment_id="t_01",
                queries=["Trieste"],
                results=[
                    SearchResult(
                        url="https://example.org/trieste.jpg",
                        title="Trieste",
                        source_type=AssetType.IMAGE,
                        provider="wikimedia",
                        query="Trieste",
                    )
                ],
            )
        ],
    ).save(proj_dir / "search_results.json")

    exit_dry = main(
        ["--stage", "fetch", "--root", str(tmp_path), "--project", "cli_fetch", "--dry-run"]
    )
    assert exit_dry == 0
    assert "Fetch summary (dry-run):" in capsys.readouterr().out
    assert not (proj_dir / "logs").exists()

    monkeypatch.setattr(
        "tx2assets.cli.run_fetch",
        lambda m_path, _sr, _cfg, **_kw: FetchStageResult(
            manifest=Manifest.load(m_path),
            manifest_path=m_path,
            total_segments=1,
            fetched_segments=1,
            skipped_segments=0,
            downloaded_count=1,
            resumed_skipped_count=0,
            unscraped_count=0,
            estimated_candidates=1,
            downloaded_by_type={"image": 1},
        ),
    )
    exit_live = main(
        ["--stage", "fetch", "--root", str(tmp_path), "--project", "cli_fetch", "--retry-failed"]
    )
    assert exit_live == 0
    out = capsys.readouterr().out
    assert "Fetch summary:" in out
    assert "image=1" in out


def test_cli_stage_fetch_missing_inputs_returns_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exit_code = main(["--stage", "fetch", "--root", str(tmp_path), "--project", "missing_fetch"])
    assert exit_code == 1
    assert "Manifest not found" in capsys.readouterr().err


def test_cli_stage_rank_no_llm_and_dry_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tx2assets.schema import Asset, Segment

    proj_dir = tmp_path / "cli_rank"
    seg_dir = proj_dir / "t_01"
    seg_dir.mkdir(parents=True)
    (seg_dir / "note.md").write_text("Jacques Piccard bathyscaphe Trieste Guam.", encoding="utf-8")
    Manifest(
        project="cli_rank",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Jacques Piccard dove near Guam in Trieste.",
                entities=Entities(people=["Jacques Piccard"], places=["Guam"]),
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="note.md",
                        type=AssetType.ARTICLE,
                        source_url="https://example.org/note",
                    )
                ],
            )
        ],
    ).save(proj_dir / "manifest.json")

    dry = main(["--stage", "rank", "--root", str(tmp_path), "--project", "cli_rank", "--dry-run"])
    assert dry == 0
    assert "Rank summary (dry-run):" in capsys.readouterr().out
    assert not (proj_dir / "logs").exists()

    ranked = main(["--stage", "rank", "--root", str(tmp_path), "--project", "cli_rank", "--no-llm"])
    assert ranked == 0
    out = capsys.readouterr().out
    assert "Rank summary:" in out
    assert "Kept assets        : 1" in out
    assert Manifest.load(proj_dir / "manifest.json").segments[0].assets[0].relevance is not None


def test_cli_stage_finalize_dry_run_strict_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import hashlib

    from tx2assets.schema import Asset, AssetRole, Segment

    proj_dir = tmp_path / "cli_fin"
    seg_dir = proj_dir / "t_01"
    seg_dir.mkdir(parents=True)
    payload = b"image bytes"
    (seg_dir / "pic.jpg").write_bytes(payload)
    Manifest(
        project="cli_fin",
        root=tmp_path.as_posix(),
        segments=[
            Segment(
                id="t_01",
                text="Example finalized segment.",
                asset_location=seg_dir.as_posix(),
                assets=[
                    Asset(
                        file="pic.jpg",
                        type=AssetType.IMAGE,
                        source_url="https://example.org/pic.jpg",
                        license="unknown",
                        relevance=0.8,
                        role=AssetRole.EVIDENCE,
                        sha256=hashlib.sha256(payload).hexdigest(),
                    )
                ],
            )
        ],
    ).save(proj_dir / "manifest.json")

    dry = main(
        ["--stage", "finalize", "--root", str(tmp_path), "--project", "cli_fin", "--dry-run"]
    )
    assert dry == 0
    assert "Finalize summary (dry-run):" in capsys.readouterr().out
    assert not (proj_dir / "README.md").exists()

    ok_code = main(["--stage", "finalize", "--root", str(tmp_path), "--project", "cli_fin"])
    assert ok_code == 0
    out = capsys.readouterr().out
    assert "Finalize summary:" in out
    assert "Warnings           : 1" in out
    assert (proj_dir / "README.md").is_file()
    assert (seg_dir / "evidence.md").is_file()

    strict_code = main(
        ["--stage", "finalize", "--root", str(tmp_path), "--project", "cli_fin", "--strict"]
    )
    assert strict_code == 1
    capsys.readouterr()

    # Removing the referenced asset makes finalize fail with exit code 1.
    (seg_dir / "pic.jpg").unlink()
    err_code = main(["--stage", "finalize", "--root", str(tmp_path), "--project", "cli_fin"])
    assert err_code == 1
    assert "missing_asset_file" in capsys.readouterr().out


def test_cli_stage_all_dry_run_flag_guards_and_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tx = tmp_path / "tx.txt"
    tx.write_text("Jacques Piccard dove off Guam in 1960.", encoding="utf-8")

    # Stage-range flags without --stage all fail fast.
    bad = main(["--stage", "search", "--from-stage", "search", "--root", str(tmp_path)])
    assert bad == 1
    assert "--stage all" in capsys.readouterr().err

    # Invalid range fails fast.
    bad_range = main(
        [
            str(tx),
            "--stage",
            "all",
            "--from-stage",
            "rank",
            "--until-stage",
            "search",
            "--root",
            str(tmp_path),
        ]
    )
    assert bad_range == 1
    assert "comes after" in capsys.readouterr().err

    # Dry-run succeeds with zero disk writes.
    dry = main(
        [
            str(tx),
            "--stage",
            "all",
            "--root",
            str(tmp_path),
            "--project",
            "cli_all_dry",
            "--dry-run",
            "--no-llm",
        ]
    )
    assert dry == 0
    assert "Pipeline summary (dry-run):" in capsys.readouterr().out
    assert not (tmp_path / "cli_all_dry").exists()

    # KeyboardInterrupt prints exact resume stage and exits 130.
    def _interrupt(*args, **kwargs):
        kwargs["on_stage_start"]("fetch")
        raise KeyboardInterrupt

    monkeypatch.setattr("tx2assets.cli.run_pipeline", _interrupt)
    interrupted = main(
        [
            str(tx),
            "--stage",
            "all",
            "--root",
            str(tmp_path),
            "--project",
            "cli_int",
        ]
    )
    assert interrupted == 130
    err = capsys.readouterr().err
    assert "stage 'fetch'" in err
    assert "--from-stage fetch" in err


def test_cli_single_stage_keyboard_interrupt_returns_130(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _raise_interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("tx2assets.cli.run_finalize", _raise_interrupt)
    code = main(["--stage", "finalize", "--root", str(tmp_path), "--project", "int_single"])
    assert code == 130
    assert "Interrupted during stage 'finalize'." in capsys.readouterr().err
