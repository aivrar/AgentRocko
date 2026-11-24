"""Exact historical replay and unused permission receipts remain separate from effects."""
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceContext
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.workspace_session_release import release_session_workspace
from .test_orchestrator_fabric import _Executor
from .test_task_workspace_authorization import OPTIONS, PROMPT, USER, setup_task


def owner_chat(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    executor = _Executor('owner.fixture', 'owner-model', 'Saved reply.', 18003)
    monkeypatch.setattr(env.fabric, '_capsule_model_executor', lambda *a, **k: executor)
    body = dict(action='send', capsule_id='owner', request_id='saved-task', prompt=PROMPT,
                stream=False, workspace_task=OPTIONS)
    return env, executor, body, ApplicationServiceContext('api', USER)


@pytest.mark.parametrize('change', ['revoke', 'expire', 'release'])
def test_completed_replay_returns_saved_reply_without_restoring_authority(tmp_path, monkeypatch, change):
    env, executor, body, context = owner_chat(tmp_path, monkeypatch)
    sent = env.services.invoke('orchestrators.chat', context, body)
    assert sent.ok, sent
    grant = env.auth._records(env.owner, body['request_id'])[0]
    if change == 'revoke':
        env.auth.revoke(USER, capsule_id='owner', request_id=body['request_id'])
    elif change == 'expire':
        monkeypatch.setattr('agent_rocko.task_workspace_authorization.time',
                            SimpleNamespace(time_ns=lambda: grant.payload['expires_at_ns']))
    else:
        for ident in ('worker', 'reviewer', 'owner'):
            for status in ('cancelled', 'archived'):
                env.fabric.transition_capsule(capsule_id=ident, status=status, checkpoint_id=None,
                                              command_id=f'{ident}-{status}')
        authority = env.fabric.workspace_experiments
        review = release_session_workspace(authority, env.fabric, 'copy', principal_id='user')['review_sha256']
        release_session_workspace(authority, env.fabric, 'copy', principal_id='user', review_sha256=review)
    before = env.fabric.event_store.read_stream(session_stream_id(env.owner.session))
    replay = env.services.invoke('orchestrators.chat', context, body)
    assert replay.ok, replay
    assert replay.result['replayed'] and replay.result['result'] == sent.result['result']
    assert env.fabric.event_store.read_stream(session_stream_id(env.owner.session)) == before
    assert len(executor.requests) == 1 and not env.native.calls
    # Exact identity is still required; completed status cannot admit edits to the request.
    for changed in ({**body, 'prompt': 'Different task'},
                    {**body, 'workspace_task': {**OPTIONS, 'max_writes': 2}}):
        denied = env.services.invoke('orchestrators.chat', context, changed)
        assert not denied.ok
    assert len(executor.requests) == 1 and env.auth._records(env.owner, body['request_id'])[0] == grant
    if change == 'release':
        assert not env.services.invoke('orchestrators.chat', context, {**body, 'request_id': 'new-task'}).ok


@pytest.mark.parametrize('retry', [True, False])
def test_unused_grant_is_pending_and_can_be_retried_or_revoked(tmp_path, monkeypatch, retry):
    env, executor, body, context = owner_chat(tmp_path, monkeypatch)
    original = env.fabric._prepare_chat_mailbox
    events = []
    monkeypatch.setattr(env.fabric, '_emit', lambda **event: events.append(event))

    def disconnected(**kwargs):
        raise RuntimeError('transport disconnected before message delivery')

    monkeypatch.setattr(env.fabric, '_prepare_chat_mailbox', disconnected)
    failed = env.services.invoke('orchestrators.chat', context, body)
    assert not failed.ok and not executor.requests
    grant = env.auth._records(env.owner, body['request_id'])[0]
    pending = env.auth.status(USER, capsule_id='owner')['grants'][0]
    assert pending['request_id'] == body['request_id'] and pending['state'] == 'pending_message'
    assert pending['writes_used'] == pending['runs_used'] == 0
    assert any('failed before durable delivery' in event['message'] for event in events)
    if not retry:
        env.auth.revoke(USER, capsule_id='owner', request_id=body['request_id'])
    monkeypatch.setattr(env.fabric, '_prepare_chat_mailbox', original)
    response = env.services.invoke('orchestrators.chat', context, body)
    assert response.ok is retry, response
    assert len(executor.requests) == int(retry)
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['state'] == ('active' if retry else 'revoked')
    assert env.auth._records(env.owner, body['request_id'])[0] == grant
