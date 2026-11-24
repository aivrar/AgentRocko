import copy

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.typed_artifact_plans import compile_plan
from agent_rocko.canvas_application_services import build_canvas_application_service_bindings
from agent_rocko.canvas_authority import CanvasAuthority
from .test_browser_control import _context, _runtime


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["action"], "properties": {
    "action": {"type": "string", "enum": ["navigate"]},
    "position": {"type": "number", "minimum": -10.5, "maximum": 10.5, "default": 0.25}}}


def test_plan_defaults_are_isolated_deterministic_and_preview_is_not_execution(tmp_path):
    runtime = _runtime(tmp_path)
    handler = build_browser_control_application_service_binding(runtime).handler
    document = {"action": "navigate"}
    compiled = handler(_context(), {"action": "plan.compile", "document": document, "schema": SCHEMA})
    assert compiled["payload"] == {"action": "navigate", "position": 0.25}
    assert document == {"action": "navigate"}
    preview = handler(_context(), {"action": "plan.preview", "document": document, "schema": SCHEMA, "previous": {"action": "navigate", "position": -1.5}})
    assert preview["payload_sha256"] == compiled["payload_sha256"]
    assert "-1.5" in preview["diff"] and "0.25" in preview["diff"]
    assert compiled["published"] is compiled["executed"] is False
    assert handler(_context(), {"action": "session.list"})["sessions"] == []
    with pytest.raises(ApplicationServiceError):
        handler(_context(), {"action": "plan.compile", "document": {"action": "navigate", "extra": True}, "schema": SCHEMA})
    runtime.stop_all()


@pytest.mark.parametrize("change", [
    lambda schema: schema.update(additionalProperties=True),
    lambda schema: schema["properties"].update(remote={"$ref": "https://example.com/schema"}),
    lambda schema: schema["properties"]["position"].update(default=100),
    lambda schema: schema["properties"].update(text={"type": "string", "pattern": "(a+)+$"}),
])
def test_unsafe_or_invalid_schema_fails_before_validation_or_network(change):
    schema = copy.deepcopy(SCHEMA)
    change(schema)
    with pytest.raises(ValueError):
        compile_plan({"action": "navigate"}, schema)


def test_bounds_nonfinite_numbers_and_default_enum_conflict():
    for value in (float("nan"), float("inf"), "a" * (256 * 1024)):
        with pytest.raises(ValueError):
            compile_plan({"action": "navigate", "position": value}, SCHEMA)
    deep = {}
    for _ in range(26):
        deep = {"nested": deep}
    with pytest.raises(ValueError, match="structural"):
        compile_plan(deep, SCHEMA)
    schema = {"type": "object", "properties": {"x": {"type": "integer", "default": 1}}, "additionalProperties": False, "enum": [{}]}
    with pytest.raises(ValueError, match="defaults"):
        compile_plan({}, schema)


def test_canvas_manifest_validation_uses_same_pure_compiler_without_publication(tmp_path):
    bindings = {item.capability_id: item for item in build_canvas_application_service_bindings(CanvasAuthority(tmp_path / "canvas.sqlite3"))}
    result = bindings["canvases.read"].handler(_context(), {"action": "manifest.preview", "document": {"action": "navigate"}, "schema": SCHEMA})
    assert result["domain"] == "canvas_manifest"
    assert not result["published"] and not result["executed"]


def test_canvas_model_read_tool_cannot_reach_mutation_actions(tmp_path):
    import json
    import time
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.application_services import build_application_service_registry
    authority = CanvasAuthority(tmp_path / "canvas.sqlite3")
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        build_application_service_registry(build_canvas_application_service_bindings(authority)), principal_id="capsule-rocko"))
    read = registry.resolve("application.canvases.read", "1.0.0")
    effects = registry.resolve("application.canvases.manage", "1.0.0")
    assert not read.definition.approval_required and effects.definition.approval_required
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="plan-op", workload_id="plan-work",
        invocation_id="plan-call", lease_id="plan-lease", fencing_token=1, started_at_ns=time.time_ns())
    for action in ("create", "apply", "transition"):
        with pytest.raises(RuntimeError):
            read.handler(context, {"payload_json": json.dumps({"action": action})})
    compiled = read.handler(context, {"payload_json": json.dumps({"action": "manifest.compile", "document": {"action": "navigate"}, "schema": SCHEMA})})
    assert compiled["result"]["published"] is False


def test_canvas_preview_http_accepts_read_scope_and_cannot_publish(tmp_path):
    import json
    from agent_rocko.application_service_http import ApplicationServiceHttpAdapter
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.remote_ingress import RemoteIngressAuthority, RemoteIngressBindPolicy
    from .test_application_service_http import _headers, _request

    registry = build_application_service_registry(build_canvas_application_service_bindings(
        CanvasAuthority(tmp_path / "canvas.sqlite3")))
    authority = RemoteIngressAuthority(tmp_path / "ingress.sqlite3")
    token = authority.issue_credential("canvas-client", "capsule-rocko", ("canvases:read",)).bearer_token
    adapter = ApplicationServiceHttpAdapter(registry, authority, RemoteIngressBindPolicy())
    payload = {"action": "manifest.preview", "document": {"action": "navigate"},
               "schema": SCHEMA, "previous": {"action": "navigate", "position": -1.5}}
    response = adapter.handle(_request(token, method="POST", path="/api/v1/canvases/preview",
        headers=_headers(token, **{"Content-Type": "application/json"}),
        body=json.dumps(payload).encode()))
    assert response.status == 200
    result = json.loads(response.body)["result"]
    assert result["payload"]["position"] == 0.25 and "-1.5" in result["diff"]
    assert result["published"] is False
    rejected = adapter.handle(_request(token, request_id="cannot-publish", method="POST",
        headers=_headers(token, "cannot-publish", **{"Content-Type": "application/json"}),
        path="/api/v1/canvases/actions", body=b'{"action":"create"}'))
    assert rejected.status == 403
