"""Exact retained assignment reads: permissions, integrity, paging and snapshot reporting."""
import hashlib
import json

import pytest

from agent_rocko.api_contracts import generate_openapi_document, load_api_examples
from agent_rocko.orchestration_workflow_plan import make_context
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry, _context, _plain
from .test_workflow_task_requirements import create_from_user


@pytest.fixture
def saved(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    original = 'Exact user requirements: \U0001f680 e\u0301 <inert>\n' * 150
    create_from_user(scenario, runtime, original)
    config = scenario.controller._journal(scenario.workflow_id).snapshot()['config']
    context = make_context(scenario.workflow_id, 0, scenario.workloads, {}, [],
                           original_request=config['original_request'])
    prepared = scenario.fabric.create_operation(
        operation_id='saved-assignment-op', owner_capsule_id='rocko', workloads=scenario.workloads,
        attached_client_ids=(), command_id='saved-assignment-create', _workflow_context=context)
    registry = _registry(scenario, runtime)
    return scenario, runtime, registry, prepared, original


def read(registry, **changes):
    principal = changes.pop('principal', 'capsule/rocko')
    return registry.invoke('orchestrators.read', _context(principal=principal), {
        'action': 'assignment', 'operation_id': 'saved-assignment-op', 'workload_id': 'wa', **changes})


def test_assignment_pages_preserve_bound_original_and_do_not_start_work(saved):
    scenario, _, registry, prepared, original = saved
    head = scenario.fabric.operation('saved-assignment-op')
    chunks, hashes = [], set()
    query = dict(limit=3000, offset=0)
    for _ in range(12):
        response = read(registry, **query)
        assert response.ok, response.error_message
        page = _plain(response.result)
        assert page['plan_artifact'] == prepared['plan_artifact']
        assert page['instruction_authority'] is False and page['format'] == 'json'
        assert page['offset_unit'] == 'characters' and len(page['content']) <= 3000
        chunks.append(page['content'])
        hashes.add(page['content_sha256'])
        if page['complete']:
            assert page['next_read'] is None and page['next_offset'] is None
            break
        target = page['next_read']
        assert target['capability_id'] == 'orchestrators.read'
        assert target['request']['workload_id'] == 'wa' and target['request']['action'] == 'assignment'
        query = target['request']
    else:
        pytest.fail('Assignment paging did not terminate')
    content = ''.join(chunks)
    assert hashes == {hashlib.sha256(content.encode()).hexdigest()}
    document = json.loads(content)
    assert document['assignment'] == next(s for s in scenario.workloads if s['workload_id'] == 'wa')
    assert document['original_request']['content'] == original
    assert scenario.fabric.operation('saved-assignment-op') == head
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0


def test_assignment_denies_child_before_reading_artifacts_and_omits_links(saved, monkeypatch):
    scenario, _, registry, prepared, _ = saved
    task = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['original_request']['artifact']
    forbidden = {prepared['plan_artifact']['sha256'], task['sha256']}
    actual_read = scenario.fabric.artifact_store.read
    def checked_read(reference):
        # Permission checks themselves may read retained capsule metadata.
        assert reference.sha256 not in forbidden, 'Unauthorized read reached assignment content'
        return actual_read(reference)
    monkeypatch.setattr(scenario.fabric.artifact_store, 'read', checked_read)
    assert read(registry, principal='capsule/workflow-wa').status == 403
    metadata = registry.invoke('orchestrators.read', _context(principal='capsule/workflow-wa'), {
        'action':'operation', 'operation_id':'saved-assignment-op'})
    assert metadata.ok and 'assignment_reads' not in metadata.result


def test_assignment_discovery_works_before_outputs_exist(saved):
    scenario, _, registry, _, _ = saved
    result = registry.invoke('orchestrators.read', _context(principal='capsule/rocko'), {
        'action':'operation', 'operation_id':'saved-assignment-op'})
    assert result.ok
    assert not result.result['outputs']
    assert set(result.result['assignment_reads']) == {s['workload_id'] for s in scenario.workloads}
    assert result.result['assignment_reads_omitted'] == 0
    request = _plain(result.result['assignment_reads']['ra']['request'])
    assert read(registry, **request).ok


def test_assignment_without_inherited_request_remains_readable(saved):
    scenario, _, registry, _, _ = saved
    scenario.fabric.create_operation(
        operation_id='manual-assignment', owner_capsule_id='rocko', workloads=scenario.workloads,
        attached_client_ids=(), command_id='manual-assignment-create')
    result = read(registry, operation_id='manual-assignment')
    assert result.ok and result.result['complete']
    document = json.loads(result.result['content'])
    assert document['original_request'] is None
    assert document['assignment']['prompt'] == 'Perform bounded assignment wa.'


def test_assignment_rechecks_permission_before_returning_content(saved, monkeypatch):
    scenario, _, registry, _, _ = saved
    real = scenario.fabric.require_capsule_permission
    calls = []
    def revoke(**request):
        calls.append(request)
        if len(calls) == 2:
            raise PermissionError('Content grant revoked during read')
        return real(**request)
    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', revoke)
    assert read(registry).status == 403
    assert len(calls) == 2


@pytest.mark.parametrize('changes', [{'limit':0}, {'limit':16001}, {'limit':True},
    {'offset':-1}, {'offset':True}, {'offset':2**31}, {'offset':1000000},
    {'workload_id':'missing'}, {'unexpected':True}])
def test_assignment_rejects_invalid_pages_and_workload_ids(saved, changes):
    assert read(saved[2], **changes).status == 400


@pytest.mark.parametrize('which', ['plan', 'original'])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_assignment_refuses_corrupt_saved_artifact(saved, which):
    scenario, _, registry, prepared, _ = saved
    reference = prepared['plan_artifact']
    if which == 'original':
        reference = scenario.controller._journal(scenario.workflow_id).snapshot()['config']['original_request']['artifact']
    store = scenario.fabric.artifact_store
    # Use the retained artifact location; no event or receipt is rewritten.
    path = store.root / reference['relative_path']
    path.write_bytes(b'corrupted')
    response = read(registry)
    assert not response.ok and not response.result


def test_delivery_snapshot_does_not_advance_state(saved, monkeypatch):
    scenario, runtime, registry, _, _ = saved
    delivery = {'state':'delivering', 'revision':1, 'request_id':'workflow-completion-test'}
    monkeypatch.setattr(runtime.delivery, 'status', lambda _id: dict(delivery))
    result = registry.invoke('orchestrators.read', _context(), {
        'action':'workflow', 'workflow_id':scenario.workflow_id})
    assert result.ok
    assert _plain(result.result['delivery']) == delivery
    note = result.result['delivery_observation']
    assert note['semantics'] == 'snapshot' and note['state'] == 'delivering' and note['revision'] == 1
    assert note['observed_at_ns'] > 0
    assert 'until its response is saved' in note['reporting_guidance']
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_assignment_api_example_and_read_action_discovery_match(saved):
    registry = saved[2]
    capabilities = registry.invoke('orchestrators.read', _context(), {'action':'capabilities'})
    assert 'assignment' in capabilities.result['actions']
    document = generate_openapi_document()
    parameters = document['paths']['/api/v1/orchestrators']['get']['parameters']
    actions = next(p['schema']['enum'] for p in parameters if p.get('name') == 'action')
    assert {'assignment','output_evidence','workflow_builds','chat_work_activity'} <= set(actions)
    example = next(x for x in load_api_examples()['examples'] if x['id']=='orchestrator-saved-assignment')
    assert example['query']['action'] == 'assignment'
