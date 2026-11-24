from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
)
from agent_rocko.canvas_application_services import (
    build_canvas_application_service_bindings,
)
from agent_rocko.canvas_authority import CanvasAuthority
from agent_rocko.canvas_contracts import (
    MAX_CANVAS_EXTERNAL_ID_CHARACTERS,
    MAX_CANVAS_LOCAL_ID_CHARACTERS,
    canvas_external_identifier,
    canvas_identifier,
)


ROOT = Path(__file__).resolve().parents[2]


def _schema(name: str) -> Draft202012Validator:
    value = json.loads((ROOT / "contracts" / "product" / name).read_text("utf-8"))
    Draft202012Validator.check_schema(value)
    return Draft202012Validator(value)


def test_canvas_accepts_shared_external_ids_without_relaxing_local_ids(tmp_path):
    owner = "c" + "o" * 255
    session = "s" + "e" * 255
    operation = "o" + "p" * 255
    project = "p" + "r" * 255
    canvas_id = "c" + "a" * 95
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")

    receipt = authority.create(
        owner_capsule_id=owner,
        session_id=session,
        operation_id=operation,
        project_id=project,
        name="External identity boundary",
        command_id="create-external-boundary",
        canvas_id=canvas_id,
        principal_id=owner,
        now_ns=1,
    )

    snapshot = authority.read(canvas_id, principal_id=owner).as_dict()
    directory = authority.directory_page(
        owner,
        principal_id=owner,
        session_id=session,
    ).as_dict()
    assert receipt.canvas_id == canvas_id
    assert snapshot["owner_capsule_id"] == owner
    assert snapshot["session_id"] == session
    assert snapshot["operation_id"] == operation
    assert snapshot["project_id"] == project
    assert directory["summaries"][0]["canvas_id"] == canvas_id
    events = authority.events(canvas_id, principal_id=owner, after_revision=0).as_dict()
    _schema("canvas-mutation-receipt.schema.json").validate(receipt.as_dict())
    _schema("canvas-snapshot.schema.json").validate(snapshot)
    _schema("canvas-directory-page.schema.json").validate(directory)
    _schema("canvas-event-page.schema.json").validate(events)


def test_canvas_application_service_preserves_full_external_identity_bounds(tmp_path):
    owner = "c" + "o" * 255
    session = "s" + "e" * 255
    operation = "o" + "p" * 255
    project = "p" + "r" * 255
    bindings = {
        item.capability_id: item
        for item in build_canvas_application_service_bindings(
            CanvasAuthority(tmp_path / "canvas.sqlite3")
        )
    }
    context = ApplicationServiceContext(
        "external-identity-request",
        ApplicationPrincipal.internal(owner, ("canvases:manage", "canvases:read")),
        cancel_event=threading.Event(),
    )

    bindings["canvases.manage"].handler(
        context,
        {
            "action": "create",
            "owner_capsule_id": owner,
            "session_id": session,
            "operation_id": operation,
            "project_id": project,
            "name": "External identity service boundary",
            "command_id": "create-external-service-boundary",
            "canvas_id": "canvas-external-service-boundary",
        },
    )
    directory = bindings["canvases.read"].handler(
        context,
        {
            "action": "directory",
            "owner_capsule_id": owner,
            "session_id": session,
            "include_deleted": False,
        },
    )

    assert directory["owner_capsule_id"] == owner
    assert directory["summaries"][0]["session_id"] == session
    assert directory["summaries"][0]["operation_id"] == operation
    assert directory["summaries"][0]["project_id"] == project


def test_canvas_external_and_local_identity_bounds_remain_distinct(tmp_path):
    assert MAX_CANVAS_EXTERNAL_ID_CHARACTERS == 256
    assert MAX_CANVAS_LOCAL_ID_CHARACTERS == 96
    external = "x" * 256
    assert canvas_external_identifier(external, "external") == external
    with pytest.raises(ValueError, match="external opaque identifier"):
        canvas_external_identifier("x" * 257, "external")

    local = "x" * 96
    assert canvas_identifier(local, "local") == local
    with pytest.raises(ValueError, match="bounded opaque identifier"):
        canvas_identifier("x" * 97, "local")

    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    with pytest.raises(ValueError, match="canvas_id"):
        authority.create(
            owner_capsule_id="capsule-1",
            session_id="session-1",
            name="Still locally bounded",
            command_id="create-too-long-local",
            canvas_id="c" * 97,
            principal_id="capsule-1",
        )
