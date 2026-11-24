"""Rejected discovery guesses give a real, effect-free route to supported actions."""
import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('service,action', [  # Source226: each case is checked against the live list below.
    ('orchestrators.read', 'management_capabilities'),
    ('orchestrators.read', 'rename_agent'),
    ('orchestrators.plan', 'examples'),
    ('orchestrators.plan', 'management_capabilities'),
])
def test_unsupported_action_points_to_supported_capabilities_without_effects(
    tmp_path, service, action,
):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    registry = _registry(scenario)
    context = ApplicationServiceContext('discovery-feedback', ApplicationPrincipal.internal(
        'user', ('orchestrators:read', 'orchestrators:plan', 'orchestrators:manage')))
    journal = scenario.controller._journal(scenario.workflow_id)
    before = journal.snapshot()
    capabilities = registry.invoke(service, context, {'action': 'capabilities'})
    assert capabilities.status == 200
    supported = capabilities.result['actions']
    assert 'capabilities' in supported
    assert action not in supported  # The service's own list, not a fixed one, says this action is unsupported.
    response = registry.invoke(service, context, {'action': action})
    assert response.status == 400
    assert response.error_code == service + '.invalid_request'
    assert '{"action":"capabilities"}' in response.error_message
    if 'examples' in supported:  # Point to examples only where this service has them.
        assert 'examples' in response.error_message
    assert journal.snapshot() == before
    assert not scenario.worker.requests and not scenario.reviewer.requests
    _clear(scenario.broker)


@pytest.mark.parametrize('collision', ['capsule', 'command'])
def test_creation_collision_explains_reuse_without_changing_existing_agent(tmp_path, collision):
    scenario = _Scenario(tmp_path, mode='approved')
    registry = _registry(scenario)
    context = ApplicationServiceContext('existing-agent-feedback', ApplicationPrincipal.internal(
        'user', ('orchestrators:read', 'orchestrators:manage')))
    body = dict(action='create', capsule_id='feedback-worker', capsule_kind='worker',
                parent_capsule_id='rocko', name='Prepared worker', objective='Read the supplied copy.',
                capability_ids=['workspaces.read'], model_route_ref='model-route:worker',
                origin='delegated', isolation_level='logical', project_ids=[],
                can_create_children=False, max_descendant_depth=0, share_with_creator=True,
                command_id='feedback-worker-created')
    created = registry.invoke('orchestrators.manage', context, body)
    assert created.status == 200, created.error_message
    before = scenario.fabric.agent_graph.snapshot()
    changed = {**body, 'name': 'Attempted replacement'}
    if collision == 'capsule':
        changed['command_id'] = 'feedback-worker-other-command'
    refused = registry.invoke('orchestrators.manage', context, changed)
    assert refused.status == 409
    assert refused.error_code == 'orchestrators.manage.conflict'
    assert 'Creation never updates an existing capsule' in refused.error_message
    assert 'orchestrators.read' in refused.error_message
    assert '"action":"capsule"' in refused.error_message
    assert scenario.fabric.agent_graph.snapshot() == before
    inspected = registry.invoke('orchestrators.read', context,
                                {'action': 'capsule', 'capsule_id': 'feedback-worker'})
    assert inspected.status == 200
    assert inspected.result['capsule']['name'] == 'Prepared worker'
    replay = registry.invoke('orchestrators.manage', context, body)
    assert replay.status == 200
    assert scenario.fabric.agent_graph.snapshot() == before
    assert not scenario.worker.requests and not scenario.reviewer.requests
    _clear(scenario.broker)
