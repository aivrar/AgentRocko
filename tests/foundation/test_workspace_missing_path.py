"""Source280: a missing workspace path reaches the model in workspace terms: the relative path, the deepest part
that exists, and the tool that lists what is there. Never an OS error or a host path. The reference audit still
reads a missing reference as missing, inside a private copy too."""
import pytest

from agent_rocko.mediated_tool_builtin import (WorkspacePathMissing, repository_file_hash, repository_local_ref_audit,
                                               repository_manifest, repository_read_range, repository_search)
from agent_rocko.mediated_tool_contracts import MediatedToolContext


def _tool(root):
    return MediatedToolContext(root, "op", "work", "invoke", "lease", 1, 1)


CALLS = {
    "read_range": lambda tool, path: repository_read_range(tool, {"path": path, "start_line": 1, "line_count": 5}),
    "file_hash": lambda tool, path: repository_file_hash(tool, {"path": path}),
    "manifest": lambda tool, path: repository_manifest(tool, {"path": path, "max_files": 10, "max_depth": 1}),
    "search": lambda tool, path: repository_search(tool, {"path": path, "query": "x", "max_results": 5},
                                                   allow_file_root=True),
}


@pytest.mark.parametrize("tool_name", sorted(CALLS))
def test_a_missing_path_names_what_exists_and_never_the_host_path(tmp_path, tool_name):
    (tmp_path / "src").mkdir()
    with pytest.raises(WorkspacePathMissing) as caught:
        CALLS[tool_name](_tool(tmp_path), "src/bloggen/page.py")
    text = str(caught.value)
    assert text.startswith("src/bloggen/page.py does not exist in this workspace; src exists.")
    assert "repository.manifest" in text and str(tmp_path) not in text and "Errno" not in text


def test_a_path_through_a_file_is_missing_not_an_os_error(tmp_path):
    (tmp_path / "notes.txt").write_text("text")
    with pytest.raises(WorkspacePathMissing) as caught:
        CALLS["read_range"](_tool(tmp_path), "notes.txt/inner.py")
    assert str(caught.value).startswith(
        "notes.txt/inner.py does not exist in this workspace; notes.txt exists (a file, not a folder).")


def test_nothing_of_the_path_exists(tmp_path):
    with pytest.raises(WorkspacePathMissing) as caught:
        CALLS["search"](_tool(tmp_path), "bloggen")
    assert str(caught.value).startswith("bloggen does not exist in this workspace. List what is there")


@pytest.mark.parametrize("private", [False, True])
def test_the_reference_audit_still_reads_a_missing_reference_as_missing(tmp_path, private):
    root = tmp_path / "harness" / "private-workspaces" / "copy" if private else tmp_path / "site"
    root.mkdir(parents=True)
    (root / "index.html").write_text('<a href="gone.html">gone</a><img src="here.png">', encoding="utf-8")
    (root / "here.png").write_bytes(b"png")
    result = repository_local_ref_audit(_tool(root), {"path": ".", "max_files": 10})
    assert result["missing"] == [{"from": "index.html", "ref": "gone.html", "reason": "missing"}]
