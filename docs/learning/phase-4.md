# Phase 4 Learning Guide: Ranking, Dedupe, and License Tagging

This guide explains how Phase 4 cleans up the raw assets downloaded in Phase 3: removing exact and near-duplicate files, tagging copyright/open-license status conservatively, scoring relevance to each transcript segment, assigning editorial roles (`background`, `b_roll`, `evidence`), and trimming each segment down to `max_assets_per_segment` (`6`).

---

## 1. Data-Flow Diagram

```mermaid
flowchart TD
    IN["manifest.json + search_results.json + {t_id}/*"] --> RST["Restore archived candidates from .rejected/{t_id}/"]
    RST --> LIC["rank/license.py (normalize_license + commercial tier)"]
    LIC --> DED["rank/dedupe.py (SHA-256 + dual phash/dhash)"]
    DED -->|"exact/corrupt/lower-res duplicate"| DEL["Remove duplicate file + append RejectedAsset"]
    DED -->|"unique assets"| SCR["rank/scorer.py (Gemini batch scorer or Heuristic fallback)"]
    SCR -->|"relevance + AssetRole"| CAP["_select_top_assets (min_relevance_score + visual-first cap)"]
    CAP -->|"top max_assets_per_segment"| KEPT["Segment.assets in manifest.json"]
    CAP -->|"low_relevance or exceeded_segment_cap"| ARC["Move to .rejected/{t_id}/ + append RejectedAsset"]
```

---

## 2. File-by-File Walkthrough

* **[config.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/config.py)** — Adds Phase 4 settings (`phash_max_distance`, `dhash_max_distance`, `min_relevance_score`, `prefer_open_licenses`, `max_articles_per_segment`, and `archive_rejected_files`) plus the `rejected_dir` property (`{project_dir}/.rejected`).

* **[rank/license.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/license.py)** — Converts raw provider names and `license_hint` strings into normalized license tags (`public_domain_nasa`, `pixabay_license`, `public_domain`, `cc0`, `cc_by_4.0`, `no_known_restrictions`, `restricted`, or `"unknown"`). Its `license_bonus()` helper applies a small 3-tier tie-breaker (`+0.05` public domain/CC0/Pixabay, `+0.03` commercial CC-BY/SA, `+0.00` NC/unknown) so non-commercial or unknown assets never receive an open-license boost.

* **[rank/dedupe.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/dedupe.py)** — Deduplicates assets **within one segment** before LLM scoring runs. First it catches identical SHA-256 byte matches across all asset types (preferring open-licensed copies if two URLs downloaded the exact same file). Then for images it uses `Pillow` and `ImageHash` to compute both `phash` and `dhash`, requiring both hashes to be within threshold (`phash <= 6` and `dhash <= 8`) so resized copies collapse (keeping the higher-resolution image) without falsely merging distinct dark/underwater scenes.

* **[rank/scorer.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/scorer.py)** — Defines the `RelevanceScorer` protocol and two implementations. `GeminiRelevanceScorer` packs multiple segments into batched structured-JSON Gemini requests to score relevance (`0.0–1.0`) and assign `AssetRole` (`background`, `b_roll`, `evidence`), automatically falling back to `HeuristicRelevanceScorer` (entity-phrase + token overlap) if a batch fails transiently or when `--no-llm` is passed.

* **[rank/runner.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/runner.py)** — Orchestrates Stage 4: restores any previously archived files from `{project_dir}/.rejected/{t_id}/` for idempotent re-ranking, joins `search_results.json` metadata, normalizes licenses, deduplicates before scoring, applies `min_relevance_score` and the visual-first article cap (`max_articles_per_segment`), moves overflow files out of `{t_id}/` into `.rejected/{t_id}/`, and saves `manifest.json`.

* **[cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py)** — Extends `--stage` to include `rank`, adds `--no-llm` for deterministic offline heuristic ranking, and prints a summary of kept assets, rejection reasons, and license tags.

---

## 3. Glossary of New Terms

* **Perceptual Hash (`phash` / `dhash`):** A compact 64-bit fingerprint of an image's visual structure rather than its exact bytes; two resized or JPEG-recompressed copies of the same photo have almost identical perceptual hashes even though their SHA-256 hashes differ completely.
* **Hamming Distance:** The number of bit positions that differ between two 64-bit hashes (for example, `distance == 3` means 61 out of 64 bits match).
* **Dual-Hash Agreement:** Requiring two independent perceptual algorithms (`phash` + `dhash`) to agree before merging images, preventing dark low-contrast photos from colliding accidentally.
* **Visual-First Cap:** Limiting how many text articles can occupy `max_assets_per_segment` when strong visual assets (`image`, `video`) exist, while still backfilling remaining slots with articles if fewer visuals are available.
* **Idempotent Re-ranking:** Ensuring running `--stage rank` multiple times (even after changing `max_assets_per_segment` or `min_relevance_score`) produces the clean expected result without needing to re-download anything.

---

## 4. What Could Go Wrong (and How the Code Handles It)

1. **Off-topic search hits match a single literal keyword (e.g., `"How to make large steel sphere"`):** `GeminiRelevanceScorer` inspects the full segment context alongside titles/snippets and scores literal false positives below `min_relevance_score` (`0.25`), moving them to `Segment.rejected` (`low_relevance`).
2. **Dark underwater images falsely merge under `phash`:** Tightening `phash_max_distance=6` and requiring `dhash <= 8` stops unrelated low-contrast images from collapsing into one cluster.
3. **Permanent deletion forces expensive re-downloads when tuning thresholds:** Moving non-duplicate rejected files to `.rejected/{t_id}/` instead of deleting keeps `{t_id}/` clean for Phase 5's consistency check while allowing `--stage rank` reruns to restore archived candidates.
4. **Non-commercial (`CC BY-NC`) or unknown web assets sneak in as "free":** `normalize_license()` preserves exact clauses (`cc_by_nc_4.0`), defaults everything unverified to `"unknown"`, and `license_bonus()` gives `0.0` bonus to `_nc` and `unknown` tags.
5. **Six Markdown articles crowd out video B-roll inside `max_assets_per_segment=6`:** `_select_top_assets()` caps articles at `max_articles_per_segment=2` while good visual assets remain, backfilling extra articles only if fewer visuals exist **and** the article meets `max(min_relevance_score, 0.5)` so weak off-topic articles cannot dilute a segment.

---

## 5. Five Questions You Should Be Able to Answer After Reading the Code

1. Why does `run_rank()` run `dedupe_segment_assets()` **before** calling `GeminiRelevanceScorer`?
2. Why does `dedupe.py` require both `phash` and `dhash` to be within their distance thresholds instead of relying on `phash` alone?
3. What happens to `{t_id}/` on disk vs. `{project_dir}/.rejected/{t_id}/` when an asset is rejected for `exceeded_segment_cap` versus `duplicate_sha256`?
4. How does `license_bonus()` treat `cc_by_nc_4.0` differently from `cc_by_4.0` and `cc0`, and why?
5. If you run `--stage rank` with `max_assets_per_segment=4` and then change it to `8` and run `--stage rank` again, how does `_restore_archived_candidates()` avoid re-downloading those 4 overflow files?
