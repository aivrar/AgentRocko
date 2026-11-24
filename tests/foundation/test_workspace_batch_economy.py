"""Existing multi-call economy through real authorities; model/native fixtures only."""
import hashlib
import json

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workspace_commands import command_result
from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority, _canonical_bytes
from . import test_task_workspace_authorization as task
from .test_orchestration_workflow import _decode, _payload
from .test_orchestration_workflow_runtime import _clear
from .test_orchestrator_fabric import _ToolExecutor
from .test_task_workspace_authorization import Adapter, COMMAND, CONTENT


class BatchedWorker(Adapter):
    def __init__(self, *, stale=False):
        super().__init__('worker')
        self.stale = stale

    def execute(self, request, **kwargs):
        step = len(self.requests)
        if step == 0:
            return super().execute(request, **kwargs)
        results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
        if step == 1:
            assert results[-1]['status'] == 'succeeded'
            preimage = results[-1]['result']['result']['sha256']
            calls = (
                ModelToolCall('batch-write', 'application_workspaces_write_file', {
                    'experiment_id': 'copy', 'path': self.write_path,
                    'expected_sha256': '0' * 64 if self.stale else preimage, 'content': CONTENT}),
                ModelToolCall('batch-test', 'application_workspaces_run_tests', {
                    'experiment_id': 'copy', 'run_id': 'tests', **COMMAND}),
            )
            self.responses.append(('', calls))
        else:
            assert step == 2
            write, verifier = results[-2:]
            assert verifier['status'] == 'succeeded'
            assert verifier['result']['result']['returncode'] == 0
            if self.stale:
                assert write['status'] == 'failed'
                report = {'status': 'failed', 'path': self.write_path, 'run_id': 'tests',
                          'reason': 'Write rejected; the verifier ran without applying the requested edit.',
                          'write_failure_receipt': write['receipt']['terminal_event_hash']}
            else:
                assert write['status'] == 'succeeded'
                report = {'path': self.write_path, 'sha256': hashlib.sha256(CONTENT.encode()).hexdigest(),
                          'run_id': 'tests'}
            self.responses.append((json.dumps(report), ()))
        return _ToolExecutor.execute(self, request, **kwargs)


class RejectingReviewer(Adapter):
    def __init__(self):
        super().__init__('reviewer')

    def execute(self, request, **kwargs):
        step = len(self.requests)
        document = _payload(request)
        worker = _decode(document['dependencies'][0]['output'])
        assert worker['status'] == 'failed'
        results = [json.loads(m.content) for m in request.messages if m.role == 'tool']
        if results:
            assert results[-1]['status'] == 'succeeded'
        if step == 0:
            tool, arguments = 'file', {'experiment_id': 'copy', 'path': self.write_path}
        elif step == 1:
            assert results[-1]['result']['result']['content'] != CONTENT
            tool, arguments = 'test_result', {'experiment_id': 'copy', 'run_id': 'tests'}
        elif step == 2:
            assert results[-1]['result']['result']['returncode'] == 0
            tool, arguments = 'changes', {'experiment_id': 'copy'}
        else:
            assert step == 3 and results[-1]['result']['result']['changes'] == []
            verdict = {'schema_version': 2, 'plan_sha256': document['plan_sha256'],
                       'verdict': 'rejected',
                       'summary': 'The requested file change is absent; a passing fixture command does not establish it.',
                       'evidence_sha256': [d['artifact_sha256'] for d in document['dependencies']],
                       'blocking_findings': [{'workload_id': 'edit', 'kind': 'repairable',
                                              'detail': 'The stale write failed and the copy remains unchanged.'}],
                       'suggested_tasks': []}
            self.responses.append((json.dumps(verdict), ()))
            return _ToolExecutor.execute(self, request, **kwargs)
        self.responses.append(('', (ModelToolCall('reviewer-' + str(step),
                                                'application_workspaces_' + tool, arguments),)))
        return _ToolExecutor.execute(self, request, **kwargs)


def _setup(root, monkeypatch, *, batch, stale=False):
    root.mkdir()

    def adapter(role):
        if role == 'worker' and batch:
            return BatchedWorker(stale=stale)
        return RejectingReviewer() if stale else Adapter(role)

    monkeypatch.setattr(task, 'Adapter', adapter)
    env = task.setup_task(root, monkeypatch)
    env.observed_native_source = []

    def observe_source():
        authority = env.fabric.workspace_experiments
        branch = WorkspaceExperimentAuthority(authority.database_path, workspace_root=env.root,
                                              artifact_store=authority.artifact_store)
        files, total = branch._scan(('.',), store_artifacts=False, owner_id=None, cancel_check=None)
        argv = env.native.calls[-1][1]
        assert json.loads(argv[argv.index('--command') + 1]) == ['python', *COMMAND['arguments']]
        env.observed_native_source.append({
            'content': (env.root / 'pyproject.toml').read_bytes(),
            'source_sha256': hashlib.sha256(_canonical_bytes(files)).hexdigest(), 'source_bytes': total})

    env.native.before_result = observe_source
    return env


