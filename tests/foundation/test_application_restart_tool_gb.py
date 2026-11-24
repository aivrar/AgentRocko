"""P2 (baby step 7, build GB), List 2: Rocko's restart tool from discovery 122 (routing policy 2.147.0)."""
from __future__ import annotations


def test_rocko_gets_the_restart_tool_from_discovery_122_and_old_catalogs_keep_their_tools():
    from agent_rocko.mediated_application_services import (APPLICATION_RESTART_TOOL_ID, _typed_request,
                                                           application_service_tool_catalog,
                                                           typed_application_payload)
    from agent_rocko.application_services import (ApplicationCapabilityStatus, ApplicationServiceRegistry,
                                                  load_application_service_catalog)
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry
    definition = next(item for item in load_application_service_catalog()
                      if item.capability_id == "self_build.application_update")
    services = ApplicationServiceRegistry()
    services.declare(definition)
    status = ApplicationCapabilityStatus(definition.capability_id, "available", "ready", "verified", True,
                                         observed_at_unix_ns=1)
    services.bind(definition.capability_id, lambda context, payload: dict(payload), lambda: status)
    services.freeze()
    tools = {}
    for version in (121, 122):
        registry = MediatedToolRegistry()
        application_service_tool_catalog(services, principal_id="capsule/rocko",
                                         discovery_version=version).register_into(registry)
        registry.seal()
        tools[version] = {key: entry.definition.as_dict() for key, entry in registry._entries.items()}
    assert set(tools[122]) - set(tools[121]) == {APPLICATION_RESTART_TOOL_ID}
    assert all(tools[121][key] == tools[122][key] for key in tools[121]), "the apply tool stays as it is"
    tool = tools[122][APPLICATION_RESTART_TOOL_ID]
    assert tool["argument_schema"]["properties"]["check"]["type"] == "boolean" and tool["approval_required"]
    assert "only once AR is idle" in tool["description"]
    assert _typed_request(APPLICATION_RESTART_TOOL_ID, discovery_version=121) is None
    request = _typed_request(APPLICATION_RESTART_TOOL_ID, discovery_version=122)
    assert typed_application_payload(request, {"check": True}, capability_id="self_build.application_update") == {
        "action": "restart", "check": True}
