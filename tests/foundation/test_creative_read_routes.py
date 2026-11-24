"""Lead read projections enforce action boundaries and preserve older catalogs."""
import json
import time

import pytest

from agent_rocko.application_services import load_application_service_catalog
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import _all_tool_projections, application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from .test_mediated_application_services import _chat_binding, _specialist_service


def test_main_read_skills_do_not_grant_recursive_effect_authority():
    policy = default_harness_routing_policy()
    binding = _chat_binding()
    assert tool_discovery_version_for_binding(binding) >= 60  # Source191: current moves on; 60 brought these reads.
    for role in policy.roles:
        if role.role_id in {"orchestrator.primary", "orchestrator.recursive"}:
            assert {"tts.observe", "omni-comfy.observe", "vme-media.observe"} <= set(role.allowed_skills)
        if role.role_id == "orchestrator.recursive":
            assert "application.service.invoke" not in role.authorities


@pytest.mark.parametrize("capability,tool_id,read_action,write_action,version", [
    ("tts.synthesize", "application.tts.synthesize.plan", "history", "start", "1.1.0"),
    ("vme.production", "application.vme.production.observe", "list", "start", "1.0.0"),
])
def test_read_projection_rejects_effect_before_the_service(tmp_path, capability, tool_id, read_action, write_action, version):
    calls = []
    services = _specialist_service(capability, calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=59))
    tool = registry.resolve(tool_id, version)
    assert tool.definition.effect == "read_only" and not tool.definition.approval_required
    assert tool_id in {item["tool_id"] for item in registry.manifest(_chat_binding())["tools"]}
    context = MediatedToolContext(workspace_root=tmp_path, operation_id="read-op", workload_id="read-work",
        invocation_id="call", lease_id="lease", fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(context, {"payload_json": json.dumps({"action": read_action})})
    assert len(calls) == 1
    with pytest.raises(Exception, match="action|unsupported|allowed|scope"):
        tool.handler(context, {"payload_json": json.dumps({"action": write_action})})
    assert len(calls) == 1
    old = [tool for tool, _, _ in _all_tool_projections(next(row for row in load_application_service_catalog()
        if row.capability_id == capability), discovery_version=58)]
    if capability == "vme.production":
        assert tool_id not in {tool.tool_id for tool in old}
    else:
        assert next(tool for tool in old if tool.tool_id == tool_id).version == "1.0.0"
