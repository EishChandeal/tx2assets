# tx2assets

Turn video transcripts into structured asset manifests and per-segment media folders.

> **Status:** Phase 7 complete — all pipeline phases implemented and hardened (`v0.1.0`).

---

## Pipeline Overview

`tx2assets` takes a raw video transcript, splits it into sequential segments (`t_01`, `t_02`, ...), extracts named entities and visual intent with the Google Gemini API, generates targeted search queries, finds and downloads relevant media assets (images, video, audio, and reference articles), and writes a validated `manifest.json` (`schema_version: "1.0"`) alongside per-segment asset directories so a downstream video-assembly agent can assemble the final cut.

## Project Structure

```text
tx2assets/
├── .github/workflows/ci.yml      # GitHub Actions (Python 3.11 & 3.12 lint + offline tests)
├── config/config.example.yaml    # Sample YAML configuration
├── docs/learning/                # Guided walkthroughs (phase-2.md to phase-7.md)
├── fixtures/
│   ├── golden/short.expected.json
│   └── transcripts/              # Sample transcripts (short, medium, long)
├── scripts/
│   ├── eval_extraction.py        # Recall/precision check against golden labels
│   └── check_determinism.py      # 3-run Jaccard entity overlap check
├── src/tx2assets/
│   ├── __init__.py               # Package version
│   ├── schema.py                 # Pydantic v2 manifest models (v1.0) & atomic save/load
│   ├── config.py                 # YAML + .env/environment config loader
│   ├── segmenter.py              # Paragraph & sentence transcript segmenter
│   ├── prompts.py                # System prompt + delimited user prompt builder
│   ├── extract.py                # Segmented batch extraction & manifest writer
│   ├── query_builder.py          # Deterministic entity & visual-intent query builder
│   ├── pipeline.py               # Phase 6 multi-stage orchestrator (preflight, reset, resume)
│   ├── logging_setup.py          # Console + rotating file logger
│   ├── cli.py                    # argparse CLI entrypoint (extract/search/fetch/rank/finalize/all)
│   ├── llm/
│   │   ├── base.py               # LLMClient protocol, extraction schemas, errors
│   │   ├── gemini.py             # Google Gemini client (google-genai) with retries
│   │   └── fake.py               # Deterministic FakeLLMClient for tests
│   ├── search/
│   │   ├── base.py               # SearchProvider protocol & SearchResult models
│   │   ├── cache.py              # Shared query-hash disk cache
│   │   ├── evidence.py           # URL-only per-segment evidence.md writer
│   │   ├── ratelimit.py          # Per-provider rate limiter & quota guard
│   │   ├── runner.py             # Phase 2 search stage runner
│   │   └── providers/            # Tavily, YouTube, Pixabay, Wikimedia, NASA, IA, LoC, fake
│   ├── fetch/
│   │   ├── article.py            # trafilatura Markdown extractor (+ optional Playwright)
│   │   ├── atomic.py             # Filename sanitization & atomic .tmp writes
│   │   ├── classifier.py         # URL + hint download-kind classifier
│   │   ├── image.py              # Streaming httpx image/direct-media downloader
│   │   ├── media.py              # NASA Asset API & isolated yt-dlp downloader
│   │   ├── result.py             # FetchOutcome dataclass
│   │   ├── robots.py             # robots.txt checker & per-domain rate limiter
│   │   ├── runner.py             # Resumable Phase 3 fetch runner & diversity scheduler
│   │   └── validators.py         # Magic-byte sniffing & FailureReason classification
│   ├── rank/
│   │   ├── dedupe.py             # SHA-256 & dual phash/dhash deduplication
│   │   ├── license.py            # 3-tier conservative license normalizer
│   │   ├── runner.py             # Phase 4 rank runner & .rejected/ archiving
│   │   └── scorer.py             # Batched Gemini & heuristic relevance scorers
│   └── finalize/
│       ├── evidence.py           # Full per-segment evidence.md table writer
│       ├── markdown.py           # Safe Markdown cell/link/URL escaping helpers
│       ├── readme.py             # Deterministic project-level README.md writer
│       ├── runner.py             # Phase 5 finalize runner
│       └── validator.py          # Streaming read-only manifest/disk consistency validator
├── tests/                        # Unit, mocked, CLI, fixture, and @pytest.mark.live tests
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

3. **Create a Gemini API key and configure `.env`**

   - Open [Google AI Studio](https://aistudio.google.com/app/apikey) and generate an API key.
   - Copy the templates:

     ```bash
     cp config/config.example.yaml config/config.yaml
     cp .env.example .env
     ```

   - Put your key in `.env`:

     ```dotenv
     GEMINI_API_KEY=your-key-here
     ```

   - **Privacy & billing note:** On the Gemini API **free tier**, prompts and outputs may be used by Google to improve its products—avoid sending sensitive or confidential transcripts on the free tier. Enable Cloud billing in Google AI Studio if you need paid-tier data-handling terms.

4. **Configure YAML settings (Windows path note)**

   - Update `config/config.yaml` with your preferred `root_dir`, `segmentation_mode`, and `llm_model`.
   - **Windows users:** Always use forward slashes in YAML paths (for example `root_dir: D:/video_projects` instead of `"D:\video_projects"`), because backslashes inside double-quoted YAML strings trigger escape-sequence errors.
   - API keys are read **only** from `.env` or environment variables (putting any API key in YAML raises `ConfigError`).

## Configuration

| Setting | Default | Source | Description |
| :--- | :--- | :--- | :--- |
| `root_dir` | `./projects` | YAML / `TX2ASSETS_ROOT_DIR` / `--root` | Primary output directory (supports `~` and spaces) |
| `project_name` | `default` | YAML / `TX2ASSETS_PROJECT_NAME` / `--project` | Project folder name under `root_dir` |
| `segmentation_mode` | `paragraph` | YAML / `TX2ASSETS_SEGMENTATION_MODE` / `--segmentation` | `paragraph` or `sentence` splitting |
| `min_segment_chars` | `20` | YAML / `TX2ASSETS_MIN_SEGMENT_CHARS` | Minimum segment length before merging adjacent fragment |
| `llm_model` | `gemini-3.5-flash-lite` | YAML / `TX2ASSETS_LLM_MODEL` | Gemini model ID (verified 2026-12-03 via `client.models.list()`) |
| `llm_batch_size` | `5` | YAML / `TX2ASSETS_LLM_BATCH_SIZE` | Segments per Gemini API request |
| `llm_max_retries` | `4` | YAML / `TX2ASSETS_LLM_MAX_RETRIES` | Retry attempts for 429 / 5xx / malformed JSON |
| `max_assets_per_segment` | `6` | YAML / `TX2ASSETS_MAX_ASSETS_PER_SEGMENT` | Maximum assets collected per segment (Phase 3+) |
| `allowed_asset_types` | All (`image`, `video`, `audio`, `article`, `other`) | YAML / `TX2ASSETS_ALLOWED_ASSET_TYPES` | Allowed asset media categories |
| `max_file_size_mb` | `200` | YAML / `TX2ASSETS_MAX_FILE_SIZE_MB` | Maximum single download size in MB |
| `request_timeout_s` | `30` | YAML / `TX2ASSETS_REQUEST_TIMEOUT_S` | Network request timeout in seconds |
| `min_queries_per_segment` | `2` | YAML / `TX2ASSETS_MIN_QUERIES_PER_SEGMENT` | Minimum generated search queries per segment |
| `max_queries_per_segment` | `5` | YAML / `TX2ASSETS_MAX_QUERIES_PER_SEGMENT` | Maximum generated search queries per segment |
| `max_results_per_query` | `5` | YAML / `TX2ASSETS_MAX_RESULTS_PER_QUERY` | Max results requested per provider query |
| `enabled_search_providers` | `tavily`, `youtube`, `pixabay`, `wikimedia`, `nasa`, `internet_archive` (`loc` opt-in) | YAML / `TX2ASSETS_ENABLED_SEARCH_PROVIDERS` | Search providers queried in Phase 2 |
| `search_cache_ttl_hours` | `168` | YAML / `TX2ASSETS_SEARCH_CACHE_TTL_HOURS` | Disk cache TTL for search queries |
| `wikimedia_user_agent` | `tx2assets/0.1 (https://github.com/tx2assets/tx2assets)` | YAML / `TX2ASSETS_WIKIMEDIA_USER_AGENT` | Descriptive `User-Agent` for Wikimedia API |
| `youtube_max_queries_per_segment` | `1` | YAML / `TX2ASSETS_YOUTUBE_MAX_QUERIES_PER_SEGMENT` | Max queries per segment sent to YouTube |
| `max_video_duration_s` | `600` | YAML / `TX2ASSETS_MAX_VIDEO_DURATION_S` | Max duration in seconds for downloaded videos |
| `max_downloads_per_segment` | `12` | YAML / `TX2ASSETS_MAX_DOWNLOADS_PER_SEGMENT` | Max successful downloads kept per segment in Phase 3 |
| `domain_min_delay_s` | `1.0` | YAML / `TX2ASSETS_DOMAIN_MIN_DELAY_S` | Minimum delay between requests to the same host |
| `respect_robots_txt` | `true` | YAML / `TX2ASSETS_RESPECT_ROBOTS_TXT` | Respect site `robots.txt` rules before fetching |
| `enable_playwright_fallback` | `false` | YAML / `TX2ASSETS_ENABLE_PLAYWRIGHT_FALLBACK` | Opt-in Playwright render for empty JS-only articles |
| `phash_max_distance` | `6` | YAML / `TX2ASSETS_PHASH_MAX_DISTANCE` | Max 64-bit `phash` distance for near-duplicate images |
| `dhash_max_distance` | `8` | YAML / `TX2ASSETS_DHASH_MAX_DISTANCE` | Max 64-bit `dhash` distance required with `phash` |
| `min_relevance_score` | `0.25` | YAML / `TX2ASSETS_MIN_RELEVANCE_SCORE` | Minimum relevance floor (`0.0–1.0`) to keep an asset |
| `prefer_open_licenses` | `true` | YAML / `TX2ASSETS_PREFER_OPEN_LICENSES` | Tie-breaker bonus for commercial-safe open licenses |
| `max_articles_per_segment` | `2` | YAML / `TX2ASSETS_MAX_ARTICLES_PER_SEGMENT` | Cap on articles inside segment limit when visuals exist |
| `archive_rejected_files` | `true` | YAML / `TX2ASSETS_ARCHIVE_REJECTED_FILES` | Move overflow/low-relevance files to `.rejected/` instead of deleting |
| `GEMINI_API_KEY` | `None` | `.env` / environment only | Required for live extraction (`--dry-run` works without it) |
| `SEARCH_API_KEY` | `None` | `.env` / environment only | Tavily API key (optional; skipped if unset) |
| `YOUTUBE_API_KEY` | `None` | `.env` / environment only | YouTube Data API v3 key (optional; skipped if unset) |
| `PIXABAY_API_KEY` | `None` | `.env` / environment only | Pixabay API key (optional; skipped if unset) |
| `NASA_API_KEY` | `None` | `.env` / environment only | NASA Open API key (optional) |

## Usage

```bash
# Standard Phase 1 extraction (requires GEMINI_API_KEY)
python run.py fixtures/transcripts/short.txt --root ./projects --project demo

# Dry run: segment only, write manifest with empty entities, no API calls or logs/ dir
python run.py fixtures/transcripts/short.txt --root ./projects --project demo --dry-run

# Sentence-level segmentation with a custom Windows forward-slash root
python run.py fixtures/transcripts/medium.txt --root D:/video_projects --project eth --segmentation sentence

# Phase 2 search stage on an existing project manifest (writes search_results.json + URL-only evidence.md)
python run.py --stage search --root ./projects --project demo

# Phase 3 fetch stage (downloads images, videos, and article markdown into {root}/{project}/{t_id}/)
python run.py --stage fetch --root ./projects --project demo

# Phase 4 rank stage (dedupes, normalizes licenses, scores relevance, and caps assets per segment)
python run.py --stage rank --root ./projects --project demo

# Phase 5 finalize stage (writes full evidence.md tables, project README.md, and validates consistency)
python run.py --stage finalize --root ./projects --project demo

# Phase 6 full orchestrated pipeline (single command end-to-end)
python run.py fixtures/transcripts/short.txt --stage all --root ./projects --project demo

# Resume an existing project from fetch through finalize
python run.py --stage all --from-stage fetch --until-stage finalize --root ./projects --project demo
```

| Option | Description |
| :--- | :--- |
| `transcript` | Path to the input transcript text file (positional, required for `--stage extract`) |
| `--root PATH` | Override `root_dir` from configuration |
| `--project NAME` | Override `project_name` from configuration |
| `--config PATH` | Path to YAML configuration file (defaults to `config/config.yaml` if present) |
| `--stage {extract,search,fetch,rank,finalize,all}` | Pipeline stage to execute, or `all` for full orchestration (default: `extract`) |
| `--from-stage {extract,search,fetch,rank,finalize}` | Start stage when running `--stage all` |
| `--until-stage {extract,search,fetch,rank,finalize}` | Stop stage (inclusive) when running `--stage all` |
| `--force` | Allow `--stage all` to reset stale outputs and overwrite an existing populated manifest |
| `--segmentation {paragraph,sentence}` | Override segmentation mode |
| `--no-cache` | Bypass cached search responses during `--stage search` |
| `--retry-failed` | Retry previously unscraped URLs during `--stage fetch` |
| `--no-llm` | Use offline heuristic scoring instead of Gemini during `--stage rank` |
| `--strict` | Treat validation warnings as errors during `--stage finalize` |
| `--verbose`, `-v` | Enable debug-level console logging |
| `--dry-run` | Run planning/query generation without calling external APIs or creating `logs/` |
| `--version` | Show package version and exit |

## Manifest Structure

Phase 1 writes `{root_dir}/{project_name}/manifest.json` (`schema_version: "1.0"`). Non-skipped segments get a POSIX-formatted `asset_location` path (`{root}/{project}/{id}`); no segment folders are created yet.

```json
{
  "schema_version": "1.0",
  "project": "demo",
  "root": "D:/video_projects",
  "segments": [
    {
      "id": "t_01",
      "text": "On January 23, 1960, Jacques Piccard dove off the coast of Guam.",
      "skip": false,
      "entities": {
        "people": ["Jacques Piccard"],
        "places": ["Guam"],
        "dates": ["January 23, 1960"],
        "events": [],
        "organizations": [],
        "concepts": []
      },
      "visual_intent": ["archival photo", "map"],
      "queries": [],
      "asset_location": "D:/video_projects/demo/t_01",
      "assets": [],
      "unscraped": [],
      "rejected": []
    }
  ]
}
```

## Evaluation & Determinism Scripts

With `GEMINI_API_KEY` set in `.env`:

```bash
# Compare extraction on short.txt against fixtures/golden/short.expected.json (target >= 85% recall)
python scripts/eval_extraction.py

# Run extraction 3 times and measure per-segment Jaccard entity overlap (threshold 0.8)
python scripts/check_determinism.py
```

## Development

```bash
ruff check .
ruff format --check .
pytest -m "not live" --cov --cov-report=term-missing

# Optional live API smoke test (requires GEMINI_API_KEY)
pytest -m live
```

## Project Status

- **Phase 0 — Foundation & Setup:** Complete.
- **Phase 1 — Segmentation & Entity Extraction:** Complete (paragraph/sentence segmenter, Gemini structured extraction with retries, `FakeLLMClient`, CLI extraction + `--dry-run`, golden labels, and eval/determinism scripts).
- **Phase 2 — Query Generation & Search:** Complete (deterministic query builder, `SearchProvider` adapters for Tavily, YouTube, Pixabay, Wikimedia, NASA, Internet Archive, and Library of Congress, shared query-hash cache, rate limiter/quota guard, `search_results.json`, URL-only `evidence.md`, and `--stage search`). See [docs/learning/phase-2.md](docs/learning/phase-2.md) for a guided walkthrough.
- **Phase 3 — Fetching & Downloading:** Complete (URL classifier, `robots.txt` + domain throttling, atomic `.tmp` writes, streaming `httpx` image/media validation with magic bytes, isolated `yt-dlp` + NASA Asset API downloader, `trafilatura` Markdown extractor, per-item checkpointing, `unscraped` failure classification, and `--stage fetch`). See [docs/learning/phase-3.md](docs/learning/phase-3.md) for a guided walkthrough.
- **Phase 4 — Ranking, Dedupe & License Tagging:** Complete (SHA-256 + dual `phash`/`dhash` deduplication, 3-tier license normalization, batched Gemini + heuristic relevance scoring, `AssetRole` assignment, visual-first capping, `.rejected/` archiving for idempotent reruns, and `--stage rank`). See [docs/learning/phase-4.md](docs/learning/phase-4.md) for a guided walkthrough.
- **Phase 5 — Final Evidence, Project README & Consistency Validation:** Complete (escaped per-segment `evidence.md` tables with collapsible unfetched search candidates, deterministic project `README.md`, streaming `hashlib.file_digest` read-only validator, `--stage finalize`, and `--strict`). See [docs/learning/phase-5.md](docs/learning/phase-5.md) for a guided walkthrough.
- **Phase 6 — Full Pipeline Orchestration CLI:** Complete (`pipeline.py` orchestrator, upfront preflight checks, single-init provider reuse, overwrite guard + `--force` stale reset, read-only `--dry-run` planning, `KeyboardInterrupt` resume hints, `--stage all`, `--from-stage`, and `--until-stage`). See [docs/learning/phase-6.md](docs/learning/phase-6.md) for a guided walkthrough.
- **Phase 7 — Real-World Hardening:** Complete (clock-time query filtering, watermarked stock-domain blocking, `usa.gov/government-works` public-domain license mapping, tightened scorer prompt, cross-segment SHA-256 duplicate warnings, unified atomic writers, universal Ctrl-C exit `130`, Playwright fallback resilience tests, and `long.txt` `t_100+` scale testing). See [docs/learning/phase-7.md](docs/learning/phase-7.md) for a guided walkthrough.
