"""Native snapshots use existing task coordination, never generic auto approval."""
from dataclasses import replace
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry
from .test_workflow_project_evidence import SELECTED, _calling, _record


@pytest.mark.parametrize('recursive', [False, True])
def test_native_typed_creation_preserves_owned_fence_and_requires_no_external_approval(tmp_path, monkeypatch, recursive):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    scenario._native_runtime = runtime
    services = _registry(scenario, runtime)
    tools = default_mediated_tool_registry(discovery_version=61, application_tool_catalog=
        application_service_tool_catalog(services, principal_id='capsule/rocko',
            recursive_coordination=recursive, discovery_version=61))
    typed = tools.resolve('application.orchestrators.create_workflow', '1.2.0')
    assert typed.definition.effect == 'coordination' and not typed.definition.approval_required
    assert tools._entries['application.orchestrators.manage'].definition.approval_required
    if recursive:
        with pytest.raises(ValueError, match='coordination'):
            replace(typed.definition, tool_id='application.orchestrators.run_workflow',
                argument_schema=typed.definition.as_dict()['argument_schema'])
    def build(context):
        _record(scenario, context)
        args = dict(workflow_id=scenario.workflow_id, workloads=scenario.workloads,
            policy={'max_repair_rounds': 0}, command_id='native-typed-create', project_evidence=SELECTED)
        for bad in (dict(args, owner_capsule_id='someone-else'),
                    dict(args, project_evidence=dict(SELECTED, revision=0))):
            with pytest.raises(ValueError):
                typed.definition.validate_arguments(bad)
        validated = typed.definition.validate_arguments(args)
        mediated = MediatedToolContext(workspace_root=tmp_path, operation_id=context.operation_id,
            workload_id=context.mediated_workload_id, invocation_id='native-typed-call',
            lease_id=context.mediated_lease_id, fencing_token=context.mediated_fencing_token,
            started_at_ns=time.time_ns())
        with pytest.raises(ApplicationServiceError):
            typed.handler(replace(mediated, fencing_token=mediated.fencing_token + 1), validated)
        assert not scenario.worker.requests and not scenario.reviewer.requests
        result = typed.handler(mediated, validated)
        assert result['ok'] is True
        config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
        assert config['owner_capsule_id'] == 'rocko'
        assert config['project_evidence']['selection'] == SELECTED
        typed.handler(mediated, validated)  # Same admitted request replays exactly.
        assert scenario.controller._journal(scenario.workflow_id).snapshot()['config'] == config
        assert not scenario.worker.requests and not scenario.reviewer.requests
    _calling(scenario, monkeypatch, build)


def test_older_typed_schema_stays_closed_and_generic_stays_approval_required():
    from .test_mediated_application_services import _specialist_service
    services = _specialist_service('orchestrators.manage', [])
    for version in range(1, 61):
        tools = default_mediated_tool_registry(discovery_version=version, application_tool_catalog=
            application_service_tool_catalog(services, principal_id='capsule/rocko', discovery_version=version))
        entry = next(e for e in tools._entries.values() if e.definition.tool_id=='application.orchestrators.create_workflow')
        assert 'project_evidence' not in entry.definition.argument_schema['properties']
        assert all(e.definition.approval_required for e in tools._entries.values()
            if e.definition.tool_id=='application.orchestrators.manage')


def test_coding_coordinator_omits_only_ungranted_optional_creative_backends(tmp_path):
    from .test_recursive_coordination_mediation import _MediatedNested, PHASE
    from .test_orchestration_workflow_runtime import _stop, _clear
    scenario = _MediatedNested(tmp_path)
    try:
        capsule = scenario.fabric._chat_capsule('nested-parent')
        binding = scenario.fabric._recursive_routing_binding(
            capsule, PHASE, 'worker', provider=scenario.worker)
        _, manifest = scenario.fabric._recursive_tool_manifest(capsule, binding)
        assert not any(row['tool_id'].startswith(('application.tts.',
            'application.comfy.', 'application.omni.', 'application.vme.'))
            for row in manifest['tools'])
        with pytest.raises(RuntimeError, match='no mediated backend.*'):
            scenario.fabric._recursive_tool_manifest(capsule,
                replace(binding, policy_version='2.80.0'))
        # A genuinely granted creative capability still needs its backend.
        for capability in ('tts.manage', 'comfy.workflows', 'vme.projects'):
            with pytest.raises(RuntimeError, match='no mediated backend.*'):
                scenario.fabric._recursive_tool_manifest(replace(capsule,
                    capability_ids=(*capsule.capability_ids, capability)), binding)
    finally:
        _stop(scenario.runtime)
        _clear(scenario.broker)
