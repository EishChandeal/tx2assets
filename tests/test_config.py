"""Tests for tx2assets.config."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from tx2assets.config import (
    DEFAULT_ENABLED_SEARCH_PROVIDERS,
    DEFAULT_WIKIMEDIA_USER_AGENT,
    ConfigError,
    SegmentationMode,
    load_config,
    redact_secret,
    redact_secrets,
)
from tx2assets.schema import AssetType


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate tests from ambient API keys or TX2ASSETS_* env vars."""
    keys = (
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "SEARCH_API_KEY",
        "YOUTUBE_API_KEY",
        "PIXABAY_API_KEY",
        "NASA_API_KEY",
        "TX2ASSETS_ROOT_DIR",
        "TX2ASSETS_PROJECT_NAME",
        "TX2ASSETS_MAX_ASSETS_PER_SEGMENT",
        "TX2ASSETS_ALLOWED_ASSET_TYPES",
        "TX2ASSETS_MAX_FILE_SIZE_MB",
        "TX2ASSETS_REQUEST_TIMEOUT_S",
        "TX2ASSETS_LLM_MODEL",
        "TX2ASSETS_LLM_BATCH_SIZE",
        "TX2ASSETS_LLM_MAX_RETRIES",
        "TX2ASSETS_SEGMENTATION_MODE",
        "TX2ASSETS_MIN_SEGMENT_CHARS",
        "TX2ASSETS_MIN_QUERIES_PER_SEGMENT",
        "TX2ASSETS_MAX_QUERIES_PER_SEGMENT",
        "TX2ASSETS_MAX_RESULTS_PER_QUERY",
        "TX2ASSETS_ENABLED_SEARCH_PROVIDERS",
        "TX2ASSETS_SEARCH_CACHE_TTL_HOURS",
        "TX2ASSETS_SEARCH_CACHE_DIR",
        "TX2ASSETS_WIKIMEDIA_USER_AGENT",
        "TX2ASSETS_YOUTUBE_MAX_QUERIES_PER_SEGMENT",
        "TX2ASSETS_PROVIDER_MAX_CALLS_PER_RUN",
        "TX2ASSETS_MAX_VIDEO_DURATION_S",
        "TX2ASSETS_MAX_DOWNLOADS_PER_SEGMENT",
        "TX2ASSETS_DOMAIN_MIN_DELAY_S",
        "TX2ASSETS_RESPECT_ROBOTS_TXT",
        "TX2ASSETS_ENABLE_PLAYWRIGHT_FALLBACK",
        "TX2ASSETS_BLOCKED_EXTENSIONS",
        "TX2ASSETS_ALLOWED_IMAGE_EXTENSIONS",
        "TX2ASSETS_PHASH_MAX_DISTANCE",
        "TX2ASSETS_DHASH_MAX_DISTANCE",
        "TX2ASSETS_MIN_RELEVANCE_SCORE",
        "TX2ASSETS_PREFER_OPEN_LICENSES",
        "TX2ASSETS_MAX_ARTICLES_PER_SEGMENT",
        "TX2ASSETS_ARCHIVE_REJECTED_FILES",
    )
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    yield
    for key in keys:
        os.environ.pop(key, None)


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
    assert cfg.llm_model == "gemini-3.5-flash-lite"
    assert cfg.llm_batch_size == 5
    assert cfg.llm_max_retries == 4
    assert cfg.segmentation_mode == SegmentationMode.PARAGRAPH
    assert cfg.min_segment_chars == 20
    assert cfg.anthropic_api_key is None
    assert cfg.gemini_api_key is None
    assert cfg.search_api_key is None
    assert cfg.youtube_api_key is None
    assert cfg.pixabay_api_key is None
    assert cfg.nasa_api_key is None
    assert cfg.min_queries_per_segment == 2
    assert cfg.max_queries_per_segment == 5
    assert cfg.max_results_per_query == 5
    assert cfg.enabled_search_providers == list(DEFAULT_ENABLED_SEARCH_PROVIDERS)
    assert cfg.search_cache_ttl_hours == 168
    assert cfg.wikimedia_user_agent == DEFAULT_WIKIMEDIA_USER_AGENT
    assert cfg.youtube_max_queries_per_segment == 1
    assert cfg.max_video_duration_s == 600
    assert cfg.max_downloads_per_segment == 12
    assert cfg.domain_min_delay_s == 1.0
    assert cfg.respect_robots_txt is True
    assert cfg.enable_playwright_fallback is False
    assert ".pdf" in cfg.blocked_extensions
    assert ".jpg" in cfg.allowed_image_extensions
    assert cfg.phash_max_distance == 6
    assert cfg.dhash_max_distance == 8
    assert cfg.min_relevance_score == 0.25
    assert cfg.prefer_open_licenses is True
    assert cfg.max_articles_per_segment == 2
    assert cfg.archive_rejected_files is True
    assert cfg.rejected_dir == cfg.project_dir / ".rejected"
    assert cfg.project_dir == cfg.root_dir / "default"
    assert cfg.logs_dir == cfg.root_dir / "default" / "logs"
    assert cfg.search_results_path == cfg.root_dir / "default" / "search_results.json"
    assert cfg.resolved_search_cache_dir == cfg.root_dir / ".cache" / "search"


