"""Round-trip and atomic write tests for Manifest.save / Manifest.load."""

from pathlib import Path

import pytest

from tx2assets.schema import (
    Asset,
    AssetRole,
    AssetType,
    Entities,
    FailureReason,
    Manifest,
    RejectedAsset,
    Segment,
    UnscrapedItem,
)


def test_manifest_save_load_roundtrip(tmp_path: Path) -> None:
    manifest = Manifest(
        project="apollo-11",
        root=str(tmp_path / "projects"),
        segments=[
            Segment(
                id="t_01",
                text="On July 20, 1969, Apollo 11 landed on the Moon.",
                entities=Entities(
                    people=["Neil Armstrong", "Buzz Aldrin"],
                    places=["Sea of Tranquility"],
                    dates=["July 20, 1969"],
                    events=["Apollo 11 Moon landing"],
                    organizations=["NASA"],
                    concepts=["lunar landing"],
                ),
                visual_intent=["archival lunar module footage"],
                queries=["Apollo 11 lunar landing NASA"],
                asset_location="t_01",
                assets=[
                    Asset(
                        file="t_01/eagle.mp4",
                        type=AssetType.VIDEO,
                        source_url="https://example.com/eagle.mp4",
                        license="Public Domain",
                        relevance=0.98,
                        role=AssetRole.B_ROLL,
                        sha256="abc123",
                    )
                ],
                unscraped=[
                    UnscrapedItem(
                        url="https://example.com/blocked",
                        reason=FailureReason.ROBOTS_BLOCKED,
                        note="Disallow: /",
                    )
                ],
                rejected=[
                    RejectedAsset(
                        source_url="https://example.com/unrelated.png",
                        reason="off-topic",
                    )
                ],
            )
        ],
    )

    manifest_path = tmp_path / "nested" / "manifest.json"
    saved_path = manifest.save(manifest_path)

    assert saved_path == manifest_path
    assert manifest_path.exists()

    loaded = Manifest.load(manifest_path)
    assert loaded == manifest


def test_atomic_save_leaves_no_tmp_files(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    first = Manifest(project="demo", root=str(tmp_path), segments=[Segment(id="t_01", text="One")])
    first.save(manifest_path)

    second = Manifest(
        project="demo",
        root=str(tmp_path),
        segments=[Segment(id="t_01", text="One"), Segment(id="t_02", text="Two")],
    )
    second.save(manifest_path)

    files = list(tmp_path.iterdir())
    assert files == [manifest_path]
    assert not list(tmp_path.glob("*.tmp"))
    assert Manifest.load(manifest_path) == second


def test_atomic_save_cleans_up_tmp_file_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest = Manifest(project="demo", root=str(tmp_path))

    def fail_replace(_src: Path, _dst: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("tx2assets.schema.os.replace", fail_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        manifest.save(manifest_path)

    assert not manifest_path.exists()
    assert list(tmp_path.iterdir()) == []
