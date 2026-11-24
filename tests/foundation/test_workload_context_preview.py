"""Planning estimates must neither execute work nor bypass real admission."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry, _invoke, _ok, _context, READ


def test_preview_reports_tight_context_without_reserving_then_real_creation_rechecks(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 8192
    for spec in scenario.workloads:
        if spec['role'] == 'worker':
            spec['max_output_tokens'] = 7168
    original = deepcopy(scenario.workloads)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    workers = [r for r in result['workloads'] if r['status'] == 'estimated']
    assert len(workers) == 2 and all(not r['fits_initial_minimum'] for r in workers)
    assert all(r['maximum_initial_output_tokens'] == 8192 - r['minimum_input_tokens'] for r in workers)
    assert all(r['status'] == 'dependent_evidence_pending' for r in result['workloads'] if r not in workers)
    assert scenario.workloads == original
    assert scenario.worker.requests == scenario.reviewer.requests == []

    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    with pytest.raises(ValueError, match='cannot fit its initial API context'):
        scenario.create()
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    for spec in scenario.workloads:
        if spec['role'] == 'worker':
            spec['max_output_tokens'] = min(r['maximum_initial_output_tokens'] for r in workers) - 512
    assert scenario.create()['has_run_request'] is False
    assert scenario.worker.requests == scenario.reviewer.requests == []


def test_published_example_query_reaches_the_preview_without_inference(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 16384
    document = json.loads((Path(__file__).parents[2] / 'config/product/api-examples-v1.json').read_text())
    example = next(row for row in document['examples'] if row['id'] == 'orchestrator-workload-context')
    payload = {**example['query'], 'workloads': json.dumps(scenario.workloads)}
    result = _ok(_invoke(_registry(scenario), READ, payload, _context(principal='system')))
    assert len(result['workloads']) == len(scenario.workloads)
    assert result['workflow_created'] is result['provider_called'] is False
    assert all(row['execution_limits']['mediated_task_budget_seconds'] is None
               for row in result['workloads'])
    assert scenario.worker.requests == scenario.reviewer.requests == []


@pytest.mark.parametrize('native', [False, True])
def test_preview_does_not_invent_unknown_or_cli_owned_context(tmp_path, native):
    scenario = _Scenario(tmp_path)
    scenario.worker.native_tool_owner = native
    scenario.worker.context_tokens = None
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    expected = 'cli_owned' if native else 'context_unknown'
    assert [r['status'] for r in result['workloads']].count(expected) == 2
    assert all('maximum_initial_output_tokens' not in r for r in result['workloads'])


def test_preview_service_requires_visibility_for_every_agent_and_is_discoverable(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 16384
    registry = _registry(scenario)
    payload = {'action': 'workload_context', 'owner_capsule_id': 'rocko', 'workloads': scenario.workloads}
    result = _ok(_invoke(registry, READ, payload, _context(principal="system")))
    assert result['provider_called'] is result['workflow_created'] is False
    assert 'workload_context' in _ok(_invoke(registry, READ, {'action': 'capabilities'}))['actions']
    checked = []
    original = scenario.fabric.require_capsule_permission
    def require(**kwargs):
        checked.append(kwargs['capsule_id'])
        if kwargs['capsule_id'] == 'workflow-wa':
            raise PermissionError('hidden child')
        return original(**kwargs)
    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', require)
    assert not _invoke(registry, READ, payload, _context(principal="system")).ok
    assert 'workflow-wa' in checked
    assert scenario.worker.requests == scenario.reviewer.requests == []


def test_preview_names_missing_participant_without_changing_visibility_or_running(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    registry = _registry(scenario)
    workloads = deepcopy(scenario.workloads)
    missing = next(spec for spec in workloads if spec['workload_id'] == 'wa')
    missing['capsule_id'] = 'worker-rx-caps'
    payload = {'action': 'workload_context', 'owner_capsule_id': 'rocko', 'workloads': workloads}
    before = scenario.fabric.agent_graph.snapshot()
    context = _context(principal='system')
    def no_preview(*args, **kwargs):
        pytest.fail('A rejected visibility lookup reached model-route resolution')
    monkeypatch.setattr(scenario.fabric, '_capsule_model_executor', no_preview)
    response = _invoke(registry, READ, payload, context)
    assert response.status == 404 and response.error_code == 'orchestrators.read.not_found'
    assert "Workload 'wa' references missing capsule 'worker-rx-caps'" in response.error_message
    assert 'existing child capsules' in response.error_message
    require = scenario.fabric.require_capsule_permission
    for error in (PermissionError('private participant'), KeyError('unrelated-lookup')):
        def reject(**kwargs):
            if kwargs['capsule_id'] == missing['capsule_id']:
                raise error
            return require(**kwargs)
        with monkeypatch.context() as visibility:
            visibility.setattr(scenario.fabric, 'require_capsule_permission', reject)
            response = _invoke(registry, READ, payload, context)
        if isinstance(error, PermissionError):
            assert response.status == 403 and response.error_code == 'orchestrators.read.permission_denied'
            assert response.error_message == 'private participant'
        else:
            assert response.status == 404 and response.error_code == 'orchestrators.read.not_found'
            assert response.error_message == 'Requested durable object was not found'
    # Owner and backup lookups retain their original, distinct diagnostic scope.
    for extras in ({'owner_capsule_id': 'missing-owner'},
                   {'policy': {'failure_recovery': {'retry_once': False,
                    'fallback_capsules': {'wa': ['missing-backup']},
                    'minimum_context_tokens': 512, 'privacy': 'remote_allowed'}}}):
        response = _invoke(registry, READ, {**payload, 'workloads': scenario.workloads, **extras}, context)
        assert response.status == 404 and response.error_message.startswith('Requested durable object was not found')
    assert scenario.fabric.agent_graph.snapshot() == before
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.worker.requests == scenario.reviewer.requests == []


@pytest.mark.parametrize('capacity', [None, 16384])
def test_preview_distinguishes_grants_from_phase_tools_and_review_contract(tmp_path, capacity):
    from .test_mediated_application_services import _specialist_service
    scenario = _Scenario(tmp_path, create_capsules=False)
    scenario.worker.context_tokens = capacity
    calls = []
    scenario.fabric._application_services = _specialist_service('workspaces.read', calls)
    for spec in scenario.workloads:
        scenario.fabric.create_capsule(
            capsule_id=spec['capsule_id'], parent_capsule_id='rocko', capsule_kind=spec['role'],
            origin='delegated', name=spec['capsule_id'], objective='Inspect supplied evidence or read files.',
            isolation_level='logical', project_ids=(), capability_ids=('workspaces.read',),
            can_create_children=False, max_descendant_depth=0,
            command_id='create-' + spec['capsule_id'], model_route_ref='model-route:' + spec['role'])
    worker = next(spec for spec in scenario.workloads if spec['workload_id'] == 'wb')
    worker['routing_phase'] = 'operation.application-service.worker'
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    rows = {r['workload_id']: r for r in result['workloads']}
    assert rows['wa']['tool_access'] == {
        'mediated_executable_tools': False, 'mediated_tool_count': 0,
        'repository_file_reads': False, 'native_tools': 'none', 'automatic_repository_inspection': False,
        'canonical_workspace_task_attached': False}
    assert rows['wb']['tool_access']['mediated_executable_tools'] is True
    assert rows['wb']['tool_access']['mediated_tool_count'] > 0
    assert rows['ra']['status'] == 'dependent_evidence_pending'
    assert rows['ra']['tool_access']['mediated_executable_tools'] is True
    assert rows['wa']['execution_limits'] == {
        'model_turns': None, 'mediated_task_budget_seconds': None, 'budget_scope': 'provider_and_parent_limits'}
    for workload_id in ('wb', 'ra', 'rb'):
        limits = rows[workload_id]['execution_limits']
        assert limits.pop('model_turns') > 0
        assert limits == {'mediated_task_budget_seconds': 300, 'budget_scope': 'all_model_calls_and_tools'}
    assert 'workflow deadline alone do not extend it' in result['guidance']
    assert not calls and not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_preview_preserves_native_ownership_without_inventing_native_tools(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.worker.native_tool_owner = True
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    row = next(r for r in result['workloads'] if r['workload_id'] == 'wa')
    assert row['status'] == 'cli_owned'
    assert row['tool_access']['native_tools'] == 'cli_owned_not_inspected'
    assert row['tool_access']['mediated_tool_count'] == 0
    assert row['execution_limits'] == {
        'model_turns': None, 'mediated_task_budget_seconds': None, 'budget_scope': 'provider_and_parent_limits'}
    assert not scenario.worker.requests


def test_supplied_evidence_analysis_still_completes_without_tools(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.worker.context_tokens = 16384
    before = deepcopy(scenario.workloads)
    preview = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert all(not r['tool_access']['mediated_executable_tools'] for r in preview['workloads'])
    assert all(r['execution_limits']['mediated_task_budget_seconds'] is None
               for r in preview['workloads'])
    scenario.create()
    assert scenario.run()['status'] == 'accepted'
    assert scenario.workloads == before
    assert all(not request.tools for request in scenario.worker.requests)


@pytest.mark.parametrize('context_tokens', [8192, 16384, None])
def test_dependent_review_preview_exposes_known_context_without_claiming_fit(tmp_path, context_tokens):
    scenario = _Scenario(tmp_path)
    scenario.reviewer.context_tokens = context_tokens
    before = deepcopy(scenario.workloads)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    reviews = [row for row in result['workloads'] if row['workload_id'] in {'ra', 'rb'}]
    assert len(reviews) == 2
    for row in reviews:
        assert row['status'] == 'dependent_evidence_pending'
        if context_tokens is None:
            assert 'context_tokens' not in row
        else:
            assert row['context_tokens'] == context_tokens
        assert 'minimum_input_tokens' not in row
        assert 'maximum_initial_output_tokens' not in row
        assert 'fits_initial_minimum' not in row
    assert scenario.workloads == before
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_preview_reports_configured_route_capacity_without_admitting_calls(tmp_path):
    scenario = _Scenario(tmp_path)
    catalog_reads = []
    def catalog():
        catalog_reads.append(True)
        return [{'route_ref': 'model-route:worker', 'capacity': 1},
                {'route_ref': 'model-route:reviewer', 'capacity': 2},
                {'route_ref': 'endpoint:unrelated', 'capacity': 8}]
    scenario.resolver.configured_model_routes = catalog
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert catalog_reads == [True]
    for row in result['workloads']:
        expected = 1 if row['workload_id'] in {'wa', 'wb'} else 2
        assert row['configured_route_capacity'] == expected
    assert 'max_workers' in result['guidance'] and 'per-route capacity' in result['guidance']
    assert 'endpoint:unrelated' not in json.dumps(result)
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_preview_leaves_unknown_route_capacity_unknown(tmp_path):
    scenario = _Scenario(tmp_path)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert all('configured_route_capacity' not in row for row in result['workloads'])


@pytest.mark.parametrize('phase, file_reads', [
    ('operation.repository-analysis.reviewer', False),
    ('operation.repository-tool.reviewer', True),
])
def test_preview_distinguishes_repository_reads_from_other_review_tools(tmp_path, phase, file_reads):
    scenario = _Scenario(tmp_path)
    for spec in scenario.workloads:
        if spec['role'] == 'reviewer':
            spec['routing_phase'] = phase
    before = deepcopy(scenario.workloads)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    reviews = [r for r in result['workloads'] if r['workload_id'] in {'ra', 'rb'}]
    assert all(r['tool_access']['repository_file_reads'] is file_reads for r in reviews)
    assert all(r['status'] == 'dependent_evidence_pending' for r in reviews)
    assert 'native CLI working directory' in result['guidance']
    assert scenario.workloads == before
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_media_phase_refusal_names_the_scope_and_correct_observer_previews_without_effects(tmp_path):
    from .test_mediated_application_services import _specialist_service
    scenario = _Scenario(tmp_path, create_capsules=False)
    calls = []
    scenario.fabric._application_services = _specialist_service('vme.projects', calls)
    for spec in scenario.workloads:
        scenario.fabric.create_capsule(
            capsule_id=spec['capsule_id'], parent_capsule_id='rocko', capsule_kind=spec['role'],
            origin='delegated', name=spec['capsule_id'], objective='Inspect saved media evidence.',
            isolation_level='logical', project_ids=(), capability_ids=('vme.projects',),
            can_create_children=False, max_descendant_depth=0,
            command_id='create-' + spec['capsule_id'], model_route_ref='model-route:' + spec['role'])
    worker = next(spec for spec in scenario.workloads if spec['workload_id'] == 'wa')
    worker['routing_phase'] = 'operation.application-service.worker'
    before = scenario.fabric.agent_graph.snapshot()
    with pytest.raises(RuntimeError) as caught:
        scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    message = str(caught.value)
    assert 'application.services' in message
    assert "phase='operation.application-service.worker'" in message
    assert "capsule='workflow-wa'" in message
    assert 'matching observation phase' in message
    assert scenario.fabric.agent_graph.snapshot() == before
    assert not calls and not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    worker['routing_phase'] = 'operation.vme-media-observation.worker'
    preview = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    row = next(row for row in preview['workloads'] if row['workload_id'] == 'wa')
    assert row['tool_access']['mediated_executable_tools'] is True
    assert row['tool_access']['mediated_tool_count'] > 0
    assert not calls and not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
