"""Source287: another volume mounted in the state root is never opened, and a run that is already incomplete after the
top-level pass stops there. The live failure: model storage mounted on component-pack-views and content.
Where the volume sits decides the count: a place that can hold references that was not read makes it partial."""
import os
import shutil
import subprocess

import pytest

from agent_rocko import harness_retention_preview as preview
from agent_rocko.harness_retention_preview import FOLDERS, NEVER, OTHER_VOLUME, PACK_STORAGE, retention_preview

from .test_retention_preview import B, E, _orphans, _state


def _watch(monkeypatch):
    """Every file the preview opens and every directory it lists."""
    opened, listed = [], []
    real_tokens, real_scandir = preview._tokens, os.scandir

    def tokens(path, relative, out, budget, known):
        opened.append(str(path))
        return real_tokens(path, relative, out, budget, known)

    def scandir(path="."):
        listed.append(str(path))
        return real_scandir(path)

    monkeypatch.setattr(preview, "_tokens", tokens)
    monkeypatch.setattr(preview.os, "scandir", scandir)
    return opened, listed


def _mountinfo(tmp_path, *points):
    lines = [f"36 25 0:3{index} / {point.replace(' ', chr(92) + '040')} rw,relatime shared:1 - ext4 /dev/sdz rw"
             for index, point in enumerate(points)]
    (tmp_path.parent / "mountinfo").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path.parent / "mountinfo"


def _names_b(folder):
    """A store inside the folder that names B (live, if it were read)."""
    (folder / "inner").mkdir(parents=True, exist_ok=True)
    (folder / "inner/names-b.sqlite3").write_bytes(B.encode())


def _untouched(opened, listed, folder):
    return not [path for path in opened + listed if path.startswith(str(folder))]


def test_model_and_pack_storage_is_registered_never_read_and_the_count_stays_whole(tmp_path, monkeypatch):
    """The live shape: both folders hold the pack store, mounted or not. They were registered empty_ok, which was wrong."""
    artifacts = _state(tmp_path)
    for name in ("component-pack-views", "content"):
        _names_b(tmp_path / name)
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "complete" and result["incomplete_reasons"] == []
    assert FOLDERS["component-pack-views"] == FOLDERS["content"] == (NEVER, PACK_STORAGE)
    for name in ("component-pack-views", "content"):
        assert {"folder": name, "reason": PACK_STORAGE} in result["never_read"]
        assert _untouched(opened, listed, tmp_path / name)
    assert result["orphans"]["scope"] == "every folder"


def test_a_mount_on_an_empty_registered_folder_is_never_opened_and_the_count_stays_whole(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    workflows = tmp_path / "workflows"  # registered empty_ok; here another volume holding a store that names B
    _names_b(workflows)
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(workflows), "/with space/x"))
    assert result["status"] == "complete" and result["incomplete_reasons"] == []
    assert {"folder": "workflows", "reason": OTHER_VOLUME} in result["never_read"]
    assert result["orphans"]["scope"] == "every folder"  # registered as holding nothing: not harness storage
    assert _orphans(result) == {B, E}
    assert _untouched(opened, listed, workflows)


@pytest.mark.parametrize("folder", ["jobs", "output", "backups"], ids=["scan", "walk", "copies"])
def test_a_mount_on_a_read_folder_is_never_opened_and_makes_the_count_partial(tmp_path, monkeypatch, folder):
    """Pre-mortem 11:41Z: skipping a place that can hold references and calling the count whole would report live
    blobs as freeable."""
    artifacts = _state(tmp_path)
    _names_b(tmp_path / folder)
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(tmp_path / folder)))
    assert result["status"] == "complete"
    assert {"folder": folder, "reason": OTHER_VOLUME} in result["not_read"]
    assert folder not in {row["folder"] for row in result["never_read"]}
    assert result["orphans"]["scope"] == "partial"
    assert _untouched(opened, listed, tmp_path / folder)


def test_the_mount_table_undoes_its_escapes(tmp_path):
    table = _mountinfo(tmp_path, "/var/lib/agent rocko/content")
    assert "/var/lib/agent rocko/content" in preview._mount_points(table)
    assert preview._mount_points(tmp_path / "missing") == set()


def test_an_unregistered_mounted_folder_is_listed_partial_and_not_walked(tmp_path, monkeypatch):
    # storage1: listed as not recognised, with no size (another volume is never entered); the totals are partial.
    artifacts = _state(tmp_path)
    (tmp_path / "new-volume/deep").mkdir(parents=True)
    (tmp_path / "new-volume/deep/store.sqlite3").write_bytes(B.encode())
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(tmp_path / "new-volume")))
    assert result["incomplete_reasons"] == [] and result["orphans"]["scope"] == "partial"
    assert result["not_recognised"] == [dict(name="new-volume", kind="folder", bytes=None, size_complete=False,
                                             what=f"{preview.NOT_RECOGNISED}; {OTHER_VOLUME}")]
    assert _untouched(opened, listed, tmp_path / "new-volume")


