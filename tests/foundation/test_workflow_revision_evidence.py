"""Exact saved evidence reaches a correction and its review without rerunning the source."""
import hashlib
import json
from copy import deepcopy

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.workflow_revisions import revision_draft, validate_revision_source
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import READ, MANAGE, _context, _invoke, _ok, _plain, _registry
from .test_workflow_revisions import source


def _ready(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    scenario.run()
    draft = revision_draft(scenario.controller, scenario.workflow_id)
    request = source(draft)
    selected = next(row for row in draft['source_outputs'] if row['workload_id'] == 'wa')
    request['source_outputs'] = [{key: selected[key] for key in ('workload_id', 'artifact_sha256')}]
    request['source_outputs'][0]['target_workload_ids'] = ['wa']
    return scenario, request


def test_exact_output_reaches_worker_and_review_and_replay_keeps_source_immutable(tmp_path):
    scenario, selection = _ready(tmp_path)
    controller = scenario.controller
    original = controller._journal(scenario.workflow_id).snapshot()
    prior = controller.read(scenario.workflow_id)['outputs']['wa']['artifact']
    body = controller._text_artifact(prior)
    assert hashlib.sha256(body.encode()).hexdigest() == selection['source_outputs'][0]['artifact_sha256']
    registry = _registry(scenario)
    requested = deepcopy(scenario.workloads)
    preview = _plain(_ok(_invoke(registry, READ, {
        'action': 'workload_context', 'owner_capsule_id': 'rocko', 'workloads': requested,
        'revision_source': json.dumps(selection),
    }, _context(principal='system'))))
    create = {'action': 'create_workflow', 'workflow_id': 'corrected', 'owner_capsule_id': 'rocko',
              'workloads': requested, 'policy': {}, 'revision_source': selection, 'command_id': 'correct'}
    count = len(scenario.worker.requests)
    result = _plain(_ok(_invoke(registry, MANAGE, create)))
    assert _plain(_ok(_invoke(registry, MANAGE, create))) == result
    assert len(scenario.worker.requests) == count  # Reading, preview and Save never dispatch.
    assert requested == scenario.workloads
    reopened = OrchestrationWorkflowController(scenario.fabric)
    copied = reopened._journal('corrected').snapshot()['config']['original_workloads']
    assert preview == controller.preview_context(owner_capsule_id='rocko', workloads=copied)
    assignment = next(row for row in copied if row['workload_id'] == 'wa')
    evidence = json.loads(assignment['prompt'].split('additional authority):\n')[1])
    assert evidence['output'] == body
    assert evidence['artifact_sha256'] == prior['sha256']
    assert evidence['workflow_id'] == scenario.workflow_id
    assert 'Host-copied' not in next(row for row in copied if row['workload_id'] == 'wb')['prompt']
    scenario.workloads = copied
    outcome = reopened.run(workflow_id='corrected', run_id='corrected-run')
    assert outcome['status'] == 'accepted' and outcome['resource_status'] == 'clear'
    worker = next(doc for doc in scenario.worker.payloads[count:] if doc['assignment']['workload_id'] == 'wa')
    reviewer = next(doc for doc in scenario.reviewer.payloads[-2:] if doc['assignment']['workload_id'] == 'ra')
    assert worker['assignment'] == assignment
    assert reviewer['dependencies'][0]['assignment'] == assignment
    assert controller._journal(scenario.workflow_id).snapshot() == original
    changed = deepcopy(create)
    changed['revision_source']['rationale'] += ' changed'
    assert not _invoke(registry, MANAGE, changed).ok


@pytest.mark.parametrize('defect', ['hash', 'missing', 'reviewer_target', 'extra_path', 'duplicates'])
def test_invalid_evidence_selection_has_no_new_workflow_or_execution(tmp_path, defect):
    scenario, request = _ready(tmp_path)
    selected = request['source_outputs'][0]
    if defect == 'hash':
        selected['artifact_sha256'] = '0' * 64
    elif defect == 'missing':
        selected['workload_id'] = 'unknown'
    elif defect == 'reviewer_target':
        selected['target_workload_ids'] = ['ra']
    elif defect == 'extra_path':
        selected['path'] = '../private'
    else:
        request['source_outputs'].append(deepcopy(selected))
    count = len(scenario.worker.requests)
    with pytest.raises(ValueError) as failure:
        scenario.controller.create(workflow_id='bad-evidence', owner_capsule_id='rocko',
            workloads=scenario.workloads, policy={}, command_id='bad', revision_source=request)
    if defect == 'reviewer_target':
        assert 'target_workload_ids' in str(failure.value)
        assert 'Valid new worker IDs: ["wa","wb"]' in str(failure.value)
        assert 'No new workflow was saved or run' in str(failure.value)
    assert scenario.controller._journal('bad-evidence')._read() is None
    assert len(scenario.worker.requests) == count


@pytest.mark.parametrize('field', ['accepted_suggestions[].workload_id',
                                  'source_outputs[].target_workload_ids'])
def test_worker_target_hint_survives_the_actual_service_error_limit(field):
    from agent_rocko.application_services import ApplicationServiceError
    from agent_rocko.workflow_revisions import _worker_target_hint

    workers = {('long-worker-' + str(i) + '-' + 'x' * 180): {} for i in range(12)}
    message = _worker_target_hint(workers, field)
    error = ApplicationServiceError('orchestrators.manage.invalid_request', message)
    assert error.message == message
    assert message.startswith('No new workflow was saved or run.')
    assert field in message and message.endswith('so an entry that only a reviewer needs can simply be removed.')
    choices = json.loads(message.split('Valid new worker IDs: ', 1)[1].split(' (+', 1)[0])
    assert choices and set(choices) <= set(workers)
    assert len(message.encode('utf-8')) < 1024


def test_evidence_bound_is_checked_before_loading_any_output(tmp_path, monkeypatch):
    scenario, request = _ready(tmp_path)
    real_projection = scenario.controller._projection
    def oversized(snapshot):
        result = real_projection(snapshot)
        result['outputs']['wa']['artifact']['size_bytes'] = 32769
        return result
    def unexpected_read(ref):
        pytest.fail('oversized artifact must not be buffered')
    # Projection reads review evidence; construct it before installing the read trap.
    cached = oversized(scenario.controller._journal(scenario.workflow_id).snapshot())
    monkeypatch.setattr(scenario.controller, '_projection', lambda snapshot: cached)
    monkeypatch.setattr(scenario.controller, '_text_artifact', unexpected_read)
    with pytest.raises(ValueError, match='32 KiB'):
        scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads,
            revision_source=request)