def test_custom_root_override_wins_over_yaml_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml_root = tmp_path / "from_yaml"
    env_root = tmp_path / "from_env"
    cli_root = tmp_path / "from_cli"

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        f"root_dir: '{yaml_root}'\nproject_name: alpha\nsegmentation_mode: paragraph\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TX2ASSETS_ROOT_DIR", str(env_root))
    monkeypatch.setenv("TX2ASSETS_SEGMENTATION_MODE", "paragraph")

    cfg = load_config(
        cfg_file,
        root_dir_override=cli_root,
        project_name_override="beta",
        segmentation_mode_override="sentence",
    )

    assert cfg.root_dir == cli_root.resolve()
    assert cfg.project_name == "beta"
    assert cfg.segmentation_mode == SegmentationMode.SENTENCE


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
        "llm_model: '   '\n",
        "llm_batch_size: 0\n",
        "llm_max_retries: -1\n",
        "segmentation_mode: word\n",
        "min_segment_chars: 0\n",
        "min_queries_per_segment: 6\nmax_queries_per_segment: 3\n",
        "enabled_search_providers: [tavily, bogus_provider]\n",
        "wikimedia_user_agent: '   '\n",
        "provider_max_calls_per_run: {youtube: -1}\n",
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
        "gemini_api_key",
        "GEMINI_API_KEY",
        "search_api_key",
        "youtube_api_key",
        "pixabay_api_key",
        "nasa_api_key",
    ],
)
def test_api_keys_never_read_from_yaml(tmp_path: Path, yaml_key: str) -> None:
    cfg_file = tmp_path / "secret.yaml"
    cfg_file.write_text(f"{yaml_key}: secret-value\n", encoding="utf-8")

    with pytest.raises(ConfigError, match="must not be placed in YAML"):
        load_config(cfg_file)


def test_env_and_dotenv_populate_api_keys_and_llm_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "ANTHROPIC_API_KEY=from-dotenv-anthropic",
                "GEMINI_API_KEY=fake-gemini-key-123",
                "SEARCH_API_KEY=from-dotenv-search",
                "TX2ASSETS_ALLOWED_ASSET_TYPES=image,video",
                "TX2ASSETS_LLM_MODEL=gemini-3.8-flash",
                "TX2ASSETS_LLM_BATCH_SIZE=8",
                "TX2ASSETS_LLM_MAX_RETRIES=2",
                "TX2ASSETS_SEGMENTATION_MODE=sentence",
                "TX2ASSETS_MIN_SEGMENT_CHARS=35",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("YOUTUBE_API_KEY", "from-process-env")

    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"root_dir: '{tmp_path}'\n", encoding="utf-8")

    cfg = load_config(cfg_file, env_file=env_file)

    assert cfg.anthropic_api_key == "from-dotenv-anthropic"
    assert cfg.gemini_api_key == "fake-gemini-key-123"
    assert cfg.search_api_key == "from-dotenv-search"
    assert cfg.youtube_api_key == "from-process-env"
    assert cfg.allowed_asset_types == [AssetType.IMAGE, AssetType.VIDEO]
    assert cfg.llm_model == "gemini-3.8-flash"
    assert cfg.llm_batch_size == 8
    assert cfg.llm_max_retries == 2
    assert cfg.segmentation_mode == SegmentationMode.SENTENCE
    assert cfg.min_segment_chars == 35
    assert "fake-gemini-key-123" not in repr(cfg)


def test_require_gemini_api_key_only_errors_when_requested(tmp_path: Path) -> None:
    cfg = load_config(root_dir_override=tmp_path)
    assert cfg.gemini_api_key is None

    with pytest.raises(ConfigError, match="GEMINI_API_KEY is required"):
        cfg.require_gemini_api_key()

    cfg_with_key = cfg.model_copy(update={"gemini_api_key": "fake-key-value"})
    assert cfg_with_key.require_gemini_api_key() == "fake-key-value"


def test_redact_secret_masks_tokens() -> None:
    assert redact_secret("Error with secret-123 in payload", "secret-123") == (
        "Error with [REDACTED] in payload"
    )
    assert redact_secret("No secret here", None) == "No secret here"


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


def test_search_env_overrides_and_partial_provider_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PIXABAY_API_KEY", "pix-secret-1")
    monkeypatch.setenv("NASA_API_KEY", "nasa-secret-2")
    monkeypatch.setenv("TX2ASSETS_ENABLED_SEARCH_PROVIDERS", "tavily, wikimedia")
    monkeypatch.setenv("TX2ASSETS_PROVIDER_MAX_CALLS_PER_RUN", '{"youtube": 25}')
    monkeypatch.setenv("TX2ASSETS_WIKIMEDIA_USER_AGENT", "tx2assets/0.1 (me@example.org)")
    monkeypatch.setenv("TX2ASSETS_MAX_VIDEO_DURATION_S", "300")
    monkeypatch.setenv("TX2ASSETS_BLOCKED_EXTENSIONS", "pdf, djvu")

    cfg = load_config(root_dir_override=tmp_path)

    assert cfg.pixabay_api_key == "pix-secret-1"
    assert cfg.nasa_api_key == "nasa-secret-2"
    assert cfg.enabled_search_providers == ["tavily", "wikimedia"]
    assert cfg.provider_max_calls_per_run["youtube"] == 25
    assert cfg.provider_max_calls_per_run["tavily"] == 150
    assert cfg.wikimedia_user_agent == "tx2assets/0.1 (me@example.org)"
    assert cfg.max_video_duration_s == 300
    assert cfg.blocked_extensions == [".pdf", ".djvu"]
    assert (
        redact_secrets(
            "GET ?key=pix-secret-1&api_key=nasa-secret-2",
            cfg.all_secrets(),
        )
        == "GET ?key=[REDACTED]&api_key=[REDACTED]"
    )
