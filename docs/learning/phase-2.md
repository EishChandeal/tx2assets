# Phase 2 Learning Guide: Query Generation and Search

This guide explains how Phase 2 turns the entities and visual ideas extracted in Phase 1 into search queries, calls multiple web and archival APIs safely, caches results, and saves URLs for Phase 3 to download.

---

## 1. Data-Flow Diagram

```mermaid
flowchart TD
    M1["manifest.json (from Phase 1)"] --> R["search/runner.py (run_search)"]
    C["config.py (AppConfig + .env keys)"] --> R
    R -->|"skip == false"| QB["query_builder.py (2-5 queries)"]
    QB -->|"writes Segment.queries"| M2["manifest.json (updated)"]
    R -->|"YouTube gating + quota check"| YT["providers/youtube.py"]
    R -->|"check shared cache first"| CACHE["search/cache.py ({root}/.cache/search)"]
    CACHE -->|"cache miss"| RL["search/ratelimit.py (RateLimiter + QuotaTracker)"]
    RL --> P["providers/* (Tavily, Pixabay, Wikimedia, NASA, IA, LoC, YouTube)"]
    P -->|"SearchResult list"| CACHE
    P -->|"filter allowed_asset_types + dedupe URLs"| SR["{project}/search_results.json"]
    P -->|"URLs only"| EV["{project}/{t_id}/evidence.md"]
```

---

## 2. File-by-File Walkthrough

* **[config.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/config.py)** — Adds Phase 2 configuration fields (`min_queries_per_segment`, `max_queries_per_segment`, `max_results_per_query`, `enabled_search_providers`, `search_cache_ttl_hours`, `wikimedia_user_agent`, `youtube_max_queries_per_segment`, and `provider_max_calls_per_run`) plus `PIXABAY_API_KEY` and `NASA_API_KEY` from `.env` or environment variables. It also provides `resolved_search_cache_dir`, `search_results_path`, and `redact_secrets()` so API keys in URLs never leak into logs.

* **[query_builder.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/query_builder.py)** — Deterministically converts each non-skipped segment's `entities` and `visual_intent` into 2–5 clean search strings without making any extra LLM calls. It pairs people/events/concepts with places and dates, keeps self-contained `visual_intent` phrases like `"map of Guam"` from repeating `"Guam"`, and removes near-duplicate queries using token overlap checks.

* **[search/base.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/base.py)** — Defines the shared contract for every search backend: the `SearchResult` Pydantic model (`url`, `title`, `snippet`, `source_type`, `thumbnail`, `provider`, `query`, `license_hint`), typed error classes (`SearchAuthError`, `SearchRateLimitError`, `SearchQuotaExceededError`), the `SearchProvider` protocol, and `normalize_url_for_dedupe()` which strips tracking parameters while preserving real identifiers like YouTube's `?v=...`.

* **[search/cache.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/cache.py)** — Implements `SearchCache`, a disk-backed JSON cache keyed by the SHA-256 hash of `(provider, normalized_query, max_results)`. Because it lives under `{root_dir}/.cache/search/` by default, multiple projects under the same root share cached responses, reruns make zero network calls, and atomic temp-file writes prevent half-written JSON files if interrupted.

* **[search/ratelimit.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/ratelimit.py)** — Protects upstream APIs and your daily quotas through three helpers: `RateLimiter` enforces a minimum delay between calls to the same provider, `QuotaTracker` stops a provider once it reaches its per-run call cap, and `request_with_backoff()` retries `429` (respecting `Retry-After`) and `5xx`/timeout errors while immediately raising `SearchAuthError` on `401`/`403`.

* **[search/providers/_http.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/_http.py)** — Shared `BaseHTTPProvider` class used by all seven real HTTP adapters so each adapter doesn't duplicate `httpx.Client` setup, backoff retries, secret redaction, or JSON error handling.

* **[search/providers/tavily.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/tavily.py)** — Calls the Tavily Search REST API using `SEARCH_API_KEY` in the `Authorization: Bearer` header (never in the URL) and normalizes returned web pages into `article` results and returned image links into `image` results.

* **[search/providers/youtube.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/youtube.py)** — Queries YouTube Data API v3 (`search.list`) for embeddable videos using `YOUTUBE_API_KEY`, unescapes HTML entities in titles/descriptions, and produces canonical `https://www.youtube.com/watch?v=...` `video` candidates.

* **[search/providers/pixabay.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/pixabay.py)** — Queries both Pixabay's photo and video endpoints with `PIXABAY_API_KEY`, interleaving photos and B-roll clips and tagging every item with `license_hint="pixabay"`.

* **[search/providers/wikimedia.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/wikimedia.py)** — Queries Wikimedia Commons' `File:` namespace (`gsrnamespace=6`) using the configured `User-Agent` header (required to avoid 403 blocks), strips HTML from descriptions, and extracts `LicenseShortName` into `license_hint`.

* **[search/providers/nasa.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/nasa.py)** — Queries NASA's Image and Video Library (`images-api.nasa.gov/search`) for space/earth photos, videos, and audio, returning direct preview URLs for images and NASA details URLs for video/audio tagged with `license_hint="public_domain_nasa"`.

