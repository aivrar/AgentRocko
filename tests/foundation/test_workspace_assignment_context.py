"""Host copy identity reaches real workflow requests without adding authority."""
import json

import pytest

from agent_rocko import workspace_session_bindings as bindings
from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
from .test_task_workspace_authorization import OPTIONS, USER, setup_task, run
from .test_orchestration_workflow import _payload
from .test_workspace_session_release import _fork_fixture, archive, release
from .test_conversation_branches import invoke


def test_verified_copy_id_reaches_preview_worker_and_independent_reviewer(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    original_request = env.fabric.harness.runtime._recursive_model_request
    previews = []

    def capture_preview(**kwargs):
        result = original_request(**kwargs)
        if kwargs['operation_id'] == 'workflow-context-preview':
            previews.append(_payload(result[1]))
        return result

    monkeypatch.setattr(env.fabric.harness.runtime, '_recursive_model_request', capture_preview)
    # This test qualifies copy/permission projection with the legacy write-file fixture.
    # Tight-window retained schemas are exercised by test_workspace_crowded_tool_retention.
    env.worker.context_tokens = 32768
    config = env.controller._journal('workspace-task').snapshot()['config']
    env.controller._validate_initial_context(config)
    assert previews and previews[0]['workspace_copy'] == {'experiment_id': 'copy'}
    expected_task = {'state': 'active', 'options': OPTIONS}
    assert previews[0]['workspace_task'] == expected_task
    assert 'experiment_id' not in previews[0]['assignment']['prompt']
    result = run(env)
    assert result['status'] == 'accepted', result
    for adapter in (env.worker, env.reviewer):
        assert adapter.requests
        for request in adapter.requests:
            document = _payload(request)
            assert document['workspace_copy'] == {'experiment_id': 'copy'}
            assert document['workspace_task'] == expected_task
            assert str(env.root) not in json.dumps(document['workspace_copy'])
    assert len(env.native.calls) == 1
    assert len(env.auth._records(env.owner, 'task')) == 3
    assert bindings.capsule_workspace_context(env.fabric, 'rocko') is None


@pytest.mark.parametrize('state', ['revoked', 'expired'])
def test_grant_context_reports_unavailable_permission_without_spending_attempts(tmp_path, monkeypatch, state):
    from types import SimpleNamespace
    env = setup_task(tmp_path, monkeypatch)
    config = env.controller._journal('workspace-task').snapshot()['config']
    if state == 'revoked':
        env.auth.revoke(USER, capsule_id='owner', request_id='task')
    else:
        expires = env.auth._records(env.owner, 'task')[0].payload['expires_at_ns']
        monkeypatch.setattr('agent_rocko.task_workspace_authorization.time', SimpleNamespace(time_ns=lambda: expires))
    before = env.auth._records(env.owner, 'task')
    for capsule_id in ('worker', 'reviewer'):
        assert env.auth.assignment_context(capsule_id, config['original_request']) == {
            'state': state, 'options': OPTIONS}
    assert env.auth._records(env.owner, 'task') == before
    assert not env.native.calls


def test_grant_context_requires_canonical_task_and_matching_copy(tmp_path, monkeypatch):
    from copy import deepcopy
    from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
    env = setup_task(tmp_path, monkeypatch)
    request = env.controller._journal('workspace-task').snapshot()['config']['original_request']
    assert env.auth.assignment_context('worker', None) is None
    assert env.auth.assignment_context('rocko', request) is None
    forged = deepcopy(request)
    forged['origin']['event_hash'] = '0' * 64
    with pytest.raises(ValueError, match='canonical event'):
        env.auth.assignment_context('worker', forged)
    from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
    event = env.fabric.event_store.append_command(command_id='changed-input', command={},
        stream_id=session_stream_id(env.owner.session), stream_kind='session', session=env.owner.session,
        operation_id=None, correlation_id='task',
        events=(HarnessEventSpec('chat.user.message', {'content': 'Different request.'}),))[-1]
    changed = {'origin': {**request['origin'], 'event_id': event.event_id, 'event_hash': event.event_hash},
               'artifact': env.fabric.artifact_store.put_text('Different request.').as_dict()}
    with pytest.raises(MediatedToolPermissionDenied, match='original request'):
        env.auth.assignment_context('worker', changed)
    assert not env.native.calls


def test_ungranted_task_has_no_delegated_permission_context(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, granted=False)
    # Source191: with no grant the workflow is refused at creation, so no workflow carries a permission context.
    with pytest.raises(ValueError, match='no active workspace permission'):
        env.prepare()
    assert not env.auth._records(env.owner, 'task')


@pytest.mark.parametrize('damage', ['missing', 'changed'])
def test_copy_context_rejects_missing_or_changed_binding(tmp_path, monkeypatch, damage):
    env = setup_task(tmp_path, monkeypatch)
    if damage == 'missing':
        env.root.rename(env.root.with_name('missing-copy'))
    else:
        from agent_rocko import conversation_branches
        original = conversation_branches.branch_metadata

        def changed(fabric, capsule_id):
            value = original(fabric, capsule_id)
            if capsule_id == 'owner':
                value = {**value, 'workspace': {**value['workspace'], 'experiment_id': 'unrelated'}}
            return value

        monkeypatch.setattr(conversation_branches, 'branch_metadata', changed)
    with pytest.raises((WorkspaceExperimentConflict, FileNotFoundError)):
        bindings.capsule_workspace_context(env.fabric, 'worker')
    assert not env.worker.requests and not env.native.calls


def test_released_copy_is_not_advertised_and_plain_chat_context_stays_available(tmp_path):
    fabric, registry, context, payload = _fork_fixture(tmp_path)
    invoke(registry, context, payload)
    assert bindings.capsule_workspace_context(fabric, 'branch') == {'experiment_id': 'project-copy'}
    capsule = fabric._retained_capsule('branch')
    original_chat_context = fabric._capsule_system_context(capsule)
    archive(fabric, 'branch')
    review = release(fabric)
    release(fabric, review_sha256=review['review_sha256'])
    with pytest.raises(WorkspaceExperimentConflict, match='released'):
        bindings.capsule_workspace_context(fabric, 'branch')
    assert fabric._capsule_system_context(capsule) == original_chat_context
