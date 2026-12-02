# tx2assets

Turn video transcripts into structured asset manifests and per-segment media folders.

## Pipeline Overview

`tx2assets` takes a raw video transcript, splits it into sequential segments (`t_01`, `t_02`, ...), extracts named entities and visual intent with an LLM, generates targeted search queries, finds and downloads relevant media assets (images, video, audio, and reference articles), and writes a validated `manifest.json` alongside per-segment asset directories so a downstream video-assembly agent can build the final cut.

## Setup

Requires Python 3.11 or newer.

1. Create and activate a virtual environment:

   ```bash
   # Linux / macOS
   python -m venv .venv
   source .venv/bin/activate

   # Windows (PowerShell)
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   ```

2. Install the package with development dependencies:

   ```bash
   pip install -e ".[dev]"
   ```

3. Copy the example configuration and environment templates:

   ```bash
   cp config/config.example.yaml config/config.yaml
   cp .env.example .env
   ```

   Edit `config/config.yaml` to set your preferred `root_dir` and limits, and add API keys to `.env` when later pipeline stages require them. API keys are read exclusively from environment variables (never from YAML).

## Usage

```bash
python run.py fixtures/transcripts/short.txt --root ./projects --project demo
```

Useful options:

- `--root PATH`: Override the configured `root_dir` output location.
- `--project NAME`: Override the configured `project_name`.
- `--config PATH`: Path to a YAML configuration file (defaults to `config/config.yaml` if present).
- `--verbose` / `-v`: Enable debug-level console logging.
- `--dry-run`: Validate configuration and transcript path without creating log/output directories.
- `--version`: Show the installed version.

## Running Tests and Linting

```bash
ruff check .
ruff format --check .
pytest --cov --cov-report=term-missing
```

## Project Status

- **Phase 0 (Foundation & Setup):** Complete — repository scaffolding, v1.0 manifest Pydantic schema, YAML/env configuration loader, rotating file + console logging, CLI entrypoint, transcript fixtures, and CI workflow.
- **Phases 1–7:** Pending — transcript segmentation, entity/query extraction, asset search, downloading, ranking, and assembly handoff are not implemented yet.
