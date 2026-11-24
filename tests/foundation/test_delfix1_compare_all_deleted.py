"""delfix1: comparing a checkpoint after its files were deleted shows them deleted, even all of them; a capture of
nothing, and a checkpoint that never held a file, keep today's refusal."""
import os
import shutil

import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority


def _authority(tmp_path):
    root = tmp_path / "work"
    (root / "docs").mkdir(parents=True)
    (root / "app.py").write_text("print('one')\n")
    (root / "docs" / "a_plan.md").write_text("a\n")
    (root / "docs" / "b_plan.md").write_text("b\n")
    (root / "keep.txt").write_text("kept\n")
    return root, WorkspaceExperimentAuthority(tmp_path / "copies.sqlite3", workspace_root=root,
                                              artifact_store=ProductArtifactStore(tmp_path / "files"))


@pytest.mark.parametrize("selection, remove, deleted", [
    (["app.py"], ["app.py"], ["app.py"]),                                           # the only selected file
    (["docs"], ["docs"], ["docs/a_plan.md", "docs/b_plan.md"]),                     # a whole selected folder
    (["docs/*_plan.md"], ["docs"], ["docs/a_plan.md", "docs/b_plan.md"]),           # a pattern's folder gone
    (["docs/*_plan.md"], ["docs/a_plan.md", "docs/b_plan.md"], ["docs/a_plan.md", "docs/b_plan.md"]),  # no match
    (["app.py", "docs"], ["app.py", "docs"], ["app.py", "docs/a_plan.md", "docs/b_plan.md"]),
])
def test_a_compare_with_nothing_left_shows_every_selected_file_deleted(tmp_path, selection, remove, deleted):
    root, authority = _authority(tmp_path)
    checkpoint = authority.capture_checkpoint(selection, created_by="user")
    for name in remove:
        shutil.rmtree(root / name) if (root / name).is_dir() else (root / name).unlink()
    result = authority.compare_checkpoint(checkpoint["snapshot_id"])
    assert result["deleted"] == deleted
    assert (result["added"], result["modified"], result["unchanged_count"]) == ([], [], 0)
    assert result["has_changes"] is True


def test_a_compare_with_part_deleted_still_shows_the_rest(tmp_path):
    root, authority = _authority(tmp_path)
    checkpoint = authority.capture_checkpoint(["app.py", "docs"], created_by="user")
    (root / "app.py").unlink()
    (root / "docs" / "b_plan.md").write_text("changed\n")
    result = authority.compare_checkpoint(checkpoint["snapshot_id"])
    assert (result["deleted"], result["modified"], result["unchanged_count"]) == (["app.py"], ["docs/b_plan.md"], 1)


def test_a_capture_of_a_missing_path_or_an_empty_folder_is_still_refused(tmp_path):
    root, authority = _authority(tmp_path)
    with pytest.raises(KeyError, match="does not exist in this folder"):
        authority.capture_checkpoint(["gone.py"], created_by="user")
    (root / "empty").mkdir()
    with pytest.raises(ValueError, match="selected paths contain no regular files"):
        authority.capture_checkpoint(["empty"], created_by="user")
    with pytest.raises(KeyError, match="matched nothing"):
        authority.capture_checkpoint(["docs/*.txt"], created_by="user")


def test_a_checkpoint_that_never_held_a_file_keeps_the_refusal(tmp_path):
    _root, authority = _authority(tmp_path)
    checkpoint = authority._snapshot(kind="checkpoint", selected_paths=(), created_by="user",
                                     base_checkpoint_id=None, cancel_check=None, _empty_project=True)
    assert checkpoint["files"] == []
    with pytest.raises(ValueError, match="selected paths contain no regular files"):
        authority.compare_checkpoint(checkpoint["snapshot_id"])


def _empty_folder(root):
    (root / "app.py").mkdir()


def _full_folder(root):
    (root / "app.py").mkdir()
    (root / "app.py" / "inner.py").write_text("i\n")


def _link(root):
    os.symlink("keep.txt", root / "app.py")


def _fifo(root):
    os.mkfifo(root / "app.py")


@pytest.mark.parametrize("selection", [["app.py"], ["app.py", "docs"], ["."]])
@pytest.mark.parametrize("replace, added", [(_empty_folder, []), (_full_folder, ["app.py/inner.py"])])
def test_a_file_replaced_by_a_folder_reads_as_deleted_under_every_selection(tmp_path, selection, replace, added):
    """The auditor's final rule: a folder in a file's place is a normal change; the file reads as deleted, a full
    folder's files as added, the same under every selection."""
    root, authority = _authority(tmp_path)
    checkpoint = authority.capture_checkpoint(selection, created_by="user")
    (root / "app.py").unlink()
    replace(root)
    result = authority.compare_checkpoint(checkpoint["snapshot_id"])
    assert (result["deleted"], result["added"]) == (["app.py"], added)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="links and special files as Linux makes them")
@pytest.mark.parametrize("selection", [["app.py"], ["app.py", "docs"], ["."]])
@pytest.mark.parametrize("replace, found", [(_link, "a link"), (_fifo, "a special file")])
def test_a_file_replaced_by_a_link_or_special_file_is_refused(tmp_path, selection, replace, found):
    """Only a link or a special file is refused (the scan's own refusals of them may come first)."""
    root, authority = _authority(tmp_path)
    checkpoint = authority.capture_checkpoint(selection, created_by="user")
    (root / "app.py").unlink()
    replace(root)
    with pytest.raises(ValueError) as refused:
        authority.compare_checkpoint(checkpoint["snapshot_id"])
    words = str(refused.value)
    assert any(part in words for part in (f"app.py is now {found}", "link", "special",
                                          "regular file or directory")), words


def test_a_file_under_a_folder_that_is_now_a_file_counts_as_deleted(tmp_path):
    root, authority = _authority(tmp_path)
    checkpoint = authority.capture_checkpoint(["docs"], created_by="user")
    shutil.rmtree(root / "docs")
    (root / "docs").write_text("now a file\n")
    result = authority.compare_checkpoint(checkpoint["snapshot_id"])
    assert result["deleted"] == ["docs/a_plan.md", "docs/b_plan.md"]
