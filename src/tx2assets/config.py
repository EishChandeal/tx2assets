"""YAML and environment configuration loader for tx2assets."""

from __future__ import annotations

import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from tx2assets.schema import AssetType

DEFAULT_CONFIG_PATH = Path("config/config.yaml")
DEFAULT_LLM_MODEL = "gemini-3.5-flash-lite"
API_KEY_ENV_MAP: dict[str, str] = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "search_api_key": "SEARCH_API_KEY",
    "youtube_api_key": "YOUTUBE_API_KEY",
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

    anthropic_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    search_api_key: str | None = Field(default=None, repr=False)
    youtube_api_key: str | None = Field(default=None, repr=False)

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

    @property
    def project_dir(self) -> Path:
        """Directory holding the active project's manifest and segment folders."""
        return self.root_dir / self.project_name

    @property
    def logs_dir(self) -> Path:
        """Directory holding rotating log files for the active project."""
        return self.project_dir / "logs"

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
        if field_name == "allowed_asset_types":
            merged[field_name] = [item.strip() for item in env_val.split(",") if item.strip()]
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