def _effect_receipts(env, outcome):
    operation = env.fabric._operation_authority(outcome['rounds'][0]['operation_id'])
    events = env.fabric.event_store.read_stream(operation.stream_id)
    prepared = {e.payload['invocation_sha256']: e.payload['invocation']['tool_id']
                for e in events if e.event_type == 'mediated_tool.prepared'}
    effect_ids = {'application.workspaces.write_file', 'application.workspaces.run_tests'}
    terminals = [e for e in events if e.event_type in {'mediated_tool.succeeded', 'mediated_tool.failed'}
                 and prepared.get(e.payload['invocation_sha256']) in effect_ids]
    approvals = [e for e in events if e.event_type == 'mediated_tool.approved']
    assert len(terminals) == len(approvals) == 2
    assert len({e.payload['invocation_sha256'] for e in terminals}) == 2
    grants = [dict(e.payload['approval']['task_grant']) for e in approvals]
    assert grants[0] == grants[1]
    canonical_grant = env.auth._records(env.owner, 'task')[0]
    assert grants[0] == {key: getattr(canonical_grant, key) for key in ('stream_id', 'event_id', 'event_hash')}
    assert all(e.payload['approval_id'] for e in terminals)
    return [{'tool_id': prepared[e.payload['invocation_sha256']], 'status': e.payload['status'],
             'invocation_sha256': e.payload['invocation_sha256'], 'event_hash': e.event_hash}
            for e in terminals]


def _measure(env, outcome):
    receipts = _effect_receipts(env, outcome)
    assert [r['tool_id'] for r in receipts] == [
        'application.workspaces.write_file', 'application.workspaces.run_tests']
    assert len(env.native.calls) == len(env.observed_native_source) == 1
    saved = command_result(env.fabric.workspace_experiments, env.fabric, 'copy', 'tests', principal_id='user')
    assert saved['command'] == COMMAND
    observed = env.observed_native_source[0]
    assert saved['source_sha256'] == observed['source_sha256']
    assert saved['source_bytes'] == observed['source_bytes']
    worker_report = _decode(_payload(env.reviewer.requests[0])['dependencies'][0]['output'])
    counts = (len(env.worker.requests), len(env.reviewer.requests), len(env.native.calls))
    reservations = len(env.auth._records(env.owner, 'task'))
    assert reservations == 3  # One grant, one write reservation, one run reservation.
    assert task.run(env)['status'] == outcome['status']
    assert counts == (len(env.worker.requests), len(env.reviewer.requests), len(env.native.calls))
    assert len(env.auth._records(env.owner, 'task')) == reservations
    assert _effect_receipts(env, outcome) == receipts
    return {'status': outcome['status'], 'worker_requests': counts[0], 'reviewer_requests': counts[1],
            'native_fixture_calls': counts[2], 'effect_receipts': receipts, 'worker_report': worker_report,
            'tested_source_sha256': saved['source_sha256'], 'test_returncode': saved['returncode'],
            'final_file_sha256': hashlib.sha256((env.root / 'pyproject.toml').read_bytes()).hexdigest(),
            'replay_additional_calls': 0, 'replay_additional_effect_receipts': 0}


def test_existing_batch_saves_one_worker_request_with_same_verified_result(tmp_path, monkeypatch, record_property):
    measurements = []
    for name, batch in (('sequential', False), ('batched', True)):
        env = _setup(tmp_path / name, monkeypatch, batch=batch)
        original_source = (env.fabric.source_root / 'pyproject.toml').read_bytes()
        try:
            outcome = task.run(env)
            assert outcome['status'] == 'accepted', outcome
            assert (env.root / 'pyproject.toml').read_bytes() == CONTENT.encode()
            assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == original_source
            assert env.observed_native_source[0]['content'] == CONTENT.encode()
            measurements.append(_measure(env, outcome))
        finally:
            _clear(env.broker)
    sequential, batched = measurements
    assert (sequential['worker_requests'], batched['worker_requests']) == (4, 3)
    assert sequential['reviewer_requests'] == batched['reviewer_requests'] == 4
    assert sequential['worker_report'] == batched['worker_report']
    assert sequential['final_file_sha256'] == batched['final_file_sha256']
    assert sequential['tested_source_sha256'] == batched['tested_source_sha256']
    assert all(r['status'] == 'succeeded' for m in measurements for r in m['effect_receipts'])
    record_property('measurement', json.dumps({'sequential': sequential, 'batched': batched}, sort_keys=True))


def test_stale_write_batch_runs_verifier_on_unchanged_copy_and_is_rejected(tmp_path, monkeypatch, record_property):
    env = _setup(tmp_path / 'stale', monkeypatch, batch=True, stale=True)
    original = (env.root / 'pyproject.toml').read_bytes()
    original_source = (env.fabric.source_root / 'pyproject.toml').read_bytes()
    assert original != CONTENT.encode()
    try:
        outcome = task.run(env)
        assert outcome['status'] == 'blocked', outcome
        assert (env.root / 'pyproject.toml').read_bytes() == original
        assert (env.fabric.source_root / 'pyproject.toml').read_bytes() == original_source
        assert env.observed_native_source[0]['content'] == original
        measured = _measure(env, outcome)
        assert (measured['worker_requests'], measured['reviewer_requests']) == (3, 4)
        assert [r['status'] for r in measured['effect_receipts']] == ['failed', 'succeeded']
        assert measured['worker_report']['status'] == 'failed'
        assert measured['worker_report']['write_failure_receipt'] == measured['effect_receipts'][0]['event_hash']
        assert measured['test_returncode'] == 0
        record_property('measurement', json.dumps(measured, sort_keys=True))
    finally:
        _clear(env.broker)