* **[search/providers/internet_archive.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/internet_archive.py)** — Queries `archive.org/advancedsearch.php`, maps Archive.org's `mediatype` (`movies`, `image`, `audio`, `texts`) to `AssetType`, and passes through `licenseurl` only when present so unknown items stay `"unknown"` in Phase 4.

* **[search/providers/loc.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/loc.py)** — Queries the Library of Congress JSON search API (`loc.gov/search/?fo=json`) with a conservative default delay (3.0s between requests) and maps `rights` metadata to `license_hint` only when `"no known restrictions"` is explicitly stated.

* **[search/providers/fake.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/fake.py)** & **[search/providers/__init__.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/providers/__init__.py)** — `FakeSearchProvider` supplies deterministic responses or scripted errors for offline tests, and `build_providers()` constructs enabled providers from `AppConfig` while gracefully skipping keyed providers whose API keys are missing.

* **[search/evidence.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/evidence.py)** — Creates `{asset_location}/` directories only for `skip: false` segments and atomically writes URL-only `evidence.md` files (Phase 5 will later replace these with full asset and unscraped tables).

* **[search/runner.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/runner.py)** — Orchestrates the entire Phase 2 run: loads `manifest.json`, generates queries, prioritizes YouTube queries for video-heavy segments, checks cache/quotas, isolates failing providers, saves candidate metadata to `{project_dir}/search_results.json`, writes `evidence.md`, and saves the updated `manifest.json`.

* **[cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py)** — Extends `--stage` to accept `search`, makes `transcript` optional when running `--stage search` against an existing project manifest, adds `--no-cache`, and prints a search summary (including estimated calls during `--dry-run`).

---

## 3. Glossary of New Terms

* **Adapter / Provider Interface (`SearchProvider`):** A common Python `Protocol` (shape of methods/attributes) that lets `runner.py` treat Tavily, YouTube, Pixabay, NASA, and others identically even though each external API uses different URLs and JSON fields.
* **Normalized Schema (`SearchResult`):** One consistent data model all provider responses are converted into before caching or saving.
* **Contract Test:** An offline test using saved sample JSON payloads (`tests/fixtures/http/*.json`) and `httpx.MockTransport` to verify our adapters parse real API formats correctly without needing internet access.
* **Query-Hash Cache:** Storing results under a deterministic SHA-256 hash of the query + provider + limit so identical queries reuse saved results instead of spending API credits.
* **Rate Limiting vs. Quota Tracking:** Rate limiting spaces requests out over time (e.g., waiting 3 seconds between Library of Congress requests), while quota tracking counts total calls in a run and stops before exceeding a daily/monthly limit (e.g., YouTube's 100/day search cap).
* **Sidecar File (`search_results.json`):** A companion JSON file stored next to `manifest.json` (`v1.0`) so Phase 2 can pass rich candidate metadata (`title`, `snippet`, `thumbnail`, `license_hint`) to Phases 3–4 without breaking the frozen manifest schema.
* **URL Canonicalization (`normalize_url_for_dedupe`):** Cleaning cosmetic differences (uppercase hostnames, `#fragments`, `utm_source=...` tracking tags) so duplicate URLs collapse into one entry.

---

## 4. What Could Go Wrong (and How the Code Handles It)

1. **YouTube's 100 searches/day cap runs out mid-transcript:** Sending 5 queries for every segment of a 30-segment video would burn 150 calls immediately. The runner restricts YouTube to `youtube_max_queries_per_segment` (`1`) and sorts segments by `visual_intent` video keywords first so the highest-value segments get video results before the cap (`50`) is reached.
2. **One API key expires or a site goes down:** If Tavily returns `401` or Library of Congress returns `500`, `runner.py` catches `SearchAuthError` (disabling only that provider for the rest of the run) or `SearchError`, logs the redacted error, and lets all other providers finish.
3. **API keys leak into logs or error tracebacks:** Providers like YouTube (`?key=...`) and Pixabay (`?key=...`) put API keys inside URL query strings. `request_with_backoff()` and `runner.py` run `redact_secrets()` across error strings before logging or raising.
4. **Deleting `.cache/` wipes out candidate metadata:** Because `search_results.json` lives at `{project_dir}/search_results.json` instead of inside `.cache/`, clearing `.cache/` only forces fresh searches next time without breaking Phases 3 or 4 on an already-searched project.
5. **Wikimedia blocks requests with `403`:** Generic `python-httpx` User-Agent headers get rejected by Wikimedia. `WikimediaSearchProvider` sends `config.wikimedia_user_agent` explicitly on every request.

---

## 5. Five Questions You Should Be Able to Answer After Reading the Code

1. Why are candidate `SearchResult` items stored in `{project_dir}/search_results.json` instead of directly inside `manifest.json`?
2. How does `query_builder.py` avoid generating awkward queries like `"Guam map of Guam"` when `visual_intent` already mentions an entity?
3. If `SearchCache` stores **unfiltered** provider results, where does `allowed_asset_types` filtering happen—and why is doing it after cache lookup better?
4. When running on a 90-segment transcript with a `youtube` cap of `50`, how does `_select_youtube_queries()` decide which segments get YouTube searches?
5. What happens in `runner.py` if one provider raises `SearchAuthError` versus a transient `SearchError`?
