"""YAML and environment configuration loader for tx2assets.

Role: Load, merge, and validate runtime settings from YAML, `.env` / process
environment variables, and CLI overrides without allowing secrets in YAML files.
Inputs: Optional YAML config path, `.env` file / env vars, and CLI override args.
Outputs: A validated `AppConfig` instance exposing paths, limits, and API keys.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from tx2assets.schema import AssetType

DEFAULT_CONFIG_PATH = Path("config/config.yaml")
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
DEFAULT_WIKIMEDIA_USER_AGENT = "tx2assets/0.1 (https://github.com/tx2assets/tx2assets)"
DEFAULT_BLOCKED_EXTENSIONS: tuple[str, ...] = (
    ".pdf",
    ".djvu",
    ".zip",
    ".iso",
    ".exe",
    ".tar",
    ".gz",
)
DEFAULT_ALLOWED_IMAGE_EXTENSIONS: tuple[str, ...] = (
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".bmp",
)
KNOWN_SEARCH_PROVIDERS: tuple[str, ...] = (
    "tavily",
    "youtube",
    "pixabay",
    "wikimedia",
    "nasa",
    "internet_archive",
    "loc",
)
# `loc` remains supported in KNOWN_SEARCH_PROVIDERS as opt-in because loc.gov
# currently places an anti-bot challenge in front of automated HTTP clients.
DEFAULT_ENABLED_SEARCH_PROVIDERS: tuple[str, ...] = (
    "tavily",
    "youtube",
    "pixabay",
    "wikimedia",
    "nasa",
    "internet_archive",
)
DEFAULT_PROVIDER_MAX_CALLS: dict[str, int] = {
    "tavily": 150,
    "youtube": 50,
    "pixabay": 200,
    "wikimedia": 200,
    "nasa": 200,
    "internet_archive": 200,
    "loc": 100,
}
API_KEY_ENV_MAP: dict[str, str] = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "search_api_key": "SEARCH_API_KEY",
    "youtube_api_key": "YOUTUBE_API_KEY",
    "pixabay_api_key": "PIXABAY_API_KEY",
    "nasa_api_key": "NASA_API_KEY",
}
ENV_OVERRIDE_FIELDS: tuple[str, ...] = (
    "root_dir",
    "project_name",
    "max_assets_per_segment",
    "allowed_asset_types",
    "max_file_size_mb",
    "request_timeout_s",
    "llm_model",
    "llm_batch_size",
    "llm_max_retries",
    "segmentation_mode",
    "min_segment_chars",
    "min_queries_per_segment",
    "max_queries_per_segment",
    "max_results_per_query",
    "enabled_search_providers",
    "search_cache_ttl_hours",
    "search_cache_dir",
    "wikimedia_user_agent",
    "youtube_max_queries_per_segment",
    "provider_max_calls_per_run",
    "max_video_duration_s",
    "max_downloads_per_segment",
    "domain_min_delay_s",
    "respect_robots_txt",
    "enable_playwright_fallback",
    "blocked_extensions",
    "allowed_image_extensions",
    "phash_max_distance",
    "dhash_max_distance",
    "min_relevance_score",
    "prefer_open_licenses",
    "max_articles_per_segment",
    "archive_rejected_files",
)


class ConfigError(Exception):
    """Raised when configuration loading or validation fails."""


class SegmentationMode(StrEnum):
    """Supported transcript segmentation modes."""

    PARAGRAPH = "paragraph"
    SENTENCE = "sentence"


def redact_secret(text: str, secret: str | None) -> str:
    """Replace any occurrence of a secret token in text with '[REDACTED]'."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def redact_secrets(text: str, secrets: Iterable[str | None]) -> str:
    """Replace every non-empty secret token in text with '[REDACTED]'."""
    redacted = text
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    return redacted


