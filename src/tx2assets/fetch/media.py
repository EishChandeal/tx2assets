"""Video and audio downloaders via NASA Asset API and yt-dlp for Phase 3.

Role: Download platform video/audio URLs (YouTube, Internet Archive, etc.) using
`yt-dlp` inside an isolated staging directory, and resolve NASA details pages
to direct MP4/MP3 streams via `images-api.nasa.gov/asset/{nasa_id}`.
Inputs: Candidate platform URL, `AssetType`, target directory, and safety caps.
Outputs: `FetchOutcome` with atomic final file + SHA-256, or `FailureReason`.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from tx2assets.fetch.atomic import build_safe_filename
from tx2assets.fetch.image import download_binary_asset
from tx2assets.fetch.result import FetchOutcome
from tx2assets.schema import AssetType, FailureReason

NASA_ASSET_API_URL = "https://images-api.nasa.gov/asset"


class MediaDownloader(Protocol):
    """Protocol for platform video/audio downloaders (real yt-dlp or test doubles)."""

    def download(
        self,
        url: str,
        *,
        asset_type: AssetType,
        target_dir: Path,
        index: int,
        label: str,
    ) -> FetchOutcome:
        """Download `url` into `target_dir` and return a `FetchOutcome`."""
        ...


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _classify_ytdlp_error(message: str) -> tuple[FailureReason, str]:
    low = message.lower()
    if any(tok in low for tok in ("not available in your country", "geo", "region")):
        return FailureReason.GEO_BLOCKED, message[:200]
    if any(
        tok in low
        for tok in ("sign in", "login", "members-only", "private video", "age", "cookies")
    ):
        return FailureReason.LOGIN_REQUIRED, message[:200]
    if any(tok in low for tok in ("404", "not found", "video unavailable", "removed", "deleted")):
        return FailureReason.NOT_FOUND, message[:200]
    if any(tok in low for tok in ("timed out", "timeout", "429", "too many requests")):
        return FailureReason.TIMEOUT, message[:200]
    if any(tok in low for tok in ("larger than max-filesize", "file is larger", "too large")):
        return FailureReason.TOO_LARGE, message[:200]
    return FailureReason.UNSUPPORTED, message[:200]


class YtDlpMediaDownloader:
    """Download platform video/audio URLs via yt-dlp with strict size/duration caps."""

    def __init__(
        self,
        *,
        max_duration_s: int = 600,
        max_bytes: int = 200 * 1024 * 1024,
        timeout_s: float = 30.0,
    ) -> None:
        self.max_duration_s = max_duration_s
        self.max_bytes = max_bytes
        self.timeout_s = timeout_s

    def download(
        self,
        url: str,
        *,
        asset_type: AssetType,
        target_dir: Path,
        index: int,
        label: str,
    ) -> FetchOutcome:
        """Download media in an isolated staging dir and atomically move into `target_dir`."""
        import yt_dlp

        target_dir.mkdir(parents=True, exist_ok=True)
        # Keep yt-dlp's *.part/*.ytdl temp files out of target_dir so crashes leave zero junk.
        staging_dir = Path(tempfile.mkdtemp(dir=target_dir, prefix=".tmp_ytdlp_"))

        has_ffmpeg = shutil.which("ffmpeg") is not None
        node_path = shutil.which("node")

        if asset_type is AssetType.AUDIO:
            fmt = "bestaudio[ext=m4a]/bestaudio/best"
        elif has_ffmpeg:
            fmt = (
                "bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/best[ext=mp4][height<=720]/best"
            )
        else:
            # Prefer a single progressive stream (e.g. YouTube itag 18) when ffmpeg is absent,
            # falling back to video-only B-roll if no combined stream exists.
            fmt = (
                "best[ext=mp4][height<=720]/best[height<=720]/bestvideo[ext=mp4][height<=720]/best"
            )

        ydl_opts: dict[str, Any] = {
            "format": fmt,
            "outtmpl": str(staging_dir / "media.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": self.timeout_s,
            "max_filesize": self.max_bytes,
            "retries": 2,
        }
        if has_ffmpeg:
            ydl_opts["merge_output_format"] = "mp4"
        if node_path:
            ydl_opts["js_runtimes"] = {"node": {"path": node_path}}
            ydl_opts["remote_components"] = ["ejs:github"]

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not isinstance(info, dict):
                    return FetchOutcome.fail(FailureReason.UNSUPPORTED, "no_media_metadata")

                duration = info.get("duration")
                if isinstance(duration, (int, float)) and duration > self.max_duration_s:
                    return FetchOutcome.fail(
                        FailureReason.TOO_LARGE,
                        f"duration {int(duration)}s exceeds max {self.max_duration_s}s",
                    )

                est_size = info.get("filesize") or info.get("filesize_approx")
                if isinstance(est_size, (int, float)) and est_size > self.max_bytes:
                    return FetchOutcome.fail(
                        FailureReason.TOO_LARGE,
                        f"estimated size {int(est_size)} exceeds {self.max_bytes} bytes",
                    )

                ydl.download([url])

            downloaded = [
                path
                for path in staging_dir.iterdir()
                if path.is_file() and not path.name.endswith((".part", ".ytdl"))
            ]
            if not downloaded:
                return FetchOutcome.fail(FailureReason.UNSUPPORTED, "ytdlp_produced_no_file")

            src_file = downloaded[0]
            if src_file.stat().st_size == 0:
                return FetchOutcome.fail(FailureReason.OTHER, "ytdlp_empty_file")
            if src_file.stat().st_size > self.max_bytes:
                return FetchOutcome.fail(
                    FailureReason.TOO_LARGE,
                    f"downloaded file exceeds {self.max_bytes} bytes",
                )

            filename = build_safe_filename(index, label, url, src_file.suffix or ".mp4")
            final_path = target_dir / filename
            sha256_hex = _sha256_file(src_file)
            os.replace(src_file, final_path)
            return FetchOutcome.ok(file=filename, asset_type=asset_type, sha256=sha256_hex)

        except yt_dlp.utils.DownloadError as exc:
            reason, note = _classify_ytdlp_error(str(exc))
            return FetchOutcome.fail(reason, note)
        except Exception as exc:
            reason, note = _classify_ytdlp_error(str(exc))
            return FetchOutcome.fail(reason, note)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)


def _pick_nasa_asset_url(hrefs: list[str], asset_type: AssetType) -> str | None:
    if asset_type is AssetType.AUDIO:
        for ext in (".mp3", ".m4a", ".wav"):
            for href in hrefs:
                if href.lower().endswith(ext):
                    return href
        return None

    # Prefer medium/large progressive MP4 over massive original archival masters.
    preferred_suffixes = ("~medium.mp4", "~large.mp4", "~small.mp4", "~orig.mp4", ".mp4")
    for suffix in preferred_suffixes:
        for href in hrefs:
            if href.lower().endswith(suffix):
                return href
    return None


def download_nasa_details(
    url: str,
    *,
    asset_type: AssetType,
    target_dir: Path,
    index: int,
    label: str,
    client: httpx.Client,
    user_agent: str,
    max_bytes: int,
) -> FetchOutcome:
    """Resolve `images.nasa.gov/details/{nasa_id}` via NASA Asset API and stream directly."""
    path_parts = [part for part in PurePosixPath(urlparse(url).path).parts if part != "/"]
    if len(path_parts) < 2:
        return FetchOutcome.fail(FailureReason.UNSUPPORTED, "invalid_nasa_details_url")

    nasa_id = path_parts[-1]
    asset_manifest_url = f"{NASA_ASSET_API_URL}/{nasa_id}"

    try:
        resp = client.get(asset_manifest_url, headers={"User-Agent": user_agent})
        if resp.status_code >= 400:
            return FetchOutcome.fail(FailureReason.NOT_FOUND, f"nasa_asset_http_{resp.status_code}")
        payload = resp.json()
    except httpx.TimeoutException as exc:
        return FetchOutcome.fail(FailureReason.TIMEOUT, f"nasa_asset_timeout: {exc}")
    except (httpx.HTTPError, ValueError) as exc:
        return FetchOutcome.fail(FailureReason.OTHER, f"nasa_asset_error: {exc}")

    items = ((payload.get("collection") or {}).get("items")) or []
    hrefs = [
        str(item["href"]).strip() for item in items if isinstance(item, dict) and item.get("href")
    ]
    media_url = _pick_nasa_asset_url(hrefs, asset_type)
    if not media_url:
        return FetchOutcome.fail(FailureReason.UNSUPPORTED, "no_direct_nasa_media_stream")

    return download_binary_asset(
        media_url,
        asset_type=asset_type,
        target_dir=target_dir,
        index=index,
        label=label,
        client=client,
        user_agent=user_agent,
        max_bytes=max_bytes,
    )