@pytest.mark.parametrize("make", [  # storage1: an unregistered folder no longer stops the run; a link still does.
    lambda root: os.symlink(root / "resources", root / "resources-link"),
], ids=["link"])
def test_an_incomplete_top_level_stops_before_reading_anything(tmp_path, monkeypatch, make):
    artifacts = _state(tmp_path)
    make(tmp_path)
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts)
    assert result["status"] == "incomplete" and result["incomplete_reasons"]
    assert opened == []  # no store, blob or closure file was read
    assert listed == [str(tmp_path)] + ([str(tmp_path / "workflows")] if (tmp_path / "workflows").exists() else [])
    assert result["orphans"] is None and result["copies"] == [] and result["checked"]["bytes_read"] == 0


def test_a_mounted_shard_in_the_blob_store_makes_the_run_incomplete_before_reading(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    shard = artifacts / "blobs/sha256" / B[:2]
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(shard)))
    assert result["status"] == "incomplete"
    assert result["incomplete_reasons"] == [f"another volume is mounted in the blob store: blobs/sha256/{B[:2]}"]
    assert opened == [] and _untouched([], listed, shard)
    assert result["orphans"] is None and result["blobs"] is None


@pytest.mark.parametrize("kind,folder", [("bind", "workflows"), ("tmpfs", "workflows"), ("bind", "jobs")])
def test_a_real_mount_on_a_registered_folder_is_never_opened(tmp_path, monkeypatch, kind, folder):
    """A real mount in the distro test copy: a bind mount from the same device (only the mount table shows it) and a
    tmpfs (another device). On an empty_ok folder the count stays whole; on a scan folder it is partial."""
    if os.geteuid() != 0 or shutil.which("mount") is None:
        pytest.skip("mounting needs root and mount(8); the distro test copy has both")
    artifacts = _state(tmp_path)
    target, source = tmp_path / folder, tmp_path.parent / f"elsewhere-{kind}-{folder}"
    target.mkdir()
    source.mkdir(exist_ok=True)
    _names_b(source)
    command = ["mount", "--bind", str(source), str(target)] if kind == "bind" else ["mount", "-t", "tmpfs", "tmpfs", str(target)]
    subprocess.run(command, check=True, timeout=30)
    try:
        if kind == "tmpfs":
            _names_b(target)
        assert os.stat(target).st_dev == os.stat(tmp_path).st_dev or kind == "tmpfs"
        opened, listed = _watch(monkeypatch)
        result = retention_preview(tmp_path, artifacts)
        assert result["status"] == "complete"
        row = {"folder": folder, "reason": OTHER_VOLUME}
        if folder == "workflows":
            assert row in result["never_read"] and result["orphans"]["scope"] == "every folder"
        else:
            assert row in result["not_read"] and result["orphans"]["scope"] == "partial"
        assert B in _orphans(result)
        assert _untouched(opened, listed, target)
    finally:
        subprocess.run(["umount", "-l", str(target)], check=False, timeout=30)


def test_a_volume_mounted_inside_a_read_folder_is_skipped_and_makes_the_count_partial(tmp_path, monkeypatch):
    artifacts = _state(tmp_path)
    inner = tmp_path / "output/attached"  # output is a walk folder
    inner.mkdir(parents=True)
    (inner / "names-b.txt").write_bytes(B.encode())
    (tmp_path / "output/own.txt").write_bytes(b"nothing")
    opened, listed = _watch(monkeypatch)
    result = retention_preview(tmp_path, artifacts, mountinfo=_mountinfo(tmp_path, str(inner)))
    assert result["status"] == "complete"
    assert {"folder": "output/attached", "reason": OTHER_VOLUME} in result["not_read"]
    # B is named only inside the unread volume: it may be listed, but never under a whole count.
    assert result["orphans"]["scope"] == "partial"
    assert str(tmp_path / "output/own.txt") in opened
    assert _untouched(opened, listed, inner)


def test_without_the_mount_table_another_device_is_still_never_opened(tmp_path, monkeypatch):
    """The device comparison is the fallback when the mount table can't be read (another OS, a restricted /proc)."""
    if os.geteuid() != 0 or shutil.which("mount") is None:
        pytest.skip("mounting needs root and mount(8); the distro test copy has both")
    artifacts = _state(tmp_path)
    target = tmp_path / "jobs"
    target.mkdir()
    subprocess.run(["mount", "-t", "tmpfs", "tmpfs", str(target)], check=True, timeout=30)
    try:
        _names_b(target)
        opened, listed = _watch(monkeypatch)
        result = retention_preview(tmp_path, artifacts, mountinfo=tmp_path.parent / "no-mount-table")
        assert result["status"] == "complete"
        assert {"folder": "jobs", "reason": OTHER_VOLUME} in result["not_read"]
        assert result["orphans"]["scope"] == "partial"
        assert _untouched(opened, listed, target)
    finally:
        subprocess.run(["umount", "-l", str(target)], check=False, timeout=30)
