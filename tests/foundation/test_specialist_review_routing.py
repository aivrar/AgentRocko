"""Specialist selection reaches real workflow review/repair without extra authority."""
import json

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.orchestration_review import REVIEW_OUTPUT_INSTRUCTIONS
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_orchestration_workflow import _Scenario


SPECIALTIES = {
    "operation.api-contract.reviewer": "review.api-contract",
    "operation.completion.reviewer": "review.completion",
    "operation.persistence.reviewer": "review.persistence",
    "operation.ui-ux.reviewer": "review.ui-ux",
    "operation.specialist-review.reviewer": "review.security-observe",
}


@pytest.mark.parametrize("phase,skill_id", [item for item in SPECIALTIES.items()
                                           if item[1] != "review.security-observe"])
def test_specialist_survives_selective_repair_with_exact_scope(tmp_path, phase, skill_id):
    scenario = _Scenario(tmp_path)
    for workload in scenario.workloads:
        if workload["role"] == "reviewer":
            workload["routing_phase"] = phase
    scenario.create(task_list_requested=True)
    outcome = scenario.run()
    assert outcome["status"] == "accepted"
    assert len(outcome["rounds"]) == 2
    scenario.assert_persisted(outcome)
    scenario.assert_routes()
    policy = default_harness_routing_policy()
    instruction = policy.skill_map[skill_id].instructions
    for request in scenario.reviewer.requests:
        system = request.messages[0].content
        assert instruction in system
        assert REVIEW_OUTPUT_INSTRUCTIONS in system
        for other in set(SPECIALTIES.values()) - {skill_id}:
            assert policy.skill_map[other].instructions not in system
    for request in scenario.worker.requests:
        assert instruction not in request.messages[0].content
    route = scenario.reviewer.route
    baseline = policy.bind("operation.repository-analysis.reviewer", route, core_system_prompt="Core")
    selected = policy.bind(phase, route, core_system_prompt="Core")
    assert selected.role.authorities == baseline.role.authorities
    assert "application.service.invoke" not in selected.role.authorities


def test_safety_review_still_requires_its_real_read_backend(tmp_path):
    scenario = _Scenario(tmp_path)
    for workload in scenario.workloads:
        if workload["role"] == "reviewer":
            workload["routing_phase"] = "operation.specialist-review.reviewer"
    with pytest.raises(RuntimeError, match="no mediated backend.*review.security-observe"):
        scenario.create()
    assert scenario.reviewer.requests == scenario.worker.requests == []
    assert scenario.broker.snapshot()["active_count"] == 0


def test_current_policy_reaches_specialist_guidance_and_preserves_earlier_schema():
    calls = []
    services = _specialist_service("orchestrators.manage", calls)
    binding = _chat_binding()
    version = tool_discovery_version_for_binding(binding)
    assert version >= 15  # Specialist guidance was introduced in discovery 15.

    def definition(discovery):
        catalog = application_service_tool_catalog(services, principal_id="capsule/rocko",
                                                  discovery_version=discovery)
        registry = default_mediated_tool_registry(application_tool_catalog=catalog,
                                                  discovery_version=discovery)
        # Source191: the current discovery carries a later create_workflow (1.5.0 at 101); 7 and 15 stay at 1.0.0.
        if discovery in (7, 15):
            return registry.resolve("application.orchestrators.create_workflow", "1.0.0").definition
        return registry._entries["application.orchestrators.create_workflow"].definition

    current, previous = definition(version), definition(7)
    def guidance(item):
        return item.argument_schema["properties"]["workloads"]["items"]["properties"]["routing_phase"]["description"]
    assert guidance(definition(15)).startswith(guidance(previous))
    for phase in SPECIALTIES:
        assert phase in guidance(current)
    assert "operation.api-contract.reviewer" not in guidance(previous)
    assert current.effect == previous.effect == "coordination"
    assert current.required_authorities == previous.required_authorities
    assert current.approval_required is previous.approval_required is False
    assert calls == []
    from agent_rocko.harness_routing import MAX_ROUTING_POLICY_BYTES
    assert len(json.dumps(default_harness_routing_policy().as_dict()).encode()) < MAX_ROUTING_POLICY_BYTES
