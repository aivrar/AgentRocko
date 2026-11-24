"""Wrong tool projections give useful recovery hints without running actions."""
import json

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_creative_autonomy_barriers import context
from .test_comfy_workflow_runtime import _runtime
from .test_mediated_application_services import _specialist_service


CASES = [
    ("browser.control", "application.browser.control", "1.0.0", "vision.describe",
     "application.browser.control.effects", "1.1.0"),
    ("comfy.workflows", "application.comfy.workflows.observe", "1.1.0", "status",
     "application.comfy.workflows", "1.0.0"),
]


@pytest.mark.parametrize("capability,tool_id,version,action,target,target_version", CASES)
def test_wrong_projection_names_effect_tool_but_runs_nothing(
        tmp_path, capability, tool_id, version, action, target, target_version):
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service(capability, calls), principal_id="capsule/rocko", discovery_version=60))
    assert registry.resolve(target, target_version).definition.approval_required
    with pytest.raises(ValueError) as failure:
        registry.resolve(tool_id, version).handler(context(tmp_path),
            {"payload_json": json.dumps({"action": action})})
    message = str(failure.value)
    assert target in message and "not a permission grant" in message
    assert "No application action ran" in message
    assert calls == []


@pytest.mark.parametrize("capability,tool_id,version,action,target,target_version", CASES)
def test_excluded_effect_tool_is_not_advertised(
        tmp_path, capability, tool_id, version, action, target, target_version):
    calls = []
    registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            _specialist_service(capability, calls), principal_id="capsule/rocko", discovery_version=60),
        excluded_application_tool_ids=frozenset({target}))
    with pytest.raises(ValueError) as failure:
        registry.resolve(tool_id, version).handler(context(tmp_path),
            {"payload_json": json.dumps({"action": action})})
    assert target not in str(failure.value)
    assert calls == []


def test_non_string_action_is_refused_without_suggesting_a_tool(tmp_path):
    calls = []
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service("browser.control", calls), principal_id="capsule/rocko", discovery_version=60))
    with pytest.raises(ValueError) as failure:
        registry.resolve("application.browser.control", "1.0.0").handler(context(tmp_path),
            {"payload_json": json.dumps({"action": ["vision.describe"]})})
    assert "Inspect tool.schema" not in str(failure.value)
    assert calls == []


def test_invalid_history_fields_report_supported_fields_before_any_runtime_call(tmp_path, monkeypatch):
    runtime, _ = _runtime(tmp_path, 1)
    monkeypatch.setattr(runtime, "history", lambda *args, **kwargs: pytest.fail("Invalid request ran"))
    services = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    result = services.invoke("comfy.workflows", ApplicationServiceContext("bad-history",
        ApplicationPrincipal.internal("operator-one", ("comfy:invoke",))),
        {"action": "history", "unsupported_history_field": "private-untrusted-id"})
    assert not result.ok and result.status == 400
    assert "Supported fields for this action:" in result.error_message
    assert "action" in result.error_message and "limit" in result.error_message
    assert "operation_id" in result.error_message
    assert "private-untrusted-id" not in result.error_message
