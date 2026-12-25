# Phase 6 Learning Guide: Full Pipeline Orchestration CLI

This guide explains how Phase 6 connects all five pipeline stages (`extract`, `search`, `fetch`, `rank`, `finalize`) behind a single resumable orchestrator (`pipeline.py`) and `--stage all` CLI command—with upfront preflight checks, overwrite/reset guards, read-only dry-run planning, single-init logging, per-stage timing, and copy-pasteable resume hints.

---

## 1. Data-Flow Diagram

```mermaid
flowchart TD
    CLI["cli.py (--stage all, --from-stage, --until-stage, --force)"] --> LOG["setup_logging() once"]
    LOG --> PRE["pipeline.py: resolve_stage_slice + preflight_pipeline"]
    PRE -->|"--dry-run"| PLAN["Read-only stage plan (zero disk writes)"]
    PRE -->|"--force + extract"| RST["_reset_project_outputs (t_XX/, .rejected/, search_results.json, README.md)"]
    PRE -->|"live"| LOOP["Run selected stages with time.monotonic()"]
    RST --> LOOP
    LOOP --> EXT["extract (halt if all_batches_failed; warn if partial)"]
    EXT --> SRCH["search (reuses preflight providers)"]
    SRCH --> FTCH["fetch"]
    FTCH --> RNK["rank"]
    RNK --> FIN["finalize (fail on errors, or warnings with --strict)"]
    FIN --> SUM["Unified summary + exit 0 / 1"]
    LOOP -->|"stage error or Ctrl-C"| RES["Summary + shlex.join() resume command (exit 1 / 130)"]
```

---

## 2. File-by-File Walkthrough

* **[pipeline.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/pipeline.py)** — Implements `resolve_stage_slice()`, `_check_overwrite_guard()`, `_reset_project_outputs()`, `preflight_pipeline()`, `build_resume_command()`, and `run_pipeline()`. Keeps `manifest.json` (`schema_version: "1.0"`) unchanged and writes zero sidecar state files inside segment folders.

* **[cli.py](file:///c:/Users/HP/Desktop/Right_stroke/src/tx2assets/cli.py)** — Adds `all` to `--stage` (keeping `"extract"` as the backwards-compatible default), adds `--from-stage`, `--until-stage`, and `--force`, validates flag combinations early, configures logging once per run, tracks `last_started_stage` via `on_stage_start` for accurate `KeyboardInterrupt` resume hints (exit `130`), and formats the unified pipeline summary table.

* **[tests/test_pipeline.py](file:///c:/Users/HP/Desktop/Right_stroke/tests/test_pipeline.py)** — Tests stage slicing, preflight checks, overwrite guard + `--force` stale cleanup (preserving `logs/`), zero-write dry runs, a full 5-stage offline end-to-end run (`FakeLLMClient` + `FakeSearchProvider` + `httpx.MockTransport` + `HeuristicRelevanceScorer`), `all_batches_failed` halting, and `shlex.join()` resume-command quoting.

---

## 3. Glossary of New Terms

* **Preflight Check:** Validating inputs, required API keys, initialized providers, and overwrite guards across *all* selected stages before executing stage 1—so you never spend Gemini credits only to fail later in `search`.
* **Overwrite Guard:** Blocking `--stage all` from overwriting a `manifest.json` that already contains `queries`, `assets`, `unscraped`, or `rejected` unless the user explicitly passes `--force`.
* **Single-Init Logging:** Configuring the `tx2assets` logger once at the orchestrator entrypoint rather than letting each individual stage handler reset and close existing file/console handlers.
* **Resumable Slice (`--from-stage` / `--until-stage`):** Running any contiguous subset of the pipeline (for example `--from-stage rank` or `--from-stage fetch --until-stage finalize`) on top of an existing checkpointed manifest.
* **Graceful Interrupt (`130`):** Catching `KeyboardInterrupt` cleanly (standard Unix/CLI exit code `130`) and printing the exact command needed to resume from the interrupted stage.

---

## 4. What Could Go Wrong (and How the Code Handles It)

1. **A user runs `--stage all` with `GEMINI_API_KEY` set but no search providers configured:** `preflight_pipeline()` fails immediately before calling Gemini.
2. **Re-running `--stage all new.txt --project demo --force` leaves stale files from the old transcript:** `_reset_project_outputs()` clears old `t_XX/` folders, `.rejected/`, `search_results.json`, and `README.md` strictly inside `config.project_dir` (leaving `logs/` intact) before re-extracting.
3. **Every Gemini batch fails during `extract` (`all_batches_failed=True`):** `run_pipeline()` marks `extract` as `failed` and stops before `search` runs on empty entities.
4. **A `--dry-run` crashes at `fetch` because `search_results.json` doesn't exist yet:** `run_pipeline(..., dry_run=True)` runs read-only estimation via `segment_transcript()` and provider counts without touching disk or invoking downstream runners.
5. **Ctrl-C hits mid-download during `fetch`:** `cli.py` tracks the active stage via `on_stage_start`, prints a shell-quoted `--stage all --from-stage fetch` resume command, and exits with code `130`.

---

## 5. Five Questions You Should Be Able to Answer After Reading the Code

1. Why does `pipeline.py` call stage runner functions (`run_extraction`, `run_search`, ...) directly instead of calling `_run_*_stage()` in `cli.py`?
2. Why does `preflight_pipeline()` return the initialized `providers` list instead of discarding it?
3. What would happen in Phases 4 and 5 if `--force` overwrote `manifest.json` without calling `_reset_project_outputs()`?
4. Why does `build_resume_command()` omit `transcript_path` when resuming from `search`, `fetch`, `rank`, or `finalize`?
5. How does `run_pipeline()` treat partial `extract` batch failures versus `all_batches_failed == True`?
