"""Intermediate edit links preserve canonical evidence and private history grants."""
import hashlib
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from agent_rocko.execution_archive_sources import ExecutionSourceReader
from agent_rocko.historical_archive import HistoricalRecallAuthority
from agent_rocko.mediated_tool_contracts import MediatedToolApproval, MediatedToolApprovalRequired
from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.operation_edit_evidence import operation_edit_evidence
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from .test_execution_archive import _archive
from .test_execution_archive_sources import _append, _output, _run
from .test_mediated_tool_execution import _environment, _executor
from .test_orchestrator_execution_archive import fixture


def _authority(*owners):
    return HistoricalRecallAuthority('reader', owners, ())


def _edits(tmp_path, count=2):
    env = _environment(tmp_path)
    path = tmp_path / 'source.py'
    calls = []
    registry = MediatedToolRegistry()
    def write(_context, args):
        content = args['content'].encode()
        path.write_bytes(content)
        calls.append(content)
        return {'capability_id': 'workspaces.manage', 'ok': True, 'result': {
            'path': 'source.py', 'sha256': hashlib.sha256(content).hexdigest()}}
    registry.register(MediatedToolDefinition(
        tool_id='application.workspaces.write_file', version='1.0.0', description='Write fixture source.',
        category='fixture', effect='workspace_write', required_authorities=('repository.read', 'tool.invoke'),
        required_skill_ids=('repository.tool-inspect',), approval_required=True, max_result_bytes=4096,
        argument_schema={'type': 'object', 'properties': {'content': {'type': 'string'}},
                         'required': ['content'], 'additionalProperties': False}), write)
    registry.seal()
    executor = _executor(env, registry)
    for i in range(count):
        invocation = env.invocation(f'edit-{i}', tool_id='application.workspaces.write_file',
                                    arguments={'content': f'# version {i}\nvalue = {i}\n'})
        with pytest.raises(MediatedToolApprovalRequired):
            executor.execute(invocation, env.binding)
        now = time.time_ns()
        executor.approve(invocation, env.binding, MediatedToolApproval(
            f'approval-{i}', invocation.invocation_sha256, 'user', now - 1_000_000, now + 60_000_000_000))
        executor.execute(invocation, env.binding)
    return env, calls


def _summary(env, authority=None):
    snapshot, events = env.graph.snapshot_with_events()
    return operation_edit_evidence(env.event_store, env.artifact_store, snapshot.as_dict(), events,
                                   authority or (lambda: _authority('capsule-tool-worker')))


def test_completed_output_retains_exact_intermediate_writes_without_index_refresh(tmp_path):
    env, calls = _edits(tmp_path)
    _output(env)
    before = env.graph.snapshot_with_events()[1]
    index = _archive(env, tmp_path)
    summary = _summary(env)
    assert len(summary['edits']) == 2 and summary['omitted_edit_count'] == 0
    assert summary['coverage_complete'] is False
    assert '# version' not in json.dumps(summary)
    for row, expected in zip(summary['edits'], reversed(calls)):
        request = row['arguments']['next_read']['request'].copy()
        assert request.pop('action') == 'recall_execution'
        page = index.recall(**request, authority=lambda: _authority('capsule-tool-worker'))
        assert json.loads(page['content'])['content'].encode() == expected
        result = row['result']['next_read']['request'].copy()
        result.pop('action')
        saved = index.recall(**result, authority=lambda: _authority('capsule-tool-worker'))
        assert json.loads(saved['content'])['result']['sha256'] == hashlib.sha256(expected).hexdigest()
    with sqlite3.connect(index.database_path) as db:
        assert db.execute('SELECT count(*) FROM execution_archive_records').fetchone()[0] == 0
    assert env.graph.snapshot_with_events()[1] == before and len(calls) == 2


def test_operation_projection_includes_completed_worker_edit_links(tmp_path):
    env, _ = _edits(tmp_path)
    output = _output(env)
    fabric = SimpleNamespace(
        _operation_authority=lambda _id: env.graph,
        _outputs_from_events=OrchestratorFabric._outputs_from_events,
        _operation_plan_from_events=lambda *args: ({'workflow_context': {}, 'workloads': []}, None),
        _operation_output_page=lambda *args, **kwargs: {'content': 'Published evidence', 'complete': True,
            'workload_id': 'tool-workload-1'},
        capsule_permission_allowed=lambda **kwargs: True, require_capsule_permission=lambda **kwargs: None,
        history_authority=lambda _id: _authority('capsule-tool-worker'),
        event_store=env.event_store, artifact_store=env.artifact_store,
        _nested_workflows=None,  # the fabric's own default (orchestrator_fabric.py:690): no nested workflows
    )
    result = OrchestratorFabric.operation_with_output_pages(fabric, env.graph.operation_id, principal_id='reader')
    assert output.payload['workload_id'] in result['outputs']
    assert len(result['edit_evidence']['edits']) == 2


