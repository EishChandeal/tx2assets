"""Tests for tx2assets.config."""

from pathlib import Path

import pytest

from tx2assets.config import ConfigError, load_config
from tx2assets.schema import AssetType


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate tests from ambient API keys or TX2ASSETS_* env vars."""
    for key in (
        "ANTHROPIC_API_KEY",
        "SEARCH_API_KEY",
        "YOUTUBE_API_KEY",
        "TX2ASSETS_ROOT_DIR",
        "TX2ASSETS_PROJECT_NAME",
        "TX2ASSETS_MAX_ASSETS_PER_SEGMENT",
        "TX2ASSETS_ALLOWED_ASSET_TYPES",
        "TX2ASSETS_MAX_FILE_SIZE_MB",
        "TX2ASSETS_REQUEST_TIMEOUT_S",
    ):
        monkeypatch.delenv(key, raising=False)


def test_defaults_applied_for_empty_yaml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "empty.yaml"
    cfg_file.write_text("", encoding="utf-8")

    cfg = load_config(cfg_file)

    assert cfg.root_dir == (tmp_path / "projects").resolve()
    assert cfg.project_name == "default"
    assert cfg.max_assets_per_segment == 6
    assert cfg.allowed_asset_types == list(AssetType)
    assert cfg.max_file_size_mb == 200
    assert cfg.request_timeout_s == 30
    assert cfg.anthropic_api_key is None
    assert cfg.search_api_key is None
    assert cfg.youtube_api_key is None
    assert cfg.project_dir == cfg.root_dir / "default"
    assert cfg.logs_dir == cfg.root_dir / "default" / "logs"


def test_custom_root_override_wins_over_yaml_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml_root = tmp_path / "from_yaml"
    env_root = tmp_path / "from_env"
    cli_root = tmp_path / "from_cli"

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"root_dir: {yaml_root}\nproject_name: alpha\n", encoding="utf-8")
    monkeypatch.setenv("TX2ASSETS_ROOT_DIR", str(env_root))

    cfg = load_config(cfg_file, root_dir_override=cli_root, project_name_override="beta")

    assert cfg.root_dir == cli_root.resolve()
    assert cfg.project_name == "beta"


def test_missing_config_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.yaml"
    with pytest.raises(ConfigError, match="Config file not found"):
        load_config(missing)


def test_config_path_is_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not a file"):
        load_config(tmp_path)


def test_malformed_yaml_raises(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("root_dir: [unclosed\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="Failed to parse YAML"):
        load_config(bad_yaml)


def test_non_mapping_yaml_raises(tmp_path: Path) -> None:
    list_yaml = tmp_path / "list.yaml"
    list_yaml.write_text("- one\n- two\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="top-level YAML mapping"):
        load_config(list_yaml)


@pytest.mark.parametrize(
    "yaml_content",
    [
        "max_assets_per_segment: not_an_int\n",
        "max_assets_per_segment: 0\n",
        "allowed_asset_types: [image, invalid_type]\n",
        "unknown_setting: 42\n",
        "project_name: 'bad/name'\n",
        "project_name: '   '\n",
    ],
)
def test_wrong_types_or_invalid_values_raise(tmp_path: Path, yaml_content: str) -> None:
    cfg_file = tmp_path / "invalid.yaml"
    cfg_file.write_text(yaml_content, encoding="utf-8")

    with pytest.raises(ConfigError, match="Invalid configuration"):
        load_config(cfg_file)


def test_root_path_with_spaces(tmp_path: Path) -> None:
    spaced_root = tmp_path / "my video projects" / "output folder"
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"root_dir: '{spaced_root}'\n", encoding="utf-8")

    cfg = load_config(cfg_file)

    assert cfg.root_dir == spaced_root.resolve()
    assert "my video projects" in str(cfg.root_dir)


def test_tilde_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "fakehome"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("root_dir: ~/tx2assets_out\n", encoding="utf-8")

    cfg = load_config(cfg_file)

    assert cfg.root_dir == (fake_home / "tx2assets_out").resolve()


@pytest.mark.parametrize(
    "yaml_key",
    [
        "anthropic_api_key",
        "ANTHROPIC_API_KEY",
        "search_api_key",
        "youtube_api_key",
    ],
)
def test_api_keys_never_read_from_yaml(tmp_path: Path, yaml_key: str) -> None:
    cfg_file = tmp_path / "secret.yaml"
    cfg_file.write_text(f"{yaml_key}: secret-value\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="must not be placed in YAML"):
        load_config(cfg_file)


def test_env_and_dotenv_populate_api_keys_and_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ANTHROPIC_API_KEY=from-dotenv-anthropic",
                "SEARCH_API_KEY=from-dotenv-search",
                "TX2ASSETS_ALLOWED_ASSET_TYPES=image,video",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("YOUTUBE_API_KEY", "from-process-env")

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"root_dir: {tmp_path}\n", encoding="utf-8")

    cfg = load_config(cfg_file, env_file=env_file)

    assert cfg.anthropic_api_key == "from-dotenv-anthropic"
    assert cfg.search_api_key == "from-dotenv-search"
    assert cfg.youtube_api_key == "from-process-env"
    assert cfg.allowed_asset_types == [AssetType.IMAGE, AssetType.VIDEO]


def test_invalid_or_unwritable_root_path_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("hello", encoding="utf-8")

    with pytest.raises(ConfigError, match="not a directory"):
        load_config(root_dir_override=regular_file)

    with pytest.raises(ConfigError, match="not a directory"):
        load_config(root_dir_override=regular_file / "nested")

    with pytest.raises(ConfigError, match="non-empty"):
        load_config(root_dir_override="   ")

    def deny_write(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("access denied")

    monkeypatch.setattr("tx2assets.config.tempfile.NamedTemporaryFile", deny_write)
    with pytest.raises(ConfigError, match="not writable"):
        load_config(root_dir_override=tmp_path)
