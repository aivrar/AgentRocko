"""Failed authors retain discoverable effect identities without private bodies."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.operation_partial_work import partial_work_summary
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry


def prepared_work(tmp_path, *, state='failed', call_count=1):
    env, calls = _environment(tmp_path), []
    registry = MediatedToolRegistry()
    tool = 'application.self_build.prepare_saved'
    def handler(_context, _args):
        calls.append(1)
        return dict(capability_id='self_build.manage', ok=True, result=dict(
            candidate_id='candidate-test-existing', qualification_execution_performed=False,
            promotion_performed=False, private_text='private-worker-body'))
    registry.register(MediatedToolDefinition(tool_id=tool, version='1.0.0', description='Fixture preparation receipt.',
        category='fixture', effect='read_only', required_authorities=('repository.read','tool.invoke'),
        required_skill_ids=('repository.tool-inspect',), approval_required=False, max_result_bytes=4096,
        argument_schema={'type':'object','properties':{},'required':[],'additionalProperties':False}), handler)
    registry.seal()
    executor = _executor(env, registry)
    for index in range(call_count):
        executor.execute(env.invocation(f'prepared-{index}', tool_id=tool, arguments={}), env.binding)
    if state == 'failed':
        before = env.graph.snapshot()
        env.graph.transition_workload('tool-workload-1', 'failed', expected_operation_revision=before.revision,
            expected_workload_attempt=1, observed_at_ns=time.time_ns(), command_id='author-empty',
            failure_reason='executor_error:empty_response')
    else:
        assert state == 'running'
    snapshot, events = env.graph.snapshot_with_events()
    return env, calls, snapshot.as_dict(), events


def test_failed_author_retains_exact_candidate_without_publishing_private_result(tmp_path):
    env, calls, operation, events = prepared_work(tmp_path)
    value = partial_work_summary(env.event_store, env.artifact_store, operation, events, {})
    assert value['tool_receipts'][0]['observed_build_result'] == dict(
        candidate_id='candidate-test-existing', qualification_execution_performed=False, promotion_performed=False)
    assert value['omitted_receipts'] == 0
    assert 'private-worker-body' not in json.dumps(value)
    assert calls == [1]
    assert env.graph.snapshot_with_events()[1] == events


@pytest.mark.parametrize('approved', [False, True])
def test_unapproved_tool_is_visible_without_private_arguments_or_crossed_ownership(tmp_path, approved):
    from agent_rocko.mediated_tool_contracts import MediatedToolApprovalRequired, MediatedToolApproval
    env = _environment(tmp_path)
    calls = []
    executor = _executor(env, _fixture_registry(lambda _context, args: calls.append(args), effect='workspace_write'))
    invocation = env.invocation('unapproved-request', tool_id='fixture.operation', arguments={'value': 4})
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(invocation, env.binding)
    if approved:
        now = time.time_ns()
        executor.approve(invocation, env.binding, MediatedToolApproval('approval-test', invocation.invocation_sha256,
            'operator-test', now-1_000_000, now+10_000_000_000))
    snapshot = env.graph.snapshot()
    env.graph.transition_workload('tool-workload-1', 'failed', expected_operation_revision=snapshot.revision,
        expected_workload_attempt=1, observed_at_ns=time.time_ns(), command_id='permission-denied',
        failure_reason='executor_error:MediatedToolPermissionDenied')
    snapshot, events = env.graph.snapshot_with_events()
    operation = snapshot.as_dict()
    value = partial_work_summary(env.event_store, env.artifact_store, operation, events, {})
    assert ('tool-workload-1: fixture.operation' in value['notice']) is (not approved)
    assert ('No exact approval' in value['notice']) is (not approved)
    assert not value['tool_receipts'] and not calls
    assert '"value"' not in json.dumps(value) and 'arguments' not in json.dumps(value)
    for key in ('operation_id', 'owner_capsule_id'):
        other = partial_work_summary(env.event_store, env.artifact_store, {**operation, key: 'foreign'}, events, {})
        assert 'fixture.operation' not in other['notice']
    foreign = {**operation, 'workloads': [{**row, 'owner_capsule_id': 'foreign'} for row in operation['workloads']]}
    assert 'fixture.operation' not in partial_work_summary(env.event_store, env.artifact_store, foreign, events, {})['notice']
    assert env.graph.snapshot_with_events()[1] == events


@pytest.mark.parametrize('state', ['failed', 'running'])
def test_other_operation_or_worker_binding_cannot_publish_candidate(tmp_path, state):
    env, _, operation, events = prepared_work(tmp_path, state=state)
    for key in ('operation_id', 'owner_capsule_id'):
        value = partial_work_summary(env.event_store, env.artifact_store,
            {**operation, key:'unrelated'}, events, {})
        assert not value['tool_receipts'] and value['unverifiable_receipts'] == 1


@pytest.mark.parametrize('state', ['failed', 'running'])
def test_operation_reader_checks_grant_before_body_and_again_before_return(tmp_path, monkeypatch, state):
    env, _, operation, events = prepared_work(tmp_path, state=state)
    result_hash = next(event.payload['result_artifact']['sha256'] for event in events
                       if event.event_type == 'mediated_tool.succeeded')
    allowed = False
    def require(**_kwargs):
        raise PermissionError('grant revoked')
    fabric = SimpleNamespace(_operation_authority=lambda _id:env.graph,
        _outputs_from_events=OrchestratorFabric._outputs_from_events,
        capsule_permission_allowed=lambda **_kwargs:allowed, require_capsule_permission=require,
        event_store=env.event_store, artifact_store=env.artifact_store, _nested_workflows=None)
    read = env.artifact_store.read
    reads = []
    monkeypatch.setattr(env.artifact_store, 'read', lambda artifact: reads.append(artifact.sha256) or read(artifact))
    value = OrchestratorFabric.operation_with_output_pages(fabric, operation['operation_id'], principal_id='reader')
    assert 'partial_work' not in value
    assert result_hash not in reads
    # Graph reconstruction may read its graph artifact; no tool body is disclosed.
    assert 'private-worker-body' not in json.dumps(value)
    allowed = True
    with pytest.raises(PermissionError, match='grant revoked'):
        OrchestratorFabric.operation_with_output_pages(fabric, operation['operation_id'], principal_id='reader')


def test_running_worker_exposes_bounded_verified_receipts_without_dispatch(tmp_path):
    env, calls, operation, events = prepared_work(tmp_path, state='running', call_count=12)
    value = partial_work_summary(env.event_store, env.artifact_store, operation, events, {})
    assert operation['workloads'][0]['state'] == 'running'
    count = len(value['tool_receipts'])
    # Eight is a ceiling. The independent source-verification budget can stop
    # earlier; disclose every omitted receipt instead of loosening that bound.
    assert 0 < count <= 8 and value['omitted_receipts'] == 12 - count
    assert value['unverifiable_receipts'] == 0 and value['raw_worker_content_included'] is False
    expected = [event.event_hash for event in reversed(events) if event.event_type == 'mediated_tool.succeeded'][:count]
    assert [row['event_hash'] for row in value['tool_receipts']] == expected
    assert 'may still be running' in value['notice'] and 'stopped' not in value['notice']
    assert 'private-worker-body' not in json.dumps(value)
    assert calls == [1] * 12 and env.graph.snapshot_with_events()[1] == events
    assert partial_work_summary(env.event_store, env.artifact_store, operation, events,
                                {'tool-workload-1': {'saved': True}}) is None

