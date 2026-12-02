"""Tests for tx2assets.cli, logging_setup, and run.py entrypoint."""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tx2assets import __version__
from tx2assets.cli import main


@pytest.fixture(autouse=True)
def _close_tx2assets_log_handlers() -> Iterator[None]:
    """Close tx2assets logger handlers after each test for Windows temp cleanup."""
    yield
    logger = logging.getLogger("tx2assets")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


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


def test_root_override_reaches_config_and_creates_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    yaml_root = tmp_path / "yaml_root"
    cli_root = tmp_path / "cli_root"

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"root_dir: '{yaml_root}'\nproject_name: from_yaml\n", encoding="utf-8")

    transcript = tmp_path / "sample.txt"
    transcript.write_text("Sample transcript line.", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="tx2assets"):
        exit_code = main(
            [
                str(transcript),
                "--config",
                str(cfg_file),
                "--root",
                str(cli_root),
                "--project",
                "demo",
                "--verbose",
            ]
        )

    assert exit_code == 0
    expected_log = cli_root / "demo" / "logs" / "tx2assets.log"
    assert expected_log.is_file()
    assert not (yaml_root / "from_yaml").exists()
    assert "Phase 0: no pipeline stages implemented yet" in caplog.text
    assert "Phase 0: no pipeline stages implemented yet" in expected_log.read_text(encoding="utf-8")


def test_dry_run_skips_creating_logs_dir(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    cli_root = tmp_path / "dry_root"
    transcript = tmp_path / "sample.txt"
    transcript.write_text("Sample transcript line.", encoding="utf-8")

    with caplog.at_level(logging.INFO, logger="tx2assets"):
        exit_code = main(
            [str(transcript), "--root", str(cli_root), "--project", "demo", "--dry-run"]
        )

    assert exit_code == 0
    assert not (cli_root / "demo" / "logs").exists()
    assert "Phase 0: no pipeline stages implemented yet" in caplog.text


def test_run_py_entrypoint(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    transcript = tmp_path / "sample.txt"
    transcript.write_text("Entrypoint smoke test.", encoding="utf-8")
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
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "Phase 0: no pipeline stages implemented yet" in result.stderr
    assert (out_root / "smoke" / "logs" / "tx2assets.log").is_file()