def _normalize_and_validate_root(raw_root: str | Path) -> Path:
    """Expand '~', resolve the path, and verify its nearest ancestor is writable."""
    raw_str = str(raw_root).strip()
    if not raw_str or "\x00" in raw_str:
        raise ConfigError("root_dir must be a non-empty valid filesystem path.")

    try:
        resolved = Path(raw_str).expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(f"Invalid root_dir {raw_root!r}: {exc}") from exc

    if resolved.exists() and not resolved.is_dir():
        raise ConfigError(f"root_dir {resolved} exists but is not a directory.")

    ancestor = resolved
    while not ancestor.exists():
        parent = ancestor.parent
        if parent == ancestor:
            raise ConfigError(f"root_dir {resolved} has no existing parent directory.")
        ancestor = parent

    if not ancestor.is_dir():
        raise ConfigError(f"Cannot create root_dir {resolved}: {ancestor} is not a directory.")

    try:
        with tempfile.NamedTemporaryFile(dir=ancestor, prefix=".tx2assets_write_test_"):
            pass
    except OSError as exc:
        raise ConfigError(f"root_dir {resolved} is not writable: {exc}") from exc

    return resolved


class AppConfig(BaseModel):
    """Validated runtime configuration for tx2assets."""

    model_config = ConfigDict(extra="forbid", validate_default=True)

    root_dir: Path = Field(default_factory=lambda: Path("./projects"))
    project_name: str = "default"
    max_assets_per_segment: int = Field(default=6, ge=1)
    allowed_asset_types: list[AssetType] = Field(default_factory=lambda: list(AssetType))
    max_file_size_mb: int = Field(default=200, ge=1)
    request_timeout_s: int = Field(default=30, ge=1)

    llm_model: str = DEFAULT_LLM_MODEL
    llm_batch_size: int = Field(default=5, ge=1)
    llm_max_retries: int = Field(default=4, ge=0)
    segmentation_mode: SegmentationMode = SegmentationMode.PARAGRAPH
    min_segment_chars: int = Field(default=20, ge=1)

    min_queries_per_segment: int = Field(default=2, ge=1)
    max_queries_per_segment: int = Field(default=5, ge=1)
    max_results_per_query: int = Field(default=5, ge=1)
    enabled_search_providers: list[str] = Field(
        default_factory=lambda: list(DEFAULT_ENABLED_SEARCH_PROVIDERS)
    )
    search_cache_ttl_hours: int = Field(default=168, ge=1)
    search_cache_dir: Path | None = None
    wikimedia_user_agent: str = DEFAULT_WIKIMEDIA_USER_AGENT
    youtube_max_queries_per_segment: int = Field(default=1, ge=1)
    provider_max_calls_per_run: dict[str, int] = Field(
        default_factory=lambda: dict(DEFAULT_PROVIDER_MAX_CALLS)
    )

    max_video_duration_s: int = Field(default=600, ge=1)
    max_downloads_per_segment: int = Field(default=12, ge=1)
    domain_min_delay_s: float = Field(default=1.0, ge=0.0)
    respect_robots_txt: bool = True
    enable_playwright_fallback: bool = False
    blocked_extensions: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_EXTENSIONS))
    allowed_image_extensions: list[str] = Field(
        default_factory=lambda: list(DEFAULT_ALLOWED_IMAGE_EXTENSIONS)
    )

    phash_max_distance: int = Field(default=6, ge=0, le=64)
    dhash_max_distance: int = Field(default=8, ge=0, le=64)
    min_relevance_score: float = Field(default=0.25, ge=0.0, le=1.0)
    prefer_open_licenses: bool = True
    max_articles_per_segment: int = Field(default=2, ge=0)
    archive_rejected_files: bool = True

    anthropic_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    search_api_key: str | None = Field(default=None, repr=False)
    youtube_api_key: str | None = Field(default=None, repr=False)
    pixabay_api_key: str | None = Field(default=None, repr=False)
    nasa_api_key: str | None = Field(default=None, repr=False)

    @field_validator("root_dir", mode="before")
    @classmethod
    def validate_root_dir(cls, value: str | Path) -> Path:
        if not isinstance(value, (str, Path)):
            raise ValueError("root_dir must be a string or Path.")
        return _normalize_and_validate_root(value)

    @field_validator("project_name")
    @classmethod
    def validate_project_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("project_name must not be empty.")
        if any(sep in cleaned for sep in ("/", "\\", "\x00")):
            raise ValueError("project_name must be a single folder name without path separators.")
        return cleaned

    @field_validator("llm_model")
    @classmethod
    def validate_llm_model(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("llm_model must not be empty.")
        return cleaned

    @field_validator("enabled_search_providers")
    @classmethod
    def validate_enabled_search_providers(cls, providers: list[str]) -> list[str]:
        """Normalize provider names, deduplicate, and reject unknown providers."""
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in providers:
            name = raw.strip().lower()
            if name not in KNOWN_SEARCH_PROVIDERS:
                valid = ", ".join(KNOWN_SEARCH_PROVIDERS)
                raise ValueError(f"Unknown search provider {raw!r}; expected one of: {valid}.")
            if name not in seen:
                normalized.append(name)
                seen.add(name)
        return normalized

    @field_validator("search_cache_dir", mode="before")
    @classmethod
    def validate_search_cache_dir(cls, value: str | Path | None) -> Path | None:
        if value is None:
            return None
        raw_str = str(value).strip()
        if not raw_str or "\x00" in raw_str:
            raise ValueError("search_cache_dir must be a valid filesystem path.")
        return Path(raw_str).expanduser().resolve()

    @field_validator("wikimedia_user_agent")
    @classmethod
    def validate_wikimedia_user_agent(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("wikimedia_user_agent must not be empty.")
        return cleaned

    @field_validator("provider_max_calls_per_run")
    @classmethod
    def validate_provider_max_calls(cls, caps: dict[str, int]) -> dict[str, int]:
        """Merge user caps with defaults so overriding one provider preserves others."""
        merged = dict(DEFAULT_PROVIDER_MAX_CALLS)
        for raw_key, limit in caps.items():
            key = raw_key.strip().lower()
            if key not in KNOWN_SEARCH_PROVIDERS:
                valid = ", ".join(KNOWN_SEARCH_PROVIDERS)
                raise ValueError(
                    f"Unknown provider {raw_key!r} in provider_max_calls_per_run; "
                    f"expected one of: {valid}."
                )
            if limit < 0:
                raise ValueError(f"provider_max_calls_per_run[{key!r}] must be >= 0.")
            merged[key] = limit
        return merged

    @field_validator("blocked_extensions", "allowed_image_extensions")
    @classmethod
    def validate_extensions(cls, exts: list[str]) -> list[str]:
        """Normalize file extensions to lowercase with a leading dot."""
        normalized: list[str] = []
        seen: set[str] = set()
        for raw in exts:
            cleaned = raw.strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            if cleaned not in seen:
                normalized.append(cleaned)
                seen.add(cleaned)
        return normalized

    @model_validator(mode="after")
    def validate_query_bounds(self) -> AppConfig:
        if self.min_queries_per_segment > self.max_queries_per_segment:
            raise ValueError("min_queries_per_segment must be <= max_queries_per_segment.")
        return self

    @property
    def project_dir(self) -> Path:
        """Directory holding the active project's manifest and segment folders."""
        return self.root_dir / self.project_name

    @property
    def logs_dir(self) -> Path:
        """Directory holding rotating log files for the active project."""
        return self.project_dir / "logs"

    @property
    def search_results_path(self) -> Path:
        """Durable project-level file holding Phase 2 candidate results."""
        return self.project_dir / "search_results.json"

    @property
    def rejected_dir(self) -> Path:
        """Directory holding archived Phase 4 rejected files outside segment folders."""
        return self.project_dir / ".rejected"

    @property
    def readme_path(self) -> Path:
        """Project-level summary README written by Phase 5."""
        return self.project_dir / "README.md"

    @property
    def resolved_search_cache_dir(self) -> Path:
        """Directory holding shared query-hash search cache entries."""
        if self.search_cache_dir is not None:
            return self.search_cache_dir
        return self.root_dir / ".cache" / "search"

    def all_secrets(self) -> tuple[str, ...]:
        """Return all configured non-empty API keys for log/error redaction."""
        keys = (
            self.anthropic_api_key,
            self.gemini_api_key,
            self.search_api_key,
            self.youtube_api_key,
            self.pixabay_api_key,
            self.nasa_api_key,
        )
        return tuple(k.strip() for k in keys if k and k.strip())

    def require_gemini_api_key(self) -> str:
        """Return GEMINI_API_KEY or raise a clear ConfigError when missing."""
        if not self.gemini_api_key or not self.gemini_api_key.strip():
            raise ConfigError(
                "GEMINI_API_KEY is required for live extraction. "
                "Set GEMINI_API_KEY in your .env file or environment, or use --dry-run."
            )
        return self.gemini_api_key.strip()


def _read_yaml_mapping(config_path: Path) -> dict[str, Any]:
    """Read and parse a YAML file into a top-level dictionary."""
    if not config_path.exists():
        raise ConfigError(f"Config file not found: {config_path}")
    if not config_path.is_file():
        raise ConfigError(f"Config path is not a file: {config_path}")

    try:
        raw_text = config_path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Failed to parse YAML config {config_path}: {exc}") from exc

    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise ConfigError(f"Config file {config_path} must contain a top-level YAML mapping.")

    forbidden_keys = {k for k in parsed if str(k).lower() in API_KEY_ENV_MAP}
    if forbidden_keys:
        joined = ", ".join(sorted(str(k) for k in forbidden_keys))
        raise ConfigError(
            f"API keys ({joined}) must not be placed in YAML; set them via environment variables."
        )
    return parsed


def _apply_env_overlays(data: dict[str, Any]) -> dict[str, Any]:
    """Overlay TX2ASSETS_* config fields and API keys from process environment."""
    merged = dict(data)
    for field_name in ENV_OVERRIDE_FIELDS:
        env_name = f"TX2ASSETS_{field_name.upper()}"
        env_val = os.environ.get(env_name)
        if env_val is None:
            continue
        if field_name in (
            "allowed_asset_types",
            "enabled_search_providers",
            "blocked_extensions",
            "allowed_image_extensions",
        ):
            merged[field_name] = [item.strip() for item in env_val.split(",") if item.strip()]
        elif field_name == "provider_max_calls_per_run":
            try:
                parsed_caps = json.loads(env_val)
            except json.JSONDecodeError as exc:
                raise ConfigError(
                    f"{env_name} must be a JSON object mapping provider names to integers."
                ) from exc
            if not isinstance(parsed_caps, dict):
                raise ConfigError(f"{env_name} must be a JSON object.")
            merged[field_name] = parsed_caps
        else:
            merged[field_name] = env_val

    for field_name, env_name in API_KEY_ENV_MAP.items():
        env_val = os.environ.get(env_name)
        merged[field_name] = env_val if env_val else None

    return merged


def load_config(
    config_path: str | Path | None = None,
    *,
    root_dir_override: str | Path | None = None,
    project_name_override: str | None = None,
    segmentation_mode_override: str | SegmentationMode | None = None,
    env_file: str | Path | None = None,
) -> AppConfig:
    """Load configuration from YAML, .env/environment variables, and CLI overrides."""
    if env_file is not None:
        load_dotenv(dotenv_path=Path(env_file), override=False)
    else:
        load_dotenv(override=False)

    yaml_data: dict[str, Any] = {}
    if config_path is not None:
        yaml_data = _read_yaml_mapping(Path(config_path))
    elif DEFAULT_CONFIG_PATH.is_file():
        yaml_data = _read_yaml_mapping(DEFAULT_CONFIG_PATH)

    merged = _apply_env_overlays(yaml_data)

    if root_dir_override is not None:
        merged["root_dir"] = root_dir_override
    if project_name_override is not None:
        merged["project_name"] = project_name_override
    if segmentation_mode_override is not None:
        merged["segmentation_mode"] = segmentation_mode_override

    try:
        return AppConfig.model_validate(merged)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration: {exc}") from exc
