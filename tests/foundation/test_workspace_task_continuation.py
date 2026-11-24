"""A user can reuse remaining authority without minting another effect budget."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.task_workspace_authorization import TaskWorkspaceAuthorization
from .test_task_workspace_authorization import setup_task, USER, OPTIONS, PROMPT, CONTENT
from .test_orchestration_workflow_runtime import _clear


FOLLOWUP = 'Continue the same copy: make the requested edit, test and review it.'


def continue_task(env, request='followup', source='task', prompt=FOLLOWUP, principal=USER):
    return env.auth.grant(principal, capsule_id='owner', request_id=request, prompt=prompt,
                          options={'continue_request_id': source})


def user_message(env, request, prompt=FOLLOWUP):
    return env.fabric.event_store.append_command(command_id=request+'-input', command={},
        stream_id=session_stream_id(env.owner.session), stream_kind='session', session=env.owner.session,
        operation_id=None, correlation_id=request,
        events=(HarnessEventSpec('chat.user.message', {'content': prompt}),))[-1]


def workflow(env, request, event):
    specs = env.controller._journal('workspace-task').snapshot()['config']['original_workloads']
    return env.controller.create(workflow_id=request, owner_capsule_id='owner', workloads=specs,
        policy={'max_workers': 1, 'max_repair_rounds': 0}, command_id='create-'+request,
        _continuation={'origin': dict(kind='user_message', stream_id=event.stream_id,
            event_id=event.event_id, event_hash=event.event_hash, capsule_id='owner')})


def test_continuations_share_original_limits_replay_and_revocation(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    original = env.auth._records(env.owner, 'task')[0]
    proof = continue_task(env)
    assert continue_task(env) == proof
    event = user_message(env, 'followup')
    workflow(env, 'followup', event)
    result = env.controller.run(workflow_id='followup', run_id='run-followup')
    assert result['status'] == 'accepted', result
    assert (env.root/'pyproject.toml').read_text() == CONTENT
    assert len(env.native.calls) == 1
    rows = env.auth._records(env.owner, 'task')
    assert len(rows) == 3 and rows[0] == original
    assert not env.auth._records(env.owner, 'followup')
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['writes_used'] == 1
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['runs_used'] == 1
    # Restart resolves the same source. A second request cannot refill that budget.
    env.fabric.task_workspace_authority = env.auth = TaskWorkspaceAuthorization(env.runtime)
    continue_task(env, 'second')
    workflow(env, 'second', user_message(env, 'second'))
    for adapter in (env.worker, env.reviewer):
        adapter.requests.clear()
        adapter.responses.clear()
    denied = env.controller.run(workflow_id='second', run_id='run-second')
    assert denied['status'] == 'blocked'
    assert len(env.native.calls) == 1 and env.auth._records(env.owner, 'task') == rows
    # Revoking the original also changes the follow-up projection immediately.
    env.auth.revoke(USER, capsule_id='owner', request_id='task')
    request = env.controller._journal('followup').snapshot()['config']['original_request']
    assert env.auth.assignment_context('worker', request)['state'] == 'revoked'
    with pytest.raises(MediatedToolPermissionDenied, match='revoked'):
        continue_task(env, 'third')
    _clear(env.broker)


@pytest.mark.parametrize('failure', ['revoked', 'expired', 'missing', 'model', 'pending', 'retroactive', 'chain'])
def test_invalid_continuations_create_no_authority(tmp_path, monkeypatch, failure):
    env = setup_task(tmp_path, monkeypatch)
    source, principal = 'task', USER
    if failure == 'revoked':
        env.auth.revoke(USER, capsule_id='owner', request_id='task')
    elif failure == 'expired':
        expires = env.auth._records(env.owner, 'task')[0].payload['expires_at_ns']
        monkeypatch.setattr('agent_rocko.task_workspace_authorization.time', SimpleNamespace(time_ns=lambda: expires))
    elif failure == 'missing':
        source = 'another-owner-task'
    elif failure == 'model':
        principal = ApplicationPrincipal.internal('capsule/owner', ('orchestrators:chat',))
    elif failure == 'pending':
        env.auth.grant(USER, capsule_id='owner', request_id='unused', prompt=PROMPT, options=OPTIONS)
        source = 'unused'
    elif failure == 'retroactive':
        user_message(env, 'followup')
    elif failure == 'chain':
        continue_task(env, 'first')
        user_message(env, 'first')
        source = 'first'
    before = env.fabric.event_store.read_stream(session_stream_id(env.owner.session))
    with pytest.raises(MediatedToolPermissionDenied):
        continue_task(env, source=source, principal=principal)
    assert env.fabric.event_store.read_stream(session_stream_id(env.owner.session)) == before
    assert not env.native.calls


def test_continuation_is_prompt_bound_and_cannot_be_upgraded_to_new_grant(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    proof = continue_task(env)
    with pytest.raises(MediatedToolPermissionDenied, match='different workspace continuation'):
        continue_task(env, prompt='Different instructions')
    with pytest.raises(MediatedToolPermissionDenied, match='continued workspace authority'):
        env.auth.grant(USER, capsule_id='owner', request_id='followup', prompt=FOLLOWUP, options=OPTIONS)
    with pytest.raises(ValueError):
        env.auth.grant(USER, capsule_id='owner', request_id='mixed', prompt=FOLLOWUP,
            options={'continue_request_id': 'task', **OPTIONS})
    workflow(env, 'followup', user_message(env, 'followup', 'Tampered input'))
    request = env.controller._journal('followup').snapshot()['config']['original_request']
    with pytest.raises(MediatedToolPermissionDenied, match='exact original request'):
        env.auth.assignment_context('worker', request)
    assert env.controller.run(workflow_id='followup', run_id='bad-input')['status'] == 'blocked'
    assert continue_task(env) == proof
    assert len(env.auth._records(env.owner, 'task')) == 1 and not env.native.calls


def test_chat_api_continuation_does_not_need_live_copy_for_exact_completed_replay(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    def chat(**kwargs):
        with env.fabric.event_store.acquire_execution_lease(session_stream_id(env.owner.session)) as lease:
            kwargs['prepare_task'](lease)
        return {'status': 'completed', 'request_id': kwargs['request_id']}
    monkeypatch.setattr(env.fabric, 'chat', chat)
    context = ApplicationServiceContext('api', USER)
    payload = dict(action='send', capsule_id='owner', request_id='followup', prompt=FOLLOWUP,
        stream=False, workspace_task={'continue_request_id': 'task'})
    assert env.services.invoke('orchestrators.chat', context, payload).ok
    user_message(env, 'followup')
    env.fabric.event_store.append_command(command_id='followup-completed', command={},
        stream_id=session_stream_id(env.owner.session), stream_kind='session', session=env.owner.session,
        operation_id=None, correlation_id='followup', events=(HarnessEventSpec('model.execution.completed', {}),))
    env.auth.revoke(USER, capsule_id='owner', request_id='task')
    def unavailable(*_args, **_kwargs):
        raise AssertionError('A completed replay must not inspect the copy')
    monkeypatch.setattr('agent_rocko.task_workspace_authorization.bound_workspace_root', unavailable)
    before = env.fabric.event_store.read_stream(session_stream_id(env.owner.session))
    assert env.services.invoke('orchestrators.chat', context, payload).ok
    assert env.fabric.event_store.read_stream(session_stream_id(env.owner.session)) == before


def test_two_authority_instances_contend_for_one_remaining_write(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from threading import Barrier
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    env = setup_task(tmp_path, monkeypatch)
    continue_task(env)
    workflow(env, 'followup', user_message(env, 'followup'))
    original = env.auth.authorize
    checked = []

    def authorize(invocation, *, previous=None):
        if not checked and previous is None:
            checked.append(True)
            instances = [TaskWorkspaceAuthorization(env.runtime) for _ in range(2)]
            candidates = [replace(invocation, invocation_id=invocation.invocation_id+'-'+str(i)) for i in range(2)]
            barrier = Barrier(2)

            def reserve(i):
                barrier.wait(timeout=5)
                try:
                    return instances[i].authorize(candidates[i])
                except (MediatedToolPermissionDenied, HarnessExecutionLeaseUnavailable) as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(reserve, range(2)))
            winners = [i for i, result in enumerate(results) if not isinstance(result, Exception)]
            assert len(winners) == 1, results
            winner = winners[0]
            assert TaskWorkspaceAuthorization(env.runtime).authorize(
                candidates[winner], previous=results[winner]) == results[winner]
        return original(invocation, previous=previous)

    monkeypatch.setattr(env.auth, 'authorize', authorize)
    before = (env.root/'pyproject.toml').read_bytes()
    assert env.controller.run(workflow_id='followup', run_id='contention')['status'] == 'blocked'
    assert checked == [True]
    rows = env.auth._records(env.owner, 'task')
    assert len(rows) == 2 and rows[0].payload['options']['max_writes'] == 1
    assert not env.auth._records(env.owner, 'followup')
    assert (env.root/'pyproject.toml').read_bytes() == before and not env.native.calls
    _clear(env.broker)


def test_revocation_at_followup_run_admission_starts_and_spends_nothing(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    continue_task(env)
    workflow(env, 'followup', user_message(env, 'followup'))
    original = env.auth.admit_workspace_run
    checked = []

    def revoke(invocation, *, previous):
        checked.append(True)
        TaskWorkspaceAuthorization(env.runtime).revoke(USER, capsule_id='owner', request_id='task')
        return original(invocation, previous=previous)

    monkeypatch.setattr(env.auth, 'admit_workspace_run', revoke)
    assert env.controller.run(workflow_id='followup', run_id='revoke-admission')['status'] == 'blocked'
    assert checked == [True] and not env.native.calls
    assert not any(r.payload.get('effect') == 'run' for r in env.auth._records(env.owner, 'task'))
    assert not env.auth._records(env.owner, 'followup')
    _clear(env.broker)