def test_preview_and_draft_do_not_expose_evidence_to_an_unshared_caller(tmp_path):
    scenario, request = _ready(tmp_path)
    registry = _registry(scenario)
    caller = _context(principal='capsule/private-observer')
    for payload in ({'action': 'workflow_draft', 'workflow_id': scenario.workflow_id},
                    {'action': 'workload_context', 'owner_capsule_id': 'rocko',
                     'workloads': scenario.workloads, 'revision_source': request}):
        assert not _invoke(registry, READ, payload, caller).ok


def test_saved_output_selection_is_only_advertised_in_discovery40():
    from agent_rocko.mediated_application_services import _typed_request
    tool = 'application.orchestrators.create_workflow'
    for version in (28, 38, 39):
        old = _typed_request(tool, discovery_version=version)
        assert 'source_outputs' not in old['schema']['properties']['revision_source']['properties']
    new = _typed_request(tool, discovery_version=40)
    assert 'source_outputs' in new['schema']['properties']['revision_source']['properties']
    assert validate_revision_source({'workflow_id': 'old', 'revision': 1,
        'rationale': 'No new evidence.', 'accepted_suggestions': []})
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    services = _specialist_service('orchestrators.manage', [])
    catalog = application_service_tool_catalog(services, principal_id='system', discovery_version=40)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=40)
    assert registry.catalog_sha256
