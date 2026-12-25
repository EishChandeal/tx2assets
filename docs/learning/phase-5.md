# Phase 5 Learning Guide: Final Evidence, Project README & Consistency Validation

This guide explains how Phase 5 converts a ranked project folder into a self-documenting, integrity-verified handoff package for a downstream video-assembly agent: replacing Phase 2's URL-only `evidence.md` files with structured Markdown tables, generating a deterministic project-level `README.md`, and running a streaming, read-only consistency validator.

---

## 1. Data-Flow Diagram

```mermaid
flowchart TD
    IN["manifest.json + optional search_results.json + {t_id}/*"] --> LD["finalize/runner.py (load manifest + safe search lookup)"]
    LD --> DRY{"--dry-run?"}
    DRY -->|"yes"| VAL_DRY["finalize/validator.py (require_docs=False)"]
    VAL_DRY --> OUT["FinalizeStageResult (no disk writes)"]
    DRY -->|"no"| EV["finalize/evidence.py (atomic evidence.md tables)"]
    EV --> RM["finalize/readme.py (atomic project README.md)"]
    RM --> VAL["finalize/validator.py (require_docs=True + streaming SHA-256)"]
    VAL --> OUT
    OUT -->|"errors > 0 (or warnings > 0 with --strict)"| EXIT1["CLI exit code 1"]
    OUT -->|"clean"| EXIT0["CLI exit code 0"]
```

---

## 2. File-by-File Walkthrough

* **[config.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/config.py)** — Adds the `readme_path` property (`{project_dir}/README.md`) alongside `search_results_path` and `rejected_dir`.

* **[finalize/markdown.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/markdown.py)** — Provides escaping helpers (`md_cell`, `md_url`, `md_link`, `md_blockquote`) so untrusted titles, URLs containing parentheses or pipes, failure notes, and multi-line transcript text never break Markdown tables or links.

* **[finalize/validator.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/validator.py)** — Pure read-only consistency checker returning a strict Pydantic `ValidationReport` (`errors`, `warnings`, `ok`). Verifies schema validity, skipped-segment invariants, path-traversal safety, `asset_location` bounds, missing/empty files, streaming SHA-256 digests (`hashlib.file_digest`), leftover `.tmp` / `.tmp_ytdlp_*` artifacts, orphan entries, duplicate files/URLs, unranked assets, cap/type compliance, and unknown licenses—while ignoring project-root `.rejected/` and `logs/`.

* **[finalize/evidence.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/evidence.py)** — Atomically replaces Phase 2's URL-only `{t_id}/evidence.md` via `tx2assets.fetch.atomic.write_text_atomically()`, rendering segment context, kept-asset table, unscraped table, rejected table, and an optional collapsible `<details>` block of unfetched `search_results.json` candidates. Never creates folders or files for `skip: true` segments.

* **[finalize/readme.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/readme.py)** — Renders a deterministic `{project_dir}/README.md` with segment/asset/type/license totals, navigation links to each `{t_id}/evidence.md`, a `Needs Attention` section flagging empty or unscraped/unknown-license segments, and assembly contract notes.

* **[finalize/runner.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/finalize/runner.py)** — Orchestrates `--stage finalize`: loads `manifest.json` (and tolerates missing/corrupt `search_results.json`), refuses to write `evidence.md` to skipped or escaped segment paths, writes `evidence.md` + `README.md`, and runs `validate_project(..., require_docs=True)`.

* **[cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py)** — Extends `--stage` to include `finalize`, adds `--strict` (exit `1` on warnings as well as errors), and formats a concise validation summary listing issue codes and counts.

---

## 3. Glossary of New Terms

* **Streaming Digest (`hashlib.file_digest`):** Computing a file's SHA-256 hash in small fixed chunks from a binary stream so even a 200 MB `.mp4` uses negligible memory.
* **Path-Traversal Guard:** Ensuring `Asset.file` is a single safe filename (no `..`, `/`, `\`) and `asset_location` resolves inside `project_dir`, preventing malformed manifests from reading or writing outside the project folder.
* **Leftover Staging Artifact:** A `.tmp` file or `.tmp_ytdlp_*` directory left inside `{t_id}/` when a previous download crashed or was killed mid-flight.
* **Deterministic Document Generation:** Computing `README.md` purely from `manifest.json` so repeated runs produce byte-for-byte identical output.
* **Strict Mode (`--strict`):** Treating validation warnings (such as `unknown_license` or `empty_segment_assets`) as non-zero CLI failures when you want maximum handoff rigor.

---

## 4. What Could Go Wrong (and How the Code Handles It)

1. **A large video triggers a memory spike during hash checking:** `validator.py` uses Python 3.11+ `hashlib.file_digest(handle, "sha256")` instead of `read_bytes()`.
2. **A moved or copied project still has the old drive path in `manifest.json`:** `resolve_safe_segment_dir()` detects when `asset_location` matches `manifest.root/project/id`, emits a `root_mismatch` warning, and validates/writes safely inside the configured `config.project_dir`.
3. **A corrupt `search_results.json` crashes finalization:** `_load_search_results_map()` logs a warning and proceeds cleanly with just `manifest.json` data.
4. **A web article title containing `|` or `\n` breaks Markdown table alignment:** `md_cell()` collapses whitespace and escapes pipes, backslashes, and backticks; `md_url()` percent-encodes `|`, spaces, `(`, `)`, `<`, and `>`.
5. **Running `--stage finalize` twice creates duplicate entries or orphan files:** All writes go through `write_text_atomically()`, and `evidence.md` / `README.md` are explicitly accounted for so repeated runs are byte-for-byte idempotent.

---

## 5. Five Questions You Should Be Able to Answer After Reading the Code

1. Why does `run_finalize()` run `validate_project(..., require_docs=True)` **after** writing `evidence.md` and `README.md`, while checking `resolve_safe_segment_dir()` **before** writing?
2. Why does `validator.py` report `.tmp` / `.tmp_ytdlp_*` entries under `leftover_temp_artifact` separately from `orphan_file`?
3. How does `evidence.py` prevent an already-kept, unscraped, or rejected URL from appearing again inside the collapsible `Additional Search Candidates` section?
4. Why does `validate_project()` warn rather than error on `unknown_license` or `empty_segment_assets`, and how does `--strict` change CLI behavior?
5. Why does `readme.py` compute all metrics solely from `manifest.json` instead of embedding the `ValidationReport` summary inside `README.md`?
