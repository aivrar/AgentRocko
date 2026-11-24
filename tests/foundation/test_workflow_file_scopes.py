"""Assignment scopes narrow authority and cannot refill its shared counters."""
import pytest
import json

from agent_rocko.workflow_workspace_scopes import normalize_scopes, validate_assignments
from .test_task_workspace_authorization import setup_task, OPTIONS, USER, CONTENT
from .test_orchestration_workflow_runtime import _clear
from .test_orchestration_workflow import _payload
from .test_orchestrator_fabric import _ToolExecutor
from agent_rocko.model_tool_contracts import ModelToolCall


def scoped(env, scopes):
    original = env.controller._journal('workspace-task').snapshot()['config']
    return env.controller.create(workflow_id='scoped', owner_capsule_id='owner',
        workloads=original['original_workloads'],
        policy={'max_workers': 1, 'max_repair_rounds': 0, 'file_scopes': scopes},
        command_id='create-scoped', _continuation={'origin': original['original_request']['origin']})


@pytest.mark.parametrize('other_file', [False, True])
def test_real_worker_cannot_write_another_outer_grant_file(tmp_path, monkeypatch, other_file):
    env = setup_task(tmp_path, monkeypatch,
                     options={**OPTIONS, 'editable_paths': ['pyproject.toml', 'other.txt']})
    if other_file:
        env.worker.write_path = 'other.txt'
    scoped(env, {'edit': ['pyproject.toml']})
    result = env.controller.run(workflow_id='scoped', run_id='run-scoped')
    assert not (env.root / 'other.txt').exists()
    status = env.auth.status(USER, capsule_id='owner')['grants'][0]
    if other_file:
        assert result['status'] == 'blocked'
        assert status['writes_used'] == 0 and status['runs_used'] == 0
    else:
        assert result['status'] == 'accepted', result.get('blocked_reason', result)
        assert (env.root / 'pyproject.toml').read_text() == CONTENT
        assert status['writes_used'] == status['runs_used'] == 1
    _clear(env.broker)


