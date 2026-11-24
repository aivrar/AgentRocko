"""A real localized edit identifies a readable source-line boundary precisely."""
import pytest

from agent_rocko import workspace_file_edits as edits
from .test_workspace_file_edits import fixture, read, write


@pytest.mark.parametrize("body,find,replacement,line,expected", [
    ("unchanged\n" * 79 + "setup before\nfooter\n", "before", "after", 80, "setup after\n"),
    ("first\nbefore\nlast\n", "before", "after", 2, "after\n"),
    ("first\r\nbefore\r\nlast\r\n", "before", "after", 2, "after\r\n"),
    ("first\rbefore\rlast\r", "before", "after", 2, "after\r"),
    ("first\v\f\u2028before\nlast\n", "before", "after", 1, "first\v\f\u2028after\n"),
    ("first\nremove\nlast\n", "remove\n", "", 2, "last\n"),
    ("remove", "remove", "", 1, ""),
    ("first\nbefore\nlast\n", "before", "after\nsecond", 2, "after\n"),
    ("first\r\nbefore\r\n", "\n", "", 2, "before\r\n"),
])
def test_edit_hint_matches_the_actual_saved_line_reader(tmp_path, body, find, replacement, line, expected):
    # The CRLF-boundary case needs a unique match, like every real replacement.
    if find == "\n":
        body = "first\r\nbefore\r"
        expected = "before\r"
    fabric, authority = fixture(tmp_path)
    original = (fabric.source_root / "pyproject.toml").read_bytes()
    created = write(fabric, authority, "changed.txt", None, body)
    saved = edits.replace_text(authority, fabric, "project-copy", "changed.txt",
        principal_id="user", expected_sha256=created["sha256"], find=find, replacement=replacement)
    hint = saved["read_back_hint"]
    assert hint["expected_file_sha256"] == saved["sha256"]
    assert hint["capability_id"] == "workspaces.read"
    request = hint["request"]
    assert request == dict(action="experiment_file", experiment_id="project-copy", path="changed.txt", start_line=line, line_count=1)
    observed = edits.read_file(authority, fabric, request["experiment_id"], request["path"],
        principal_id="user", start_line=request["start_line"], line_count=request["line_count"])
    assert observed["content"] == expected and observed["sha256"] == saved["sha256"]
    assert read(fabric, authority, "changed.txt")["content"] == body.replace(find, replacement, 1)
    assert "not complete-file verification" in hint["coverage"]
    assert (fabric.source_root / "pyproject.toml").read_bytes() == original
    # The hint is data. It cannot bypass the normal copy permission check.
    with pytest.raises(PermissionError):
        edits.read_file(authority, fabric, "project-copy", "changed.txt",
            principal_id="unrelated-user", start_line=line, line_count=1)
