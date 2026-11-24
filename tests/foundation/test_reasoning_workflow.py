"""No-tool work retains normal admission, independent review and nested return."""
import json
import threading
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_recursive_coordination_mediation import _MediatedNested


PHASE = 'operation.reasoning.worker'


def test_reasoning_role_has_no_tools_even_with_a_service_catalog():
    binding = default_harness_routing_policy().bind(
        PHASE, _chat_binding().route, core_system_prompt='Core',
    )
    registry = default_mediated_tool_registry(
        application_tool_catalog=application_service_tool_catalog(
            _specialist_service('orchestrators.manage', []), principal_id='capsule/rocko',
        ), include_model_discovery=True,
    )
    assert binding.role.role_id == 'worker.reasoning'
    assert binding.selected_skills == ()
    assert set(binding.role.authorities) == {'artifact.propose', 'evidence.propose'}
    assert registry.manifest(binding)['tools'] == []


class _ReasoningNested(_MediatedNested):
    @staticmethod
    def _spec(name, capsule, role, dependencies=None):
        spec = _MediatedNested._spec(name, capsule, role, dependencies)
        if name == 'child':
            spec['routing_phase'] = PHASE
        return spec


def test_reasoning_child_waits_and_returns_without_service_grants(tmp_path):
    gate = threading.Event()
    scenario = _ReasoningNested(tmp_path, child_gate=gate)
    try:
        scenario.start()
        assert scenario.child_started.wait(15), scenario.controller.read('parent-workflow')
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'waiting_children' and parent['outputs'] == {}
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 0
        assert scenario.runtime.workflow_owner_released('parent-workflow')
        child = scenario.fabric._retained_capsule('nested-worker')
        assert child.capability_ids == ()
        binding = scenario.fabric._recursive_routing_binding(
            child, PHASE, 'worker', provider=scenario.worker,
        )
        _, manifest = scenario.fabric._recursive_tool_manifest(child, binding)
        assert manifest['tools'] == []
        assert scenario.fabric._recursive_tool_input_bytes(
            child, PHASE, 'worker', scenario.worker, max_output_tokens=512,
        ) == 0
        with pytest.raises(RuntimeError, match='no mediated backend.*application.services'):
            service_binding = scenario.fabric._recursive_routing_binding(
                child, 'operation.application-service.worker', 'worker', provider=scenario.worker,
            )
            scenario.fabric._recursive_tool_manifest(child, service_binding)
        gate.set()
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
        assert scenario.controller.read('child-workflow')['status'] == 'accepted'
        assert scenario.controller.read('parent-workflow')['outputs']['parent']['nested_return']
        assert scenario.calls['child'] == scenario.calls['child-review'] == 1
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 1
        assert len(scenario.main.requests) == 1
    finally:
        gate.set()
        _stop(scenario.runtime)
    _clear(scenario.broker)


def test_current_typed_guidance_distinguishes_reasoning_service_and_coordination():
    services = _specialist_service('orchestrators.manage', [])
    def catalog(version):
        return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            services, principal_id='capsule/rocko', discovery_version=version,
        ))
    current = catalog(4)
    legacy = catalog(3)
    for tool_id in ('application.orchestrators.create_operation', 'application.orchestrators.create_workflow'):
        schema = current.schema(tool_id, _chat_binding())['argument_schema']
        help_text = schema['properties']['workloads']['items']['properties']['routing_phase']['description']
        assert PHASE in help_text and 'no tools' in help_text
        assert 'capability_ids' in help_text and 'operation.orchestration.worker' in help_text
        old = legacy.schema(tool_id, _chat_binding())
        assert PHASE not in json.dumps(old)
    assert legacy.catalog_sha256 != current.catalog_sha256