def test_scopes_cannot_expand_the_user_grant_and_preview_makes_no_model_call(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    for scopes in ({'edit': ['not-authorized.py']}, {'review': ['pyproject.toml']},
                   {'edit': ['pyproject.toml'], 'absent': ['pyproject.toml']}):
        with pytest.raises(ValueError, match='file_scopes'):
            scoped(env, scopes)
    assert not env.worker.requests and not env.reviewer.requests
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['writes_used'] == 0


@pytest.mark.parametrize('capacity', [8192, 32768])
def test_scoped_preview_exposes_current_file_size_and_real_context_room(tmp_path, monkeypatch, capacity):
    env = setup_task(tmp_path, monkeypatch)
    env.worker.context_tokens = capacity
    original = env.controller._journal('workspace-task').snapshot()['config']
    policy = {**original['policy'], 'file_scopes': {'edit': ['pyproject.toml']}}
    value = env.controller.preview_context(owner_capsule_id='owner',
        workloads=original['original_workloads'], policy=policy,
        _continuation={'origin': original['original_request']['origin']})
    row = next(r for r in value['workloads'] if r['workload_id'] == 'edit')
    size = row['assignment_size']
    assert size['source_bytes'] == (env.root / 'pyproject.toml').stat().st_size
    assert size['read_pages_at_200_lines'] == 1
    assert row['context_tokens'] == capacity
    assert row['execution_limits']['model_turns'] > 0
    assert size['all_source_within_initial_result_room'] == (
        size['source_bytes'] <= row['evidence_capacity']['available_result_bytes'])
    assert not env.worker.requests
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['writes_used'] == 0


def test_concurrent_editors_may_share_a_file_and_a_sequential_handoff_still_may(tmp_path, monkeypatch):
    """merge1: two concurrent editors may list the same file; each job's change is merged when it is taken."""
    env = setup_task(tmp_path, monkeypatch)
    original = env.controller._journal('workspace-task').snapshot()['config']
    specs = original['original_workloads']
    second = {**specs[0], 'workload_id': 'next', 'depends_on': []}
    config = {**original, 'original_workloads': [*specs, second],
              'policy': {**original['policy'], 'file_scopes': {
                  'edit': ['pyproject.toml'], 'next': ['pyproject.toml']}}}
    validate_assignments(env.fabric, config)
    second['depends_on'] = ['edit']
    validate_assignments(env.fabric, config)


@pytest.mark.parametrize('source_mode', ['none', 'partial', 'stale', 'unicode_partial'])
def test_approval_without_actual_source_evidence_is_blocked_without_rerunning_worker(tmp_path, monkeypatch, source_mode):
    expected_content = CONTENT
    if source_mode == 'unicode_partial':
        from . import test_task_workspace_authorization as support
        expected_content = CONTENT.replace('\n', '\u2028' * 8 + '\n', 1)
        monkeypatch.setattr(support, 'CONTENT', expected_content)
    env = setup_task(tmp_path, monkeypatch)
    def thin_review(request, **kwargs):
        document = _payload(request)
        if not env.reviewer.requests and source_mode != 'none':
            args = {'experiment_id': 'copy', 'path': 'pyproject.toml'}
            if source_mode in {'partial', 'unicode_partial'}:
                args.update(start_line=1, line_count=1)
            env.reviewer.responses.append(('', (ModelToolCall('read-source', 'application_workspaces_file', args),)))
            return _ToolExecutor.execute(env.reviewer, request, **kwargs)
        if source_mode == 'stale':
            (env.root / 'pyproject.toml').write_text(CONTENT + '# changed after review read\n')
        env.reviewer.responses.append((json.dumps({'schema_version': 2,
            'plan_sha256': document['plan_sha256'], 'verdict': 'approved',
            'summary': 'Unsupported approval without reading the file.',
            'evidence_sha256': [d['artifact_sha256'] for d in document['dependencies']],
            'blocking_findings': [], 'suggested_tasks': []}), ()))
        return _ToolExecutor.execute(env.reviewer, request, **kwargs)
    monkeypatch.setattr(env.reviewer, 'execute', thin_review)
    scoped(env, {'edit': ['pyproject.toml']})
    result = env.controller.run(workflow_id='scoped', run_id='thin-review')
    assert result['status'] == 'blocked'
    assert (env.root / 'pyproject.toml').read_text(encoding='utf-8').startswith(expected_content)
    assert len(env.native.calls) == 1
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['writes_used'] == 1


def test_review_via_host_test_still_requires_the_edited_source(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agent_rocko.workflow_workspace_review import required_paths
    env = setup_task(tmp_path, monkeypatch)
    original = env.controller._journal('workspace-task').snapshot()['config']
    worker, reviewer = original['original_workloads']
    host = {**worker, 'workload_id': 'host-tests', 'depends_on': [worker['workload_id']],
            'test_command': {'runtime': 'python', 'arguments': ['-c', 'print(1)'], 'timeout_seconds': 5}}
    reviewer = {**reviewer, 'depends_on': ['host-tests']}
    config = {**original, 'original_workloads': [worker, host, reviewer],
              'policy': {**original['policy'], 'file_scopes': {'edit': ['pyproject.toml']}}}
    assert required_paths(config, reviewer) == ['pyproject.toml']
    retained = env.fabric._retained_capsule
    monkeypatch.setattr(env.fabric, '_retained_capsule', lambda cid:
        SimpleNamespace(capability_ids=[]) if cid == reviewer['capsule_id'] else retained(cid))
    with pytest.raises(ValueError, match='source-read access'):
        validate_assignments(env.fabric, config)
    _clear(env.broker)


@pytest.mark.parametrize('paths', [['../escape'], ['/absolute'], ['a\\b'], ['a/./b'],
                                  ['a', 'a'], ['a\x00b'], []])
def test_invalid_paths_rejected_before_admission(paths):
    with pytest.raises(ValueError, match='file_scopes'):
        normalize_scopes({'edit': paths})
