from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from agent_rocko.donor_source_archive import (
    DonorSourceArchive,
    DonorSourceArchiveError,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _write_fixture(root: Path, *, execution_enabled: bool = False) -> Path:
    archive = root / "donor-source"
    payload = archive / "sample"
    payload.mkdir(parents=True)
    source = b"def retained_only():\n    return 'evidence'\n"
    (payload / "example.py").write_bytes(source)
    sha256 = hashlib.sha256(source).hexdigest()
    aggregate = hashlib.sha256(
        b"example.py\0" + sha256.encode("ascii") + b"\n"
    ).hexdigest()
    manifest = {
        "schema_version": 1,
        "archive_id": "test.archive/1",
        "transferred_at": "2026-08-30",
        "policy": {
            "source_preservation_only": True,
            "production_import_enabled": False,
            "execution_enabled": execution_enabled,
            "installer_execution_enabled": False,
            "skill_import_enabled": False,
            "prompt_activation_enabled": False,
            "production_routing_enabled": False,
            "adaptation_required": True,
            "ui_assets_included": False,
            "reason": "Fixture source remains inert.",
        },
        "payloads": [
            {
                "payload_id": "sample",
                "donor": "fixture",
                "repository_path_at_transfer": "X:/fixture",
                "source_subpath": ".",
                "git_head_at_transfer": None,
                "dirty_tree_at_transfer": None,
                "root": "sample",
                "file_count": 1,
                "total_bytes": len(source),
                "aggregate_sha256": aggregate,
                "extensions": {".py": 1},
                "preserved_feature_families": ["fixture-behavior"],
                "current_ar_truth": "The fixture is not executable.",
            }
        ],
    }
    (archive / "source-manifests.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )
    return archive


def test_production_creative_backend_archive_is_exact_and_inert() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )

    summary = archive.summary()

    assert summary["payload_count"] == 7
    assert summary["file_count"] == 185
    assert summary["total_bytes"] == 4_881_030
    assert summary["production_import_enabled"] is False
    assert summary["execution_enabled"] is False
    assert summary["installer_execution_enabled"] is False
    assert summary["skill_import_enabled"] is False
    assert summary["prompt_activation_enabled"] is False
    assert summary["production_routing_enabled"] is False
    assert set(archive.payload_map) == {
        "omni-backend",
        "omni-skills",
        "tts-backend",
        "tts-installers",
        "tts-skills",
        "vme-ai-prompts",
        "vme-backend",
    }
    assert archive.payload_map["omni-backend"].aggregate_sha256 == (
        "4c788b49050d9b507c18c3a49198a164908247f3a3adc44feb1807322c273468"
    )
    assert archive.payload_map["vme-backend"].dirty_tree_at_transfer is True
    assert archive.payload_map["tts-backend"].aggregate_sha256 == (
        "5e0450b4a618c30f87205406d662b41462be084451611d803bd2f660e1388abd"
    )
    assert archive.payload_map["tts-installers"].git_head_at_transfer is None
    assert archive.payload_map["tts-skills"].aggregate_sha256 == (
        "3276ed8fc55fa41e3b8657c5e44f707d2f0711d7519dbac6378e461894760e1d"
    )
    assert archive.payload_map["omni-skills"].aggregate_sha256 == (
        "67300ee44dd136b3c2917d6efdcf69ce41c28dfdb469e664d61a0a414205e52c"
    )
    assert archive.payload_map["vme-ai-prompts"].aggregate_sha256 == (
        "e782f22a186d4cb6bd80e21dea9959edbba65bb5c954d4b2516c6dfe3d7d5774"
    )
    assert archive.payload_map["vme-ai-prompts"].source_subpath == "docs/ai_skills"


def test_behavioral_assets_are_metadata_only_and_filterable() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )

    markdown = archive.page(payload_id="vme-ai-prompts", extension=".md")
    scripts = archive.page(payload_id="omni-skills", extension=".py")

    assert markdown["total"] == 9
    assert scripts["total"] == 2
    for entry in (*markdown["entries"], *scripts["entries"]):
        assert entry["production_import_enabled"] is False
        assert entry["execution_enabled"] is False
        assert entry["skill_import_enabled"] is False
        assert entry["prompt_activation_enabled"] is False
        assert entry["production_routing_enabled"] is False


def test_archive_page_is_bounded_and_filterable() -> None:
    archive = DonorSourceArchive(
        REPOSITORY_ROOT / "config" / "product" / "donor-source"
    )

    page = archive.page(
        payload_id="omni-backend",
        extension=".sh",
        limit=1,
    )

    assert page["total"] == 2
    assert len(page["entries"]) == 1
    assert page["has_more"] is True
    assert page["entries"][0]["execution_enabled"] is False
    with pytest.raises(ValueError, match="limit"):
        archive.page(limit=257)
    with pytest.raises(KeyError):
        archive.page(payload_id="unknown")


def test_archive_rejects_source_tampering(tmp_path: Path) -> None:
    root = _write_fixture(tmp_path)
    DonorSourceArchive(root)
    (root / "sample" / "example.py").write_text("changed\n", encoding="utf-8")

    with pytest.raises(DonorSourceArchiveError, match="aggregate SHA-256 differs"):
        DonorSourceArchive(root)


def test_archive_rejects_any_execution_policy(tmp_path: Path) -> None:
    root = _write_fixture(tmp_path, execution_enabled=True)

    with pytest.raises(DonorSourceArchiveError, match="cannot import, execute"):
        DonorSourceArchive(root)


@pytest.mark.parametrize(
    "unsafe_key",
    (
        "skill_import_enabled",
        "prompt_activation_enabled",
        "production_routing_enabled",
    ),
)
def test_archive_rejects_behavior_import_activation_or_routing(
    tmp_path: Path,
    unsafe_key: str,
) -> None:
    root = _write_fixture(tmp_path)
    manifest_path = root / "source-manifests.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["policy"][unsafe_key] = True
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(DonorSourceArchiveError, match="activate, route"):
        DonorSourceArchive(root)


def test_archive_rejects_unmanifested_files(tmp_path: Path) -> None:
    root = _write_fixture(tmp_path)
    (root / "sample" / "extra.txt").write_text("extra", encoding="utf-8")

    with pytest.raises(DonorSourceArchiveError, match="aggregate SHA-256 differs"):
        DonorSourceArchive(root)
