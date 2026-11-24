from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import (
    MAX_HARNESS_ARTIFACT_BYTES,
    ImmutableHarnessArtifactStore,
    inspect_repository,
)


@pytest.mark.parametrize("size", [True, -1, 0, MAX_HARNESS_ARTIFACT_BYTES + 1])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_artifact_read_rejects_invalid_size_before_allocation(tmp_path, size):
    store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    artifact = store.put_text("saved")
    with pytest.raises(ValueError, match="integrity"):
        store.read(replace(artifact, size_bytes=size))


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_oversized_corrupt_blob_is_rejected_without_reading_its_body(tmp_path, monkeypatch):
    store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    artifact = store.put_text("saved")
    target = store.root / artifact.relative_path
    with target.open("r+b") as stream:
        stream.truncate(32 * 1024 * 1024)
    # The former read_bytes path would allocate the whole corrupt file.
    monkeypatch.setattr(type(target), "read_bytes", lambda *_: pytest.fail("Unbounded read"))
    with pytest.raises(ValueError, match="integrity"):
        store.read(artifact)
    with pytest.raises(ValueError, match="integrity"):
        store.put_text("saved")


@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_content_addressed_artifact_is_idempotent_and_verified(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path / "artifacts")
    first = store.put_text("verified output")
    second = store.put_text("verified output")

    assert first == second
    assert first.artifact_id == f"sha256:{first.sha256}"
    assert store.read(first) == b"verified output"
    target = store.root / first.relative_path
    target.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="integrity"):
        store.read(first)


def test_repository_inspection_is_bounded_sorted_and_read_only(tmp_path):
    repository = tmp_path / "repository"
    (repository / "src").mkdir(parents=True)
    (repository / "src" / "b.py").write_text("print('b')\n", encoding="utf-8")
    (repository / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    (repository / ".git").mkdir()
    (repository / ".git" / "secret").write_text("hidden", encoding="utf-8")

    before = sorted(path.relative_to(repository) for path in repository.rglob("*"))
    inspection = json.loads(inspect_repository(repository, ("src",)))
    after = sorted(path.relative_to(repository) for path in repository.rglob("*"))

    assert before == after
    assert [item["path"] for item in inspection["files"]] == ["src/a.py", "src/b.py"]
    assert all(item["sha256"] for item in inspection["files"])
    assert inspection["requested_paths"] == ["src"]


def test_repository_inspection_refuses_escape_and_symlink(tmp_path):
    repository = tmp_path / "repository"
    repository.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    with pytest.raises(ValueError, match="traversal"):
        inspect_repository(repository, ("../outside.txt",))

    link = repository / "linked.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are unavailable")
    with pytest.raises(ValueError, match="symlink"):
        inspect_repository(repository, ("linked.txt",))
