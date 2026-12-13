"""Regression tests for canvases.read action discovery, parity, and API contracts."""

from __future__ import annotations

from pathlib import Path
import tempfile

from agent_rocko.api_contracts import (
    MANIFEST_FILENAME,
    OPENAPI_FILENAME,
    _load_generated_document,
    generate_api_manifest,
    generate_openapi_document,
    load_api_examples,
)
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.canvas_contracts import CANVAS_GET_READ_ACTIONS, CANVAS_READ_ACTIONS
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority


def _context(principal_id: str, scopes: tuple[str, ...]) -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id=f"req-{principal_id}",
        principal=ApplicationPrincipal(
            principal_id=principal_id,
            transport="http",
            authenticated=True,
            remote=False,
            scopes=scopes,
        ),
    )


def _registry(tmp_path: Path, *, with_workspace: bool = False):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3", artifact_store=artifacts)
    workspace = None
    if with_workspace:
        ws_dir = tmp_path / "workspace"
        ws_dir.mkdir()
        (ws_dir / "note.txt").write_text("hello", encoding="utf-8")
        workspace = WorkspaceExperimentAuthority(
            tmp_path / "workspace.sqlite3",
            workspace_root=ws_dir,
            artifact_store=artifacts,
        )
    bindings = build_canvas_application_service_bindings(authority, workspace=workspace)
    return build_application_service_registry(bindings)


def test_canvases_read_capabilities_and_unsupported_action_parity() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        registry = _registry(Path(tmp_dir))
        ctx = _context("rocko", ("canvases:read",))

        caps = registry.invoke("canvases.read", ctx, {"action": "capabilities"})
        assert caps.ok and caps.status == 200
        assert set(caps.result) == {"actions"}
        assert tuple(caps.result["actions"]) == CANVAS_READ_ACTIONS
        assert list(caps.result["actions"]) == sorted(caps.result["actions"])
        assert "live_browser.status" in caps.result["actions"]
        assert "capabilities" in caps.result["actions"]
        assert {"manifest.compile", "manifest.preview"} <= set(caps.result["actions"])

        extra = registry.invoke(
            "canvases.read", ctx, {"action": "capabilities", "unexpected": "x"}
        )
        assert extra.status == 400 and extra.error_code == "canvases.invalid_request"

        bad = registry.invoke("canvases.read", ctx, {"action": "not_a_canvas_action"})
        assert bad.status == 400 and bad.error_code == "canvases.invalid_request"
        expected_suffix = f"Use one of: {', '.join(caps.result['actions'])}"
        assert (bad.error_message or "").endswith(expected_suffix)


def test_canvases_read_authorization_enforced() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        registry = _registry(Path(tmp_dir), with_workspace=True)

        no_scope = registry.invoke(
            "canvases.read",
            _context("rocko", ()),
            {"action": "capabilities"},
        )
        assert no_scope.status == 403 and no_scope.error_code == "capability.forbidden"

        no_ws_scope = registry.invoke(
            "canvases.read",
            _context("rocko", ("canvases:read",)),
            {"action": "inspect_workspace_file", "canvas_id": "canvas-1", "path": "note.txt"},
        )
        assert no_ws_scope.status == 403 and no_ws_scope.error_code == "canvases.forbidden"


def test_canvases_get_enum_and_examples_manifest_parity() -> None:
    assert CANVAS_GET_READ_ACTIONS == tuple(
        action
        for action in CANVAS_READ_ACTIONS
        if action not in {"manifest.compile", "manifest.preview"}
    )
    assert len(CANVAS_GET_READ_ACTIONS) == 9

    openapi = generate_openapi_document()
    params = openapi["paths"]["/api/v1/canvases"]["get"]["parameters"]
    action_param = next(item for item in params if item.get("name") == "action")
    assert action_param["schema"]["enum"] == list(CANVAS_GET_READ_ACTIONS)

    examples_doc = load_api_examples()
    examples = {item["id"]: item for item in examples_doc["examples"]}
    assert examples["canvases-read-capabilities"]["capability_id"] == "canvases.read"
    assert examples["canvases-read-capabilities"]["category"] == "canvas"
    assert examples["canvases-read-capabilities"]["query"] == {"action": "capabilities"}
    assert examples["orchestrators-read-capabilities"]["capability_id"] == "orchestrators.read"
    assert examples["orchestrators-read-capabilities"]["path"] == "/api/v1/orchestrators"
    assert examples["orchestrators-read-capabilities"]["query"] == {"action": "capabilities"}

    committed_openapi = _load_generated_document(OPENAPI_FILENAME)
    committed_manifest = _load_generated_document(MANIFEST_FILENAME)
    expected_manifest = generate_api_manifest(openapi, examples_doc)
    assert committed_openapi == openapi
    assert committed_manifest["openapi"] == expected_manifest["openapi"]
    assert committed_manifest["examples"] == expected_manifest["examples"]
