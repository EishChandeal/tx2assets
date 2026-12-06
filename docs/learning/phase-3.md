# Phase 3 Learning Guide: Fetching and Downloading

This guide explains how Phase 3 takes the candidate URLs collected in Phase 2 (`search_results.json`), downloads valid images, videos, audio, and readable articles into `{root}/{project}/{t_id}/`, validates file integrity, and records every failure safely in `manifest.json`.

---

## 1. Data-Flow Diagram

```mermaid
flowchart TD
    IN["manifest.json + search_results.json"] --> RUN["fetch/runner.py (run_fetch)"]
    RUN --> SCH["schedule_diverse_candidates (round-robin types)"]
    SCH --> RES{"Already in assets on disk or unscraped?"}
    RES -->|"yes"| SKIP["Skip (resumed)"]
    RES -->|"no"| CLS["fetch/classifier.py (classify_url)"]
    CLS -->|"blocked ext or bad scheme"| FAIL["Segment.unscraped (FailureReason)"]
    CLS --> ROB["fetch/robots.py (RobotsChecker + DomainRateLimiter)"]
    ROB -->|"disallowed"| FAIL
    ROB -->|"allowed"| DL{"DownloadKind"}
    DL -->|"IMAGE / DIRECT_MEDIA"| IMG["fetch/image.py (httpx stream + magic bytes)"]
    DL -->|"NASA_DETAILS"| NASA["fetch/media.py (images-api.nasa.gov/asset)"]
    DL -->|"PLATFORM_MEDIA"| YTDLP["fetch/media.py (isolated yt-dlp staging)"]
    DL -->|"ARTICLE / FORUM"| ART["fetch/article.py (httpx + trafilatura)"]
    IMG -->|"ok"| AT["fetch/atomic.py (.tmp + SHA-256 + os.replace)"]
    NASA -->|"ok"| AT
    YTDLP -->|"ok"| AT
    ART -->|"ok"| AT
    IMG -->|"paywall/404/fake img/too large"| FAIL
    YTDLP -->|"duration/geo/login/404"| FAIL
    ART -->|"paywall/login/JS shell"| FAIL
    AT --> CHK["Save Asset + checkpoint manifest.json"]
    FAIL --> CHK
```

---

## 2. File-by-File Walkthrough

* **[config.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/config.py)** — Adds Phase 3 safety, politeness, and limit settings (`max_video_duration_s`, `max_downloads_per_segment`, `domain_min_delay_s`, `respect_robots_txt`, `enable_playwright_fallback`, `blocked_extensions`, and `allowed_image_extensions`) so every download cap is configurable via `config.yaml` or `TX2ASSETS_*` environment variables.

* **[fetch/result.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/result.py)** — Defines `FetchOutcome`, a tiny immutable dataclass returned by all Phase 3 downloaders so `runner.py` handles successes (`file`, `asset_type`, `sha256`) and failures (`failure_reason`, `failure_note`) identically.

* **[fetch/classifier.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/classifier.py)** — Combines URL domain/extension rules with Phase 2's `source_type_hint` to route every link cleanly. For example, it overrides Tavily's `article` label on YouTube URLs to `PLATFORM_MEDIA` (`video`), sends `archive.org/details/...` texts to `ARTICLE` while sending Archive videos to `yt-dlp`, routes `images.nasa.gov/details/...` to NASA's Asset API, defers social/forum domains, and rejects `.pdf`/`.djvu`/`.zip` scans early.

* **[fetch/atomic.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/atomic.py)** — Handles cross-platform filename sanitization (`build_safe_filename()`, avoiding Windows reserved DOS names like `CON` and `NUL`) and atomic writes (`write_bytes_atomically()`, `write_text_atomically()`). Streaming into a sibling `.tmp` file inside `{segment_dir}` guarantees `os.replace()` stays atomic on any Windows drive (`C:` or `D:`) and leaves zero corrupt files after a crash or `FileTooLargeError`.

* **[fetch/validators.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/validators.py)** — Inspects leading file bytes (`sniff_image_extension()`, `looks_like_html()`) so an HTML error page wearing a `.jpg` extension is caught immediately, and translates HTTP status codes and page markers (`402`, `"subscribe to continue"`, `"log in to continue"`, Cloudflare `"Just a moment..."`, `451`, `404`, `429`) into standard `FailureReason` buckets.

* **[fetch/robots.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/robots.py)** — Implements `RobotsChecker` (fetching and caching `/robots.txt` once per `(scheme, netloc)` via `httpx`) and `DomainRateLimiter` (spacing out requests to the same hostname by `domain_min_delay_s`).

* **[fetch/image.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/image.py)** — Streams direct images, `.mp4` videos, and `.mp3` audio via `httpx` with redirect-loop limits, `Content-Length` + live byte-counter caps, HTML-disguise detection, image magic-byte checks, and atomic file replacement.

