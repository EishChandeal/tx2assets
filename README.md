# tx2assets

Turn video transcripts into structured asset manifests and per-segment media folders.

> **Status:** Phase 0 (Foundation & Setup) complete (`v0.1.0-phase0`). Phases 1–7 pending.

---

## Pipeline Overview

`tx2assets` takes a raw video transcript, splits it into sequential segments (`t_01`, `t_02`, ...), extracts named entities and visual intent with an LLM, generates targeted search queries, finds and downloads relevant media assets (images, video, audio, and reference articles), and writes a validated `manifest.json` (`schema_version: "1.0"`) alongside per-segment asset directories so a downstream video-assembly agent can assemble the final cut.

## Project Structure

```text
tx2assets/
├── .github/workflows/ci.yml      # GitHub Actions (Python 3.11 & 3.12 lint + tests)
├── config/config.example.yaml    # Sample YAML configuration
├── fixtures/transcripts/         # Sample transcripts (short, medium, long)
├── src/tx2assets/
│   ├── __init__.py               # Package version
│   ├── schema.py                 # Pydantic v2 manifest models (v1.0) & atomic save/load
│   ├── config.py                 # YAML + .env/environment config loader
│   ├── logging_setup.py          # Console + rotating file logger
│   └── cli.py                    # argparse CLI entrypoint
├── tests/                        # Unit, round-trip, CLI, and fixture tests
├── run.py                        # Thin wrapper calling tx2assets.cli.main
├── .env.example                  # Sample environment variables (API keys)
└── pyproject.toml                # Project metadata, dependencies, ruff & pytest config
```

## Setup

Requires **Python 3.11+**.

1. **Create and activate a virtual environment**

   ```bash
   # Linux / macOS
   python -m venv .venv
   source .venv/bin/activate
   ```

   ```powershell
   # Windows (PowerShell)
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

2. **Install the package with development dependencies**

   ```bash
   pip install -e ".[dev]"
   ```

3. **Copy the configuration and environment templates**

   ```bash
   cp config/config.example.yaml config/config.yaml
   cp .env.example .env
   ```

   Update `config/config.yaml` with your output `root_dir` and limits, and place API keys in `.env` when later pipeline stages require them.

## Configuration

| Setting | Default | Source | Description |
| :--- | :--- | :--- | :--- |
| `root_dir` | `./projects` | YAML / `TX2ASSETS_ROOT_DIR` / `--root` | Primary output directory (supports `~` and spaces) |
| `project_name` | `default` | YAML / `TX2ASSETS_PROJECT_NAME` / `--project` | Project folder name under `root_dir` |
| `max_assets_per_segment` | `6` | YAML / `TX2ASSETS_MAX_ASSETS_PER_SEGMENT` | Maximum assets collected per segment |
| `allowed_asset_types` | All (`image`, `video`, `audio`, `article`, `other`) | YAML / `TX2ASSETS_ALLOWED_ASSET_TYPES` | Allowed asset media categories |
| `max_file_size_mb` | `200` | YAML / `TX2ASSETS_MAX_FILE_SIZE_MB` | Maximum single download size in MB |
| `request_timeout_s` | `30` | YAML / `TX2ASSETS_REQUEST_TIMEOUT_S` | Network request timeout in seconds |
| `ANTHROPIC_API_KEY`, `SEARCH_API_KEY`, `YOUTUBE_API_KEY` | `None` | `.env` / environment only | API keys (rejected if placed in YAML) |

## Usage

```bash
python run.py fixtures/transcripts/short.txt --root ./projects --project demo
```

| Option | Description |
| :--- | :--- |
| `transcript` | Path to the input transcript text file (positional, required) |
| `--root PATH` | Override `root_dir` from configuration |
| `--project NAME` | Override `project_name` from configuration |
| `--config PATH` | Path to YAML configuration file (defaults to `config/config.yaml` if present) |
| `--verbose`, `-v` | Enable debug-level console logging |
| `--dry-run` | Validate configuration and transcript path without creating log/output directories |
| `--version` | Show package version and exit |

## Development

```bash
ruff check .
ruff format --check .
pytest --cov --cov-report=term-missing
```

## Project Status

- **Phase 0 — Foundation & Setup:** Complete (packaging, v1.0 manifest schema with atomic save/load, YAML + `.env` config loader, rotating file + console logging, CLI skeleton, sample transcript fixtures, test suite, and GitHub Actions CI).
- **Phases 1–7:** Pending (transcript segmentation, entity extraction, query generation, search, downloading, ranking, and assembly handoff).