def test_edit_locator_does_not_grant_owner_access_to_worker_history(tmp_path):
    env, _ = _edits(tmp_path)
    assert _summary(env, lambda: _authority('capsule-rocko')) is None
    summary = _summary(env)
    request = summary['edits'][0]['arguments']['next_read']['request'].copy()
    request.pop('action')
    index = _archive(env, tmp_path)
    with pytest.raises(PermissionError, match='not readable'):
        index.recall(**request, authority=lambda: _authority('capsule-rocko'))


def test_permission_revocation_during_projection_and_direct_recall_refuses(tmp_path):
    env, _ = _edits(tmp_path)
    calls = []
    def authority():
        calls.append(1)
        return _authority('capsule-tool-worker') if len(calls) == 1 else _authority()
    with pytest.raises(PermissionError):
        _summary(env, authority)
    reference = _summary(env)['edits'][0]['arguments']['next_read']['request'].copy()
    reference.pop('action')
    calls.clear()
    with pytest.raises(PermissionError):
        _archive(env, tmp_path).recall(**reference, authority=authority)


def test_edit_links_are_bounded_and_never_call_incomplete_binding_success(tmp_path):
    env, _ = _edits(tmp_path, count=7)
    value = _summary(env)
    assert 0 < len(value['edits']) <= 4
    assert value['omitted_edit_count'] == 7 - len(value['edits'])
    assert len(json.dumps(value, ensure_ascii=False).encode()) <= 4096
    prepared = next(e for e in reversed(env.graph.snapshot_with_events()[1]) if e.event_type == 'mediated_tool.prepared')
    _append(env, 'mediated_tool.prepared', dict(prepared.payload), prepared.correlation_id)
    value = _summary(env)
    assert value['unverifiable_edit_count'] == 1
    assert all(row['arguments']['event_hash'] != prepared.event_hash for row in value['edits'])


def test_revocation_also_hides_unverifiable_record_counts(tmp_path):
    env, _ = _edits(tmp_path, count=1)
    prepared = next(e for e in env.graph.snapshot_with_events()[1] if e.event_type == 'mediated_tool.prepared')
    _append(env, 'mediated_tool.prepared', dict(prepared.payload), prepared.correlation_id)
    observations = []
    def authority():
        observations.append(1)
        return _authority('capsule-tool-worker') if len(observations) == 1 else _authority()
    with pytest.raises(PermissionError):
        _summary(env, authority)


@pytest.mark.parametrize('change', [
    {'record_id': '0' * 64}, {'sequence': 999999}, {'stream_id': 'operation/missing'},
])
def test_direct_locator_unknown_or_mismatched_source_is_not_disclosed(tmp_path, change):
    env = _environment(tmp_path)
    _, prepared, _ = _run(env)
    metadata = ExecutionSourceReader(env.event_store, env.artifact_store).resolve(prepared.stream_id, prepared.sequence).metadata
    fields = {key: metadata[key] for key in ('record_id', 'stream_id', 'sequence')}
    fields.update(change)
    with pytest.raises(PermissionError, match='not readable'):
        _archive(env, tmp_path).recall(**fields, authority=lambda: _authority('capsule-tool-worker'))


@pytest.mark.parametrize('coordinates', [{'stream_id': 'operation/test'}, {'sequence': 1},
                                       {'stream_id': 'operation/test', 'sequence': True},
                                       {'stream_id': 'operation/test', 'sequence': 0}])
def test_direct_locator_requires_exact_paired_coordinates(tmp_path, coordinates):
    env = _environment(tmp_path)
    with pytest.raises(ValueError):
        _archive(env, tmp_path).recall('0' * 64, authority=lambda: _authority('capsule-tool-worker'), **coordinates)


def test_history_service_follows_host_locator_without_index_and_denies_other_owner(fixture):
    fabric, invoke, validator = fixture
    from agent_rocko.contract_spine.json_value import thaw_json_value
    hit = invoke('capsule/capsule-tool-worker', action='search_execution', selector='arguments').result['hits'][0]
    with sqlite3.connect(fabric.execution_archive.database_path) as db:
        db.execute('DELETE FROM execution_archive_records')
    fields = {'action': 'recall_execution', 'record_id': hit['record_id'],
              'stream_id': hit['stream_id'], 'sequence': str(hit['sequence']), 'offset': '0', 'limit': '4096'}
    allowed = invoke('capsule/capsule-tool-worker', **fields)
    assert allowed.status == 200 and json.loads(allowed.result['content']) == {'value': 3}
    validator.validate(thaw_json_value(allowed.result))
    assert invoke('capsule/rocko', **fields).status == 403
    assert invoke('capsule/capsule-tool-worker', **{**fields, 'record_id': '0' * 64}).status == 403
