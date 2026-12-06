"""Phase 3 media fetching, validation, robots compliance, and resumable downloads.

Role: Classify candidate URLs, enforce robots.txt and domain politeness, stream
images/videos/articles atomically, and log failures to `Segment.unscraped`.
Inputs: `manifest.json`, `{project_dir}/search_results.json`, and `AppConfig`.
Outputs: Downloaded media/markdown files under `{root}/{project}/{t_id}/` and
updated `manifest.json` entries.
"""

from tx2assets.fetch.atomic import (
    FileTooLargeError,
    build_safe_filename,
    write_bytes_atomically,
    write_text_atomically,
)
from tx2assets.fetch.classifier import ClassifiedURL, DownloadKind, classify_url
from tx2assets.fetch.media import MediaDownloader, YtDlpMediaDownloader
from tx2assets.fetch.result import FetchOutcome
from tx2assets.fetch.robots import DomainRateLimiter, RobotsChecker
from tx2assets.fetch.runner import (
    FetchStageError,
    FetchStageResult,
    run_fetch,
    schedule_diverse_candidates,
)

__all__ = [
    "ClassifiedURL",
    "DomainRateLimiter",
    "DownloadKind",
    "FetchOutcome",
    "FetchStageError",
    "FetchStageResult",
    "FileTooLargeError",
    "MediaDownloader",
    "RobotsChecker",
    "YtDlpMediaDownloader",
    "build_safe_filename",
    "classify_url",
    "run_fetch",
    "schedule_diverse_candidates",
    "write_bytes_atomically",
    "write_text_atomically",
]
