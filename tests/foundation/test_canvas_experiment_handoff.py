"""Exact owned-copy handoff through existing Canvas and immutable artifacts."""

import hashlib
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, build_application_service_registry
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.workspace_commands import _execution
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority, WorkspaceExperimentConflict
from .test_canvas_application_services import _context
from .test_workspace_file_edits import fixture, write
from .test_workspace_session_release import archive, release


def setup(tmp_path, *, principal_id="user", composed=True):
    fabric, workspace = fixture(tmp_path)
    root = fabric.capsule_workspace_root("branch")
    (root / "finished.py").write_bytes(b"def calculate(a, b):\n    return a + b\n")
    (workspace.workspace_root / "finished.py").write_bytes(b"raise NotImplementedError\n")
    canvas = CanvasAuthority(tmp_path / "canvas.sqlite3", artifact_store=workspace.artifact_store)
    created = canvas.create(owner_capsule_id=principal_id, session_id="session", name="Result",
                            command_id="create", principal_id=principal_id, canvas_id="result")
    context = replace(_context(), principal=ApplicationPrincipal.internal(principal_id,
        ("canvases:read", "canvases:manage", "workspaces:read", "workspaces:manage")))
    registry = build_application_service_registry(build_canvas_application_service_bindings(
        canvas, workspace=workspace, fabric=fabric if composed else None))
    request = {"action": "attach", "canvas_id": "result", "command_id": "publish",
        "node_id": "finished", "expected_revision": created.revision,
        "expected_change_token": created.change_token, "experiment_id": "project-copy",
        "workspace_path": "finished.py", "expected_sha256": hashlib.sha256((root / "finished.py").read_bytes()).hexdigest()}
    return fabric, workspace, root, canvas, context, registry, request


def inspect(registry, context, **changes):
    return registry.invoke("canvases.read", context, {"action": "inspect_workspace_file",
        "canvas_id": "result", "experiment_id": "project-copy", "path": "finished.py", **changes})


def test_exact_copy_bytes_are_attached_and_replayed_without_source_or_live_copy(tmp_path):
    fabric, workspace, root, canvas, context, registry, request = setup(tmp_path)
    original = (workspace.workspace_root / "finished.py").read_bytes()
    copied = (root / "finished.py").read_bytes()
    reviewed = inspect(registry, context)
    assert reviewed.ok, reviewed.as_dict()
    assert reviewed.result["experiment_id"] == "project-copy"
    assert reviewed.result["sha256"] == request["expected_sha256"]
    assert workspace.artifact_store.get(reviewed.result["artifact_id"]) is None
    attached = registry.invoke("canvases.manage", context, request)
    assert attached.ok, attached.as_dict()
    assert attached.result["experiment_id"] == "project-copy"
    assert attached.result["content_exposed_as_path"] is False
    artifact = workspace.artifact_store.verify(attached.result["artifact_id"])
    assert b"".join(workspace.artifact_store.iter_verified_range(artifact)) == copied
    node = canvas.read("result", principal_id="user").as_dict()["nodes"][0]
    assert node["annotation"] == "Workspace copy project-copy: finished.py"
    assert node["provenance_labels"] == ["workspace-copy", "workspace-file"]
    assert (workspace.workspace_root / "finished.py").read_bytes() == original
    assert (root / "finished.py").read_bytes() == copied
    archive(fabric, "branch")
    review = release(fabric)
    release(fabric, review_sha256=review["review_sha256"])
    (root / "finished.py").unlink()
    replay = registry.invoke("canvases.manage", context, request)
    assert replay.ok and replay.result["replayed"] and replay.result["revision"] == 2
    switched = registry.invoke("canvases.manage", context, {**request, "experiment_id": "different-copy"})
    assert switched.status == 409


def test_foreign_copy_and_missing_composition_cannot_publish(tmp_path):
    _, workspace, _, canvas, context, registry, request = setup(tmp_path, principal_id="intruder")
    assert inspect(registry, context).status == 403
    assert registry.invoke("canvases.manage", context, request).status == 403
    assert canvas.read("result", principal_id="intruder").revision == 1
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None
    disconnected = build_application_service_registry(build_canvas_application_service_bindings(canvas, workspace=workspace))
    assert inspect(disconnected, context).status == 409
    assert disconnected.invoke("canvases.manage", context, request).status == 409


def test_stale_hash_and_busy_copy_fail_without_publication_and_release_lock(tmp_path):
    fabric, workspace, root, canvas, context, registry, request = setup(tmp_path)
    with _execution(fabric, "project-copy"):
        assert inspect(registry, context).status == 409
        assert registry.invoke("canvases.manage", context, request).status == 409
    (root / "finished.py").write_bytes(b"changed after inspection\n")
    assert registry.invoke("canvases.manage", context, request).status == 409
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None
    assert canvas.read("result", principal_id="user").revision == 1
    current = inspect(registry, context)
    assert current.ok
    # This proves the failed capture released the copy's execution ownership.
    write(fabric, workspace, "finished.py", current.result["sha256"], "replacement\n")


