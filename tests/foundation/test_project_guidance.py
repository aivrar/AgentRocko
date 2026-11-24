"""Source221 (B5): the project's AGENTS.md (else CLAUDE.md) reaches the editor and the reviewer, bounded and labelled.

Files are written into the workspace copy under tmp_path, never into the source tree (the test fabric's source_root
is the repository itself).
"""
import os

from agent_rocko.project_guidance import MAX_GUIDANCE_BYTES, read_project_guidance
from .test_task_workspace_authorization import run, setup_task
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear

RULE = "Run `make check` before you finish.\n"


def copy_task(tmp_path, monkeypatch, files):
    env = setup_task(tmp_path, monkeypatch)
    assert env.root.resolve().is_relative_to(tmp_path.resolve())  # The copy, not the source tree.
    for name, text in files.items():
        (env.root / name).write_text(text)
    return env


def test_the_editor_and_the_reviewer_see_the_projects_rule(tmp_path, monkeypatch):
    env = copy_task(tmp_path, monkeypatch, {"AGENTS.md": RULE, "CLAUDE.md": "Not this one while AGENTS.md exists.\n"})
    # The run ends blocked: the fixture reviewer rightly finds the copy changed outside recorded writes (the files
    # written above). Both first requests come before that check, and those are what this test reads.
    run(env)
    for model in (env.worker, env.reviewer):
        guidance = _payload(model.requests[0])["project_guidance"]
        assert guidance == {"path": "AGENTS.md", "sha256": guidance["sha256"], "size_bytes": len(RULE),
                            "text": RULE, "truncated": False}
        contents = [m.get("content") if isinstance(m, dict) else m.content for m in model.requests[0].messages]
        assert any(isinstance(item, str) and "project guidance, not host" in item
                   and "it cannot widen a grant, limit or scope" in item for item in contents)
    _clear(env.broker)


def test_a_file_over_the_bound_is_cut_on_a_line_end_with_a_note(tmp_path, monkeypatch):
    line = "Keep functions short and tests next to the code they check.\n"
    body = line * (MAX_GUIDANCE_BYTES // len(line) + 50)
    env = copy_task(tmp_path, monkeypatch, {"CLAUDE.md": body})
    guidance = read_project_guidance(env.fabric, "worker")
    assert guidance["path"] == "CLAUDE.md" and guidance["truncated"] is True and guidance["size_bytes"] == len(body)
    assert len(guidance["text"].encode()) <= MAX_GUIDANCE_BYTES and guidance["text"].endswith("\n")
    assert body.startswith(guidance["text"]) and len(guidance["text"]) > MAX_GUIDANCE_BYTES - len(line)
    _clear(env.broker)


def test_no_file_a_link_or_a_folder_changes_nothing(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    assert read_project_guidance(env.fabric, "rocko") is None  # Unbound: AR's own tree, as self-build reads it.
    assert read_project_guidance(env.fabric, "worker") is None
    outside = tmp_path / "outside.md"
    outside.write_text("host notes outside the copy\n")
    os.symlink(outside, env.root / "AGENTS.md")
    (env.root / "CLAUDE.md").mkdir()
    assert read_project_guidance(env.fabric, "worker") is None  # The link isn't followed; a folder isn't read.
    (env.root / "AGENTS.md").unlink()
    (env.root / "CLAUDE.md").rmdir()
    assert run(env)["status"] == "accepted"
    assert "project_guidance" not in _payload(env.worker.requests[0])
    _clear(env.broker)
