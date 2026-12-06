"""Exact SHA-256 and dual-hash perceptual image deduplication for Phase 4.

Role: Catch exact byte duplicates across all asset types and near-duplicate
resized/recompressed images within each segment before LLM scoring runs.
Inputs: Sequence of `Asset` objects for one segment, segment directory, and hash bounds.
Outputs: `DedupeResult` separating kept assets, `RejectedAsset` reasons, and files to remove.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import imagehash
from PIL import Image, UnidentifiedImageError

from tx2assets.rank.license import license_bonus
from tx2assets.schema import Asset, AssetType, RejectedAsset


@dataclass(slots=True)
class DedupeResult:
    """Outputs of per-segment exact and perceptual deduplication."""

    kept: list[Asset] = field(default_factory=list)
    rejected: list[RejectedAsset] = field(default_factory=list)
    removed_files: list[Path] = field(default_factory=list)


@dataclass(slots=True)
class _ImageFingerprint:
    index: int
    asset: Asset
    path: Path
    phash: imagehash.ImageHash
    dhash: imagehash.ImageHash
    pixel_area: int


def _compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint_image(index: int, asset: Asset, path: Path) -> _ImageFingerprint:
    with Image.open(path) as img:
        img.load()
        width, height = img.size
        rgb = img.convert("RGB")
        return _ImageFingerprint(
            index=index,
            asset=asset,
            path=path,
            phash=imagehash.phash(rgb),
            dhash=imagehash.dhash(rgb),
            pixel_area=max(1, width * height),
        )


def _image_preference_key(fp: _ImageFingerprint) -> tuple[int, float, int]:
    # Higher resolution wins first; open commercial license breaks ties.
    return (fp.pixel_area, license_bonus(fp.asset.license), -fp.index)


def dedupe_segment_assets(
    assets: Sequence[Asset],
    segment_dir: Path,
    *,
    phash_max_distance: int = 6,
    dhash_max_distance: int = 8,
) -> DedupeResult:
    """Deduplicate assets within one segment by SHA-256 and dual image hashes."""
    kept_sha: dict[str, Asset] = {}
    after_sha: list[Asset] = []
    rejected: list[RejectedAsset] = []
    removed_files: list[Path] = []

    for asset in assets:
        file_path = segment_dir / asset.file
        if not file_path.is_file():
            rejected.append(RejectedAsset(source_url=asset.source_url, reason="missing_file"))
            continue

        sha = asset.sha256 or _compute_sha256(file_path)
        normalized_asset = (
            asset if asset.sha256 == sha else asset.model_copy(update={"sha256": sha})
        )

        if sha in kept_sha:
            prior = kept_sha[sha]
            if license_bonus(normalized_asset.license) > license_bonus(prior.license):
                # Swap in the open-licensed duplicate while keeping original order slot.
                idx = after_sha.index(prior)
                after_sha[idx] = normalized_asset
                kept_sha[sha] = normalized_asset
                rejected.append(
                    RejectedAsset(source_url=prior.source_url, reason="duplicate_sha256")
                )
                prior_path = segment_dir / prior.file
                if prior_path != file_path:
                    removed_files.append(prior_path)
            else:
                rejected.append(
                    RejectedAsset(source_url=normalized_asset.source_url, reason="duplicate_sha256")
                )
                prior_path = segment_dir / prior.file
                if file_path != prior_path:
                    removed_files.append(file_path)
            continue

        kept_sha[sha] = normalized_asset
        after_sha.append(normalized_asset)

    # Fingerprints for images; non-image assets pass directly through SHA-256 dedupe.
    fingerprints: list[_ImageFingerprint] = []
    corrupt_indices: set[int] = set()

    for idx, asset in enumerate(after_sha):
        if asset.type is not AssetType.IMAGE:
            continue
        file_path = segment_dir / asset.file
        try:
            fingerprints.append(_fingerprint_image(idx, asset, file_path))
        except (OSError, ValueError, SyntaxError, UnidentifiedImageError):
            corrupt_indices.add(idx)
            rejected.append(RejectedAsset(source_url=asset.source_url, reason="corrupt_image"))
            removed_files.append(file_path)

    # Require BOTH phash and dhash agreement so dark underwater/night photos don't false-merge.
    dropped_image_indices: set[int] = set(corrupt_indices)
    for i, fp_a in enumerate(fingerprints):
        if fp_a.index in dropped_image_indices:
            continue
        for fp_b in fingerprints[i + 1 :]:
            if fp_b.index in dropped_image_indices:
                continue
            p_dist = int(fp_a.phash - fp_b.phash)
            d_dist = int(fp_a.dhash - fp_b.dhash)
            if p_dist <= phash_max_distance and d_dist <= dhash_max_distance:
                if _image_preference_key(fp_a) >= _image_preference_key(fp_b):
                    loser = fp_b
                else:
                    loser = fp_a
                dropped_image_indices.add(loser.index)
                rejected.append(
                    RejectedAsset(
                        source_url=loser.asset.source_url,
                        reason="near_duplicate_image",
                    )
                )
                removed_files.append(loser.path)
                if loser is fp_a:
                    break

    final_kept = [asset for idx, asset in enumerate(after_sha) if idx not in dropped_image_indices]
    return DedupeResult(kept=final_kept, rejected=rejected, removed_files=removed_files)
