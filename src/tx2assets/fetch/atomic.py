"""Atomic file writes and Windows/Linux-safe filename builders for Phase 3.

Role: Guarantee that downloads never leave partial or corrupt files on disk if
interrupted, and prevent path-length or Windows reserved-name errors.
Inputs: Target directory, URL/title metadata, and byte streams or text payloads.
Outputs: Final file paths, byte counts, and SHA-256 digests.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from collections.abc import Iterable
from pathlib import Path

_UNSAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
# Windows rejects files whose stem matches DOS device names regardless of extension.
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)


class FileTooLargeError(Exception):
    """Raised when a streamed download exceeds the configured max byte limit."""


def build_safe_filename(index: int, label: str, url: str, extension: str) -> str:
    """Build a short, deterministic, cross-platform safe asset filename."""
    slug = _UNSAFE_SLUG_RE.sub("_", label).strip("._-").lower()
    if not slug or slug in _WINDOWS_RESERVED_NAMES:
        slug = "asset"
    slug = slug[:32].rstrip("._-") or "asset"

    url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    clean_ext = extension.strip().lower()
    if clean_ext and not clean_ext.startswith("."):
        clean_ext = f".{clean_ext}"
    if not clean_ext:
        clean_ext = ".bin"

    return f"{index:02d}_{slug}_{url_hash}{clean_ext}"


def write_bytes_atomically(
    target_path: Path,
    chunks: Iterable[bytes],
    *,
    max_bytes: int | None = None,
) -> tuple[int, str]:
    """Stream chunks to a sibling `.tmp` file, hash them, and replace atomically.

    Writing inside `target_path.parent` keeps the temp file on the same disk
    volume so `os.replace` stays atomic even across custom Windows drive letters.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total_bytes = 0
    tmp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target_path.parent,
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            for chunk in chunks:
                if not chunk:
                    continue
                total_bytes += len(chunk)
                if max_bytes is not None and total_bytes > max_bytes:
                    raise FileTooLargeError(
                        f"Download exceeded {max_bytes} byte limit ({total_bytes} bytes)."
                    )
                digest.update(chunk)
                tmp_file.write(chunk)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        os.replace(tmp_path, target_path)
        tmp_path = None
        return total_bytes, digest.hexdigest()
    finally:
        # Clean up any leftover temp file on normal error, timeout, or Ctrl-C.
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def write_text_atomically(target_path: Path, text: str) -> tuple[int, str]:
    """Atomically write UTF-8 text and return `(byte_count, sha256_hex)`."""
    return write_bytes_atomically(target_path, [text.encode("utf-8")])
