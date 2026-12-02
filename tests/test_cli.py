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
from tx2assets.schema import Entities, Manifest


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
