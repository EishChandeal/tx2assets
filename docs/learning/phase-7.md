# Phase 7 Learning Guide: Real-World Hardening

This guide explains the targeted hardening fixes made in Phase 7 after auditing real outputs from `projects/demo/` and testing the full pipeline at scale against `fixtures/transcripts/long.txt`.

---

## 1. Real-World Issues Found & Fixed

| Issue Found on `projects/demo/` | Fix Implemented | File |
| :--- | :--- | :--- |
| `t_05` emitted `"Piccard 1:06 p.m."` and `"Trieste 1:06 p.m."`, pulling *"time in Trieste now"* pages. | Filter standalone clock-time strings (`1:06 p.m.`, `14:30`, `noon`, `midnight`) out of query generation while preserving years and calendar dates (`1960`, `January 23, 1960`). | [query_builder.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/query_builder.py) |
| `t_03` kept watermarked stock pages (`dreamstime.com`) and forum comment threads (`news.ycombinator.com`). | Block watermarked stock-preview hosts early in `classify_url()` (`FailureReason.UNSUPPORTED`) and tighten the Gemini ranking prompt against stock previews and generic forum/Q&A threads. | [classifier.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/fetch/classifier.py), [scorer.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/scorer.py) |
| `archive.org` license hint `https://www.usa.gov/government-works` fell through as `"unknown"`. | Map `usa.gov/government-works` to `"public_domain"` (commercial Tier 1 bonus). | [license.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/rank/license.py) |
| Identical photos could silently appear in two different segments. | Emit a non-breaking `duplicate_across_segments` warning during Phase 5 validation when two segments keep the same SHA-256 hash. | [validator.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/validator.py) |
| `search/evidence.py` and `search/runner.py` duplicated atomic file-write boilerplate. | Reuse `tx2assets.fetch.atomic.write_text_atomically()`. | [evidence.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/evidence.py), [runner.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/search/runner.py) |
| Single-stage CLI runs dumped raw tracebacks on Ctrl-C. | Catch `KeyboardInterrupt` at top-level dispatch in `main()` and exit cleanly with code `130`. | [cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py) |

---

## 2. Scale & Resilience Verification

* **[tests/test_pipeline_scale.py](file:///c:/Users/HP/Desktop/Right_stroke/tests/test_pipeline_scale.py)** — Runs `run_pipeline()` end-to-end offline on `fixtures/transcripts/long.txt` in `sentence` mode (`100+` segments, widening to `t_100+`), with a failing provider and a tight per-run quota cap, verifying zero crashes, valid `manifest.json`, and clean `finalize` validation.
* **[tests/test_fetch_article_fallback.py](file:///c:/Users/HP/Desktop/Right_stroke/tests/test_fetch_article_fallback.py)** — Confirms `enable_playwright_fallback=True` degrades gracefully to `FailureReason.UNSUPPORTED` when the optional `playwright` package is not installed.

---

## 3. Five Questions You Should Be Able to Answer After Reading the Code

1. Why does `query_builder.py` filter `"1:06 p.m."` at query-build time instead of deleting it from `manifest.json`'s `entities.dates`?
2. Why block watermarked stock hosts (`dreamstime.com`, `shutterstock.com`, etc.) inside `classify_url()` instead of only penalizing them inside `scorer.py`?
3. Why is `duplicate_across_segments` a **warning** rather than an **error** in `validate_project()`?
4. How does `usa.gov/government-works` affect tie-breaking in `_select_top_assets()`?
5. What protects a `100+`-segment `long.txt` run from exhausting provider quotas?
