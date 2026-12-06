"""Unit tests for Phase 4 exact SHA-256 and dual-hash perceptual image dedupe."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from tx2assets.rank.dedupe import dedupe_segment_assets
from tx2assets.schema import Asset, AssetType


def _save_patterned_image(path: Path, size: tuple[int, int], *, variant: int = 0) -> None:
    img = Image.new("RGB", size, (10, 20, 40) if variant == 0 else (220, 200, 160))
    draw = ImageDraw.Draw(img)
    w, h = size
    if variant == 0:
        # Distinct geometric pattern across quadrants so phash/dhash capture structure.
        draw.rectangle([w // 8, h // 8, w // 2, h // 2], fill=(240, 200, 60))
        draw.ellipse([w // 2, h // 2, int(w * 0.9), int(h * 0.9)], fill=(50, 180, 220))
        draw.line([0, h, w, 0], fill=(255, 255, 255), width=max(2, w // 40))
    else:
        draw.polygon([(w // 2, 10), (w - 10, h - 10), (10, h - 10)], fill=(180, 30, 30))
        draw.rectangle([w // 3, h // 3, int(w * 0.66), int(h * 0.66)], fill=(20, 120, 40))
    img.save(path, format="JPEG", quality=92 if variant == 0 else 85)


def test_dedupe_catches_exact_sha256_and_resized_near_duplicate_keeping_higher_res(
    tmp_path: Path,
) -> None:
    seg_dir = tmp_path / "t_01"
    seg_dir.mkdir()

    # Asset 1 & 2: identical bytes (exact SHA-256 duplicate)
    _save_patterned_image(seg_dir / "01_low.jpg", (320, 240), variant=0)
    (seg_dir / "02_low_copy.jpg").write_bytes((seg_dir / "01_low.jpg").read_bytes())

    # Asset 3: higher-resolution version of the same patterned image
    _save_patterned_image(seg_dir / "03_high.jpg", (1024, 768), variant=0)

    # Asset 4: clearly distinct image (must NOT be merged)
    _save_patterned_image(seg_dir / "04_other.jpg", (640, 480), variant=1)

    assets = [
        Asset(
            file="01_low.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.org/low1.jpg",
            license="unknown",
        ),
        Asset(
            file="02_low_copy.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.org/low2.jpg",
            license="unknown",
        ),
        Asset(
            file="03_high.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.org/high.jpg",
            license="public_domain",
        ),
        Asset(
            file="04_other.jpg",
            type=AssetType.IMAGE,
            source_url="https://example.org/other.jpg",
            license="unknown",
        ),
    ]

    result = dedupe_segment_assets(assets, seg_dir)

    kept_files = [a.file for a in result.kept]
    assert kept_files == ["03_high.jpg", "04_other.jpg"]
    reasons = {r.source_url: r.reason for r in result.rejected}
    assert reasons["https://example.org/low2.jpg"] == "duplicate_sha256"
    assert reasons["https://example.org/low1.jpg"] == "near_duplicate_image"


def test_dedupe_does_not_merge_distinct_dark_images_and_flags_corrupt(tmp_path: Path) -> None:
    seg_dir = tmp_path / "t_02"
    seg_dir.mkdir()

    # Two different dark underwater-like images with different gradients
    dark_a = Image.new("RGB", (200, 200), (5, 8, 18))
    ImageDraw.Draw(dark_a).rectangle([10, 10, 180, 80], fill=(30, 50, 90))
    dark_a.save(seg_dir / "a.png")

    dark_b = Image.new("RGB", (200, 200), (5, 8, 18))
    ImageDraw.Draw(dark_b).ellipse([80, 90, 190, 190], fill=(35, 60, 80))
    dark_b.save(seg_dir / "b.png")

    (seg_dir / "corrupt.jpg").write_bytes(b"NOT_AN_IMAGE_BYTES")

    assets = [
        Asset(file="a.png", type=AssetType.IMAGE, source_url="https://ex.org/a.png"),
        Asset(file="b.png", type=AssetType.IMAGE, source_url="https://ex.org/b.png"),
        Asset(file="corrupt.jpg", type=AssetType.IMAGE, source_url="https://ex.org/corrupt.jpg"),
    ]

    result = dedupe_segment_assets(assets, seg_dir)
    assert [a.file for a in result.kept] == ["a.png", "b.png"]
    assert len(result.rejected) == 1
    assert result.rejected[0].reason == "corrupt_image"