def test_capture_excludes_copy_edits_and_stale_canvas_never_reads_copy(tmp_path, monkeypatch):
    fabric, workspace, _, canvas, context, registry, request = setup(tmp_path)
    original = WorkspaceExperimentAuthority.capture_artifact_file
    observed = []

    def capture(selected, *args, **kwargs):
        observed.append(selected.workspace_root)
        with pytest.raises(WorkspaceExperimentConflict, match="active execution"):
            write(fabric, workspace, "finished.py", request["expected_sha256"], "interleaved")
        return original(selected, *args, **kwargs)

    monkeypatch.setattr(WorkspaceExperimentAuthority, "capture_artifact_file", capture)
    assert registry.invoke("canvases.manage", context, {**request, "expected_revision": 2}).status == 409
    assert observed == []
    assert registry.invoke("canvases.manage", context, request).ok
    assert observed == [fabric.capsule_workspace_root("branch")]
    assert canvas.read("result", principal_id="user").revision == 2


@pytest.mark.parametrize("path", ["../finished.py", "/finished.py", "C:/finished.py", "./finished.py", "folder//file"])
def test_copy_handoff_rejects_escape_paths(tmp_path, path):
    _, _, _, _, context, registry, request = setup(tmp_path)
    assert inspect(registry, context, path=path).status == 400
    assert registry.invoke("canvases.manage", context, {**request, "workspace_path": path}).status == 400


@pytest.mark.parametrize("experiment_id", [None, "", "bad id"])
def test_copy_identity_is_explicit_and_valid(tmp_path, experiment_id):
    _, _, _, _, context, registry, request = setup(tmp_path)
    assert inspect(registry, context, experiment_id=experiment_id).status == 400
    assert registry.invoke("canvases.manage", context, {**request, "experiment_id": experiment_id}).status == 400


def test_copy_selection_requires_path_and_workspace_scopes(tmp_path):
    _, _, _, canvas, context, registry, request = setup(tmp_path)
    artifact_only = {key: value for key, value in request.items() if key not in {"workspace_path", "expected_sha256"}}
    artifact_only["artifact_id"] = "sha256:" + request["expected_sha256"]
    assert registry.invoke("canvases.manage", context, artifact_only).status == 400
    for scope, capability, payload in [
        ("workspaces:read", "canvases.read", {"action": "inspect_workspace_file", "canvas_id": "result", "path": "finished.py", "experiment_id": "project-copy"}),
        ("workspaces:manage", "canvases.manage", request),
    ]:
        limited = replace(context, principal=ApplicationPrincipal.internal("user", tuple(s for s in context.principal.scopes if s != scope)))
        assert registry.invoke(capability, limited, payload).status == 403
    assert canvas.read("result", principal_id="user").revision == 1


def test_released_binding_and_cancelled_capture_never_fall_back_to_source(tmp_path):
    fabric, workspace, _, canvas, context, registry, request = setup(tmp_path)
    cancelled = replace(context, cancel_event=_context(cancelled=True).cancel_event)
    assert inspect(registry, cancelled).status == 409
    assert registry.invoke("canvases.manage", cancelled, request).status == 409
    archive(fabric, "branch")
    review = release(fabric)
    release(fabric, review_sha256=review["review_sha256"])
    assert inspect(registry, context).status == 409
    assert registry.invoke("canvases.manage", context, request).status == 409
    assert canvas.read("result", principal_id="user").revision == 1
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None


def test_cancellation_during_capture_releases_copy_owner_without_publishing(tmp_path, monkeypatch):
    fabric, workspace, _, canvas, context, registry, request = setup(tmp_path)
    original = WorkspaceExperimentAuthority.capture_artifact_file

    def cancel_during_capture(selected, *args, **kwargs):
        context.cancel_event.set()
        return original(selected, *args, **kwargs)

    monkeypatch.setattr(WorkspaceExperimentAuthority, "capture_artifact_file", cancel_during_capture)
    result = registry.invoke("canvases.manage", context, request)
    assert result.status == 409 and result.error_code == "canvases.cancelled"
    assert canvas.read("result", principal_id="user").revision == 1
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None
    context.cancel_event.clear()
    write(fabric, workspace, "finished.py", request["expected_sha256"], "still editable\n")


def test_missing_copy_and_unbound_opaque_id_never_use_base_file(tmp_path):
    _, workspace, root, canvas, context, registry, request = setup(tmp_path)
    # Copy IDs are opaque and hashed by materialization, never path fragments.
    assert inspect(registry, context, experiment_id="../copy").status == 409
    removed = root.with_name("removed-copy")
    root.rename(removed)
    for result in (inspect(registry, context), registry.invoke("canvases.manage", context, request)):
        assert result.status == 409
        assert result.error_code == "canvases.conflict"
        assert result.error_message == "Workspace copy files are unavailable"
    assert canvas.read("result", principal_id="user").revision == 1
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None
    removed.rename(root)
    # Both failed operations released execution ownership, so the restored copy reads normally.
    assert inspect(registry, context).ok


def test_corrupt_canvas_state_still_reports_storage_failure(tmp_path):
    _, workspace, _, canvas, context, registry, request = setup(tmp_path)
    canvas.database_path.write_bytes(b"not a SQLite database")
    for result in (inspect(registry, context), registry.invoke("canvases.manage", context, request)):
        assert result.status == 500
        assert result.error_code == "canvases.storage_failure"
    assert workspace.artifact_store.get("sha256:" + request["expected_sha256"]) is None
