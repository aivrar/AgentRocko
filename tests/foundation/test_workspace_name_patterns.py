"""Source249: copy-in takes a name pattern in the last part of a selected path, matched in that one folder."""
from pathlib import Path

import pytest

from agent_rocko import workspace_experiments as workspace_module
from .test_workspace_experiments import _authority


def _repo(workspace: Path) -> None:
    for name in ("beat_plan.md", "keyframes_plan.md", "AI_TASKLIST.md", "FULL_TASKLIST_2026.md", "README.md",
                 "deploy_key.pem"):
        (workspace / name).write_text(name + "\n", encoding="utf-8")
    (workspace / "docs").mkdir()
    (workspace / "docs" / "nested_plan.md").write_text("x\n", encoding="utf-8")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "x.js").write_text("x\n", encoding="utf-8")


def test_patterns_pick_the_matching_entries_of_one_folder(tmp_path: Path):
    authority = _authority(tmp_path)
    _repo(authority.workspace_root)
    captured = authority.capture_checkpoint(["*_plan.md", "*TASKLIST*", "README.md"], created_by="capsule/rocko")
    assert sorted(item["path"] for item in captured["files"]) == [
        "AI_TASKLIST.md", "FULL_TASKLIST_2026.md", "README.md", "beat_plan.md", "keyframes_plan.md"]  # No recursion.
    assert "left_out" not in captured or captured["left_out"]["count"] == 0


def test_an_agents_pattern_leaves_out_secrets_and_dependency_folders(tmp_path: Path):
    authority = _authority(tmp_path)
    _repo(authority.workspace_root)
    captured = authority.capture_checkpoint(["*"], created_by="capsule/rocko")
    paths = sorted(item["path"] for item in captured["files"])
    assert "deploy_key.pem" not in paths and not any(path.startswith("node_modules") for path in paths)
    assert "docs/nested_plan.md" in paths  # A matched folder is taken like a selected folder.
    assert captured["left_out"]["paths"] == ["deploy_key.pem", "node_modules"]


def test_a_pattern_matching_nothing_or_too_much_or_in_a_folder_part_is_refused(tmp_path: Path, monkeypatch):
    authority = _authority(tmp_path)
    _repo(authority.workspace_root)
    with pytest.raises(KeyError, match="matched nothing in this folder"):
        authority.capture_checkpoint(["*.toml"], created_by="capsule/rocko")
    with pytest.raises(ValueError, match="only be in the last part"):
        authority.capture_checkpoint(["d*/nested_plan.md"], created_by="capsule/rocko")
    monkeypatch.setattr(workspace_module, "MAX_WORKSPACE_PATTERN_MATCHES", 2)
    with pytest.raises(ValueError, match=r"\*\.md matched 5 entries, more than 2"):
        authority.capture_checkpoint(["*.md"], created_by="capsule/rocko")


def test_a_pattern_never_takes_a_link(tmp_path: Path):
    authority = _authority(tmp_path)
    _repo(authority.workspace_root)
    try:
        (authority.workspace_root / "link_plan.md").symlink_to(authority.workspace_root / "beat_plan.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    with pytest.raises(ValueError, match="link or reparse point"):
        authority.capture_checkpoint(["*_plan.md"], created_by="capsule/rocko")
