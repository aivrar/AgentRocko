"""Exhausted delegated effect limits remain enforced and distinguishable."""
import hashlib

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.operation_partial_work import partial_work_summary
from .test_orchestrator_fabric import _ToolExecutor
from .test_task_workspace_authorization import COMMAND, CONTENT, setup_task, run
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('effect', ['write', 'run'])
def test_exhausted_effect_has_canonical_diagnostic_without_extra_effect(tmp_path, monkeypatch, effect):
    env = setup_task(tmp_path, monkeypatch)
    execute = env.worker.execute

    def repeat_effect(request, **kwargs):
        if len(env.worker.requests) == (2 if effect == 'write' else 3):
            if effect == 'write':
                name = 'application_workspaces_write_file'
                arguments = {'experiment_id': 'copy', 'path': 'pyproject.toml',
                    'expected_sha256': hashlib.sha256(CONTENT.encode()).hexdigest(),
                    'content': CONTENT + '# Must never be written\n'}
            else:
                name = 'application_workspaces_run_tests'
                arguments = {'experiment_id': 'copy', 'run_id': 'extra-tests', **COMMAND}
            env.worker.responses.append(('', (ModelToolCall('extra-effect', name, arguments),)))
            return _ToolExecutor.execute(env.worker, request, **kwargs)
        return execute(request, **kwargs)

    monkeypatch.setattr(env.worker, 'execute', repeat_effect)
    result = run(env)
    assert result['status'] == 'blocked'
    authority = env.fabric._operation_authority(result['rounds'][0]['operation_id'])
    operation = authority.snapshot()
    events = env.fabric.event_store.read_stream(authority.stream_id)
    worker = env.fabric._retained_capsule('worker')
    worker_events = env.fabric.event_store.read_stream(operation_stream_id(worker.session, operation.operation_id))
    failures = [e for e in worker_events if e.event_type == 'recursive.model.failed']
    assert len(failures) == 1
    assert failures[0].payload['error_code'] == 'workspace_task_' + effect + '_limit_reached'
    value = partial_work_summary(env.fabric.event_store, env.fabric.artifact_store,
        operation.as_dict(), events, {})
    assert 'Workspace task attempt allowance exhausted for: edit.' in value['notice']
    assert 'fresh explicit user grant' in value['notice']
    assert (env.root/'pyproject.toml').read_text() == CONTENT
    assert len(env.native.calls) == (0 if effect == 'write' else 1)
    assert not env.reviewer.requests
    records = env.auth._records(env.owner, 'task')
    assert len(records) == (2 if effect == 'write' else 3)
    # Neither a different owner/operation nor an old attempt inherits this notice.
    for field in ('owner_capsule_id', 'operation_id'):
        foreign = {**operation.as_dict(), field: 'foreign'}
        assert 'allowance exhausted' not in partial_work_summary(
            env.fabric.event_store, env.fabric.artifact_store, foreign, events, {})['notice']
    changed = operation.as_dict()
    for workload in changed['workloads']:
        workload['attempt'] += 1
    assert 'allowance exhausted' not in partial_work_summary(
        env.fabric.event_store, env.fabric.artifact_store, changed, events, {})['notice']
    _clear(env.broker)
