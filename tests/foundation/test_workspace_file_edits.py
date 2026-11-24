import hashlib

import pytest

from agent_rocko import workspace_file_edits as edits
from agent_rocko.workspace_commands import _execution
from agent_rocko.workspace_session_bindings import session_binding
from agent_rocko.workspace_experiments import (
    WorkspaceExperimentConflict,
    WorkspaceExperimentCancellationError,
)
from .test_workspace_session_release import _fork_fixture, archive
from .test_conversation_branches import invoke


def fixture(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    authority = fabric.workspace_experiments
    return fabric, authority


def read(fabric, authority, path):
    return edits.read_file(authority, fabric, "project-copy", path, principal_id="user")


def write(fabric, authority, path, sha, content, **kwargs):
    return edits.write_file(
        authority,
        fabric,
        "project-copy",
        path,
        principal_id="user",
        expected_sha256=sha,
        content=content,
        **kwargs,
    )


def test_new_file_parents_edit_replay_delete_and_original_checkpoint_are_separate(
    tmp_path,
):
    fabric, authority = fixture(tmp_path)
    original = (fabric.source_root / "pyproject.toml").read_bytes()
    before = read(fabric, authority, "pyproject.toml")
    changed = write(
        fabric, authority, "pyproject.toml", before["sha256"], "# copied project\n"
    )
    assert changed["sha256"] == hashlib.sha256(b"# copied project\n").hexdigest()
    assert write(
        fabric, authority, "pyproject.toml", before["sha256"], "# copied project\n"
    )["replayed"]
    assert (fabric.source_root / "pyproject.toml").read_bytes() == original
    new = read(fabric, authority, "package/deep/example.py")
    assert new["exists"] is False and new["sha256"] is None
    created = write(fabric, authority, new["path"], None, 'print("new copy code")\n')
    assert read(fabric, authority, new["path"])["sha256"] == created["sha256"]
    assert write(fabric, authority, new["path"], created["sha256"], None)["deleted"]
    assert not read(fabric, authority, new["path"])["exists"]
    assert write(fabric, authority, new["path"], created["sha256"], None)["replayed"]
    binding = session_binding(authority, "branch")
    from agent_rocko.workspace_materialization import read_experiment

    receipt = read_experiment(authority, binding["experiment_id"])
    snapshot = authority.get_snapshot(receipt["checkpoint_id"])
    assert snapshot["files"][0]["sha256"] == hashlib.sha256(original).hexdigest()


@pytest.mark.parametrize(
    "path",
    [
        "../escape.py",
        "/absolute.py",
        "C:/host.py",
        "bad/../escape.py",
        ".git/config",
        "pyproject.toml/nested",
    ],
)
def test_edit_rejects_escape_and_invalid_parents_without_mutation(tmp_path, path):
    fabric, authority = fixture(tmp_path)
    with pytest.raises(ValueError):
        write(fabric, authority, path, None, "bad")
    assert not (tmp_path / "escape.py").exists()


def test_stale_cancelled_busy_and_archived_writes_preserve_files(tmp_path):
    fabric, authority = fixture(tmp_path)
    original = read(fabric, authority, "pyproject.toml")
    with pytest.raises(WorkspaceExperimentConflict, match="changed"):
        write(fabric, authority, "pyproject.toml", "0" * 64, "wrong")
    with pytest.raises(WorkspaceExperimentCancellationError):
        write(
            fabric,
            authority,
            "pyproject.toml",
            original["sha256"],
            "cancelled",
            cancel_check=lambda: True,
        )
    with _execution(fabric, "project-copy"):
        with pytest.raises(WorkspaceExperimentConflict, match="active"):
            write(fabric, authority, "pyproject.toml", original["sha256"], "busy")
    archive(fabric, "branch")
    with pytest.raises(WorkspaceExperimentConflict, match="not live"):
        write(fabric, authority, "pyproject.toml", original["sha256"], "archived")
    assert read(fabric, authority, "pyproject.toml") == original


def test_failed_publication_rolls_back_new_empty_parents_and_staging(
    tmp_path, monkeypatch
):
    fabric, authority = fixture(tmp_path)

    def fail(*args):
        raise OSError("publication fixture failure")

    monkeypatch.setattr(edits.os, "replace", fail)
    with pytest.raises(OSError, match="fixture failure"):
        write(fabric, authority, "new/parents/test.py", None, "x=1\n")
    assert not (fabric.capsule_workspace_root("branch") / "new").exists()
    assert not (fabric.capsule_workspace_root("branch").parent / '.workspace-edit.pending').exists()


def test_interrupted_edit_is_bounded_owned_and_included_in_reviewed_cleanup(tmp_path):
    from agent_rocko.workspace_materialization import experiment_cleanup_review, remove_experiment
    from .test_workspace_session_release import release
    fabric, authority = fixture(tmp_path)
    root = fabric.capsule_workspace_root('branch')
    original = read(fabric, authority, 'pyproject.toml')
    staging = root.parent / '.workspace-edit.pending'
    staging.write_text('unpublished prior edit', encoding='utf-8')
    assert read(fabric, authority, 'pyproject.toml') == original
    write(fabric, authority, 'new.py', None, 'print(1)\n')
    assert not staging.exists()
    staging.write_bytes(b'x' * edits.MAX_EDIT_BYTES)
    with pytest.raises(WorkspaceExperimentConflict, match='retained'):
        experiment_cleanup_review(authority, 'project-copy')
    archive(fabric, 'branch')
    review = release(fabric)
    release(fabric, review_sha256=review['review_sha256'])
    cleanup = experiment_cleanup_review(authority, 'project-copy')
    assert cleanup['reclaimable_bytes'] >= edits.MAX_EDIT_BYTES
    remove_experiment(authority, 'project-copy', review_sha256=cleanup['review_sha256'])
    assert not staging.exists() and not root.exists()
    assert (fabric.source_root / 'pyproject.toml').read_text() == original['content']


def test_capacity_refuses_new_files_before_creating_folders(tmp_path, monkeypatch):
    fabric, authority = fixture(tmp_path)
    monkeypatch.setattr(edits, "MAX_WORKSPACE_SNAPSHOT_FILES", 1)
    with pytest.raises(ValueError, match="capacity"):
        write(fabric, authority, "new/test.py", None, "print(1)")
    assert not (fabric.capsule_workspace_root("branch") / "new").exists()


def test_bounded_line_read_and_unique_replacement_preserve_unseen_content(tmp_path):
    fabric, authority = fixture(tmp_path)
    body = "first line\nchange this line\nlast line\n"
    write(fabric, authority, "small.py", None, body)
    selected = edits.read_file(
        authority,
        fabric,
        "project-copy",
        "small.py",
        principal_id="user",
        start_line=2,
        line_count=1,
    )
    assert selected["content"] == "change this line\n" and not selected["full_content"]
    changed = edits.replace_text(
        authority,
        fabric,
        "project-copy",
        "small.py",
        principal_id="user",
        expected_sha256=selected["sha256"],
        find=selected["content"],
        replacement="changed line\n",
    )
    assert (
        read(fabric, authority, "small.py")["content"]
        == "first line\nchanged line\nlast line\n"
    )
    with pytest.raises(WorkspaceExperimentConflict):
        edits.replace_text(
            authority,
            fabric,
            "project-copy",
            "small.py",
            principal_id="user",
            expected_sha256=selected["sha256"],
            find="last",
            replacement="stale",
        )
    with pytest.raises(ValueError, match="exactly once"):
        edits.replace_text(
            authority,
            fabric,
            "project-copy",
            "small.py",
            principal_id="user",
            expected_sha256=changed["sha256"],
            find="line",
            replacement="ambiguous",
        )


def test_scoped_model_file_actions_read_small_context_and_patch_only_the_copy(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal,
        ApplicationServiceContext,
        build_application_service_registry,
    )
    from agent_rocko.workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings,
    )

    fabric, authority = fixture(tmp_path)
    services = build_application_service_registry(
        build_workspace_experiment_application_service_bindings(
            authority, fabric=fabric
        )
    )
    context = ApplicationServiceContext(
        "edit",
        ApplicationPrincipal.internal(
            "capsule/branch", ("workspaces:read", "workspaces:manage")
        ),
    )
    payload = {
        "action": "experiment_file_write",
        "experiment_id": "project-copy",
        "path": "source/example.py",
        "expected_sha256": None,
        "content": "unchanged\nvalue=1\ntrailer\n",
    }
    saved = services.invoke("workspaces.manage", context, payload)
    assert saved.ok, saved
    selected = services.invoke(
        "workspaces.read",
        context,
        {
            "action": "experiment_file",
            "experiment_id": "project-copy",
            "path": payload["path"],
            "start_line": "2",
            "line_count": "1",
        },
    )
    assert selected.ok and selected.result["content"] == "value=1\n", selected
    updated = services.invoke(
        "workspaces.manage",
        context,
        {
            "action": "experiment_file_replace",
            "experiment_id": "project-copy",
            "path": payload["path"],
            "expected_sha256": selected.result["sha256"],
            "find": "value=1",
            "replacement": "value=2",
        },
    )
    assert updated.ok, updated
    assert (
        read(fabric, authority, payload["path"])["content"]
        == "unchanged\nvalue=2\ntrailer\n"
    )