* **[fetch/media.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/media.py)** — Implements two platform media helpers: `download_nasa_details()` resolves `images.nasa.gov/details/{id}` through NASA's official `images-api.nasa.gov/asset/{id}` JSON manifest to stream progressive `.mp4`/`.mp3` files directly, while `YtDlpMediaDownloader` checks duration and file size via `extract_info(..., download=False)` first, downloads single-stream MP4/M4A inside an isolated `.tmp_ytdlp_*` staging directory, moves the finished file atomically, and cleans up staging files even on failure.

* **[fetch/article.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/article.py)** — Fetches HTML pages via `httpx`, detects HTTP or soft paywall/login/bot blocks, extracts clean readable Markdown using `trafilatura`, optionally retries `200 OK` empty JS shells with Playwright when `enable_playwright_fallback=True`, and writes `# {title}\n\nSource: {url}\n\n...` atomically.

* **[fetch/runner.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/runner.py)** — Orchestrates Stage 3 end-to-end: schedules candidates round-robin across asset types (`schedule_diverse_candidates()`), skips already-downloaded or previously unscraped URLs on resume, repairs missing files if an asset was deleted from disk, and checkpoints `manifest.json` after every single item so mid-segment interruptions leave zero orphan files.

* **[cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py)** — Adds `--stage fetch` and `--retry-failed`, plus `--dry-run` planning output and a breakdown of downloaded asset types and failure reasons.

---

## 3. Glossary of New Terms

* **Magic Bytes:** The first few bytes of a file (e.g., `FF D8 FF` for JPEG, `\x89PNG` for PNG) that identify its true binary format regardless of what the URL filename claims.
* **Streaming Download (`client.stream`):** Reading an HTTP response body in small chunks (16 KB at a time) instead of loading the entire file into RAM, allowing us to abort immediately if a file exceeds `max_file_size_mb`.
* **Staging Directory (`.tmp_ytdlp_*`):** A temporary subfolder where external tools like `yt-dlp` write `.part` progress files so the real segment folder never sees half-finished downloads.
* **Diversity Scheduling:** Ordering candidate downloads round-robin across images, videos, and articles instead of linearly, preventing one abundant provider or social-login domain from filling the entire `max_downloads_per_segment` quota.
* **Checkpointing:** Saving `manifest.json` atomically after each item finishes so restarting after Ctrl-C or a network crash skips work already saved to disk.
* **Headless Browser Fallback (Playwright):** Launching a script-controlled browser only when a normal HTTP `200` page relies on client-side JavaScript to render its article text.

---

## 4. What Could Go Wrong (and How the Code Handles It)

1. **A URL ends in `.jpg` but actually returns an HTML paywall or 404 page:** `image.py` inspects the first chunk with `looks_like_html()` and `sniff_image_extension()`, classifies paywall/login markers if present, and records the URL in `Segment.unscraped` instead of saving a broken `.jpg`.
2. **A process is killed mid-download (either `httpx` or `yt-dlp`):** `write_bytes_atomically()` deletes its sibling `.tmp` file in `finally`, and `YtDlpMediaDownloader` deletes its `.tmp_ytdlp_*` staging folder in `finally`—leaving zero corrupt or `.part` files on disk.
3. **Resuming after a mid-segment crash causes duplicate downloads or orphan files:** Because `runner.py` saves `manifest.json` after every single item and verifies `(seg_dir / asset.file).is_file()` on startup, completed files are skipped and missing files are cleanly repaired.
4. **A multi-hour YouTube documentary or 4K stream blows past disk/time limits:** `YtDlpMediaDownloader` inspects `duration` and `filesize_approx` via `extract_info(..., download=False)` *before* downloading, and prefers single-stream `<=720p` MP4 formats so `ffmpeg` is not required.
5. **Social links (Facebook/Instagram) eat the segment download cap:** `schedule_diverse_candidates()` places `DownloadKind.FORUM` URLs after non-social `image`, `video`, and `article` candidates so open media and articles are tried first.

---

## 5. Five Questions You Should Be Able to Answer After Reading the Code

1. Why does `classifier.py` use both the URL and Phase 2's `source_type_hint` when classifying `archive.org/details/...` URLs?
2. Why does `write_bytes_atomically()` create its `.tmp` file inside `{segment_dir}` rather than in the OS default `C:\Temp` folder?
3. How does `YtDlpMediaDownloader` prevent `yt-dlp` `.part` files from remaining in `{segment_dir}` if a download crashes, and why does it avoid DASH-only streams?
4. Why does `runner.py` always keep the original `SearchResult.url` inside `Asset.source_url` even if an HTTP download followed redirects?
5. What happens on resume if you delete one downloaded image from `{t_id}/` and run `--stage fetch` again without `--retry-failed`?
