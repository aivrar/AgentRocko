from __future__ import annotations

import threading

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
    build_application_service_registry,
)
from agent_rocko.canvas_application_services import (
    build_canvas_application_service_bindings,
)
from agent_rocko.canvas_authority import CanvasAuthority


def _context(
    principal_id: str = "capsule-1", *, cancelled: bool = False
) -> ApplicationServiceContext:
    event = threading.Event()
    if cancelled:
        event.set()
    return ApplicationServiceContext(
        "canvas-request",
        ApplicationPrincipal.internal(
            principal_id, ("canvases:manage", "canvases:read")
        ),
        cancel_event=event,
    )


def test_canvas_bindings_expose_create_snapshot_events_and_lifecycle(tmp_path):
    bindings = {
        binding.capability_id: binding
        for binding in build_canvas_application_service_bindings(
            CanvasAuthority(tmp_path / "canvas.sqlite3")
        )
    }
    assert set(bindings) == {"canvases.manage", "canvases.read"}
    created = bindings["canvases.manage"].handler(
        _context(),
        {
            "action": "create",
            "owner_capsule_id": "capsule-1",
            "session_id": "session-1",
            "operation_id": "operation-1",
            "project_id": "project-1",
            "name": "Canvas",
            "command_id": "create",
            "canvas_id": "canvas-1",
        },
    )
    snapshot = bindings["canvases.read"].handler(
        _context(), {"action": "snapshot", "canvas_id": "canvas-1"}
    )
    assert snapshot["operation_id"] == "operation-1"
    assert snapshot["revision"] == created["revision"]
    events = bindings["canvases.read"].handler(
        _context(),
        {
            "action": "events",
            "canvas_id": "canvas-1",
            "after_revision": "0",
            "limit": "10",
        },
    )
    assert events["events"][0]["event_type"] == "canvas.created"
    directory = bindings["canvases.read"].handler(
        _context(),
        {
            "action": "directory",
            "owner_capsule_id": "capsule-1",
            "include_deleted": "false",
        },
    )
    assert directory["summaries"][0]["canvas_id"] == "canvas-1"
    assert bindings["canvases.manage"].status_provider().accepts_requests is True


def test_canvas_bindings_translate_strict_errors_and_common_registry_scopes(tmp_path):
    bindings = build_canvas_application_service_bindings(
        CanvasAuthority(tmp_path / "canvas.sqlite3")
    )
    by_id = {binding.capability_id: binding for binding in bindings}
    with pytest.raises(ApplicationServiceError) as invalid:
        by_id["canvases.read"].handler(
            _context(),
            {"action": "snapshot", "canvas_id": "missing", "unexpected": True},
        )
    assert invalid.value.code == "canvases.invalid_request"
    with pytest.raises(ApplicationServiceError) as cancelled:
        by_id["canvases.manage"].handler(
            _context(cancelled=True),
            {
                "action": "create",
                "owner_capsule_id": "capsule-1",
                "session_id": "session-1",
                "name": "Canvas",
                "command_id": "create",
            },
        )
    assert cancelled.value.code == "canvases.cancelled"

    registry = build_application_service_registry(bindings)
    result = registry.invoke(
        "canvases.read",
        ApplicationServiceContext(
            "scope-request",
            ApplicationPrincipal.internal("capsule-1", ("canvases:manage",)),
        ),
        {"action": "snapshot", "canvas_id": "missing"},
    )
    assert result.status == 403

    with pytest.raises(ApplicationServiceError) as oversized:
        by_id["canvases.read"].handler(
            _context(),
            {
                "action": "events",
                "canvas_id": "missing",
                "after_revision": 1 << 63,
            },
        )
    assert oversized.value.code == "canvases.invalid_request"


def test_canvas_missing_and_unexpected_fields_report_exact_names(tmp_path):
    by_id = {
        binding.capability_id: binding
        for binding in build_canvas_application_service_bindings(
            CanvasAuthority(tmp_path / "canvas.sqlite3")
        )
    }
    with pytest.raises(ApplicationServiceError) as missing:
        by_id["canvases.read"].handler(_context(), {"action": "directory"})
    assert missing.value.code == "canvases.invalid_request"
    assert "missing required fields: owner_capsule_id" in str(missing.value)

    with pytest.raises(ApplicationServiceError) as unexpected:
        by_id["canvases.read"].handler(
            _context(),
            {"action": "directory", "owner_capsule_id": "capsule-1", "bogus": 1},
        )
    assert unexpected.value.code == "canvases.invalid_request"
    assert "unsupported fields: bogus" in str(unexpected.value)
