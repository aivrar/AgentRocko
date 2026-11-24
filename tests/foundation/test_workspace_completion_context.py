"""Completed coding work retains exact test guidance without renewed authority."""
from dataclasses import replace
import hashlib
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied, _canonical_json
from .test_task_workspace_authorization import setup_task, run, USER, OPTIONS
from .test_orchestration_workflow_runtime import _clear


MARKER = '\n\nOriginal workspace task guidance for this completion:'


def completed(tmp_path, monkeypatch, *, granted=True):
    env = setup_task(tmp_path, monkeypatch, granted=granted)
    result = run(env)
    assert result['status'] == ('accepted' if granted else 'blocked')
    env.runtime._complete(env.controller._journal('workspace-task'))
    notice = env.runtime.completion_notice('workspace-task')
    assert notice is not None
    config = env.controller._journal('workspace-task').snapshot()['config']
    env.runtime.delivery.journal.reserve_turn(config, notice.request_id)
    # This fixture's owner normally only has workspace tools; the production
    # lead also has workflow read access. Context projection creates no grants.
    env.owner = replace(env.owner, capability_ids=(*env.owner.capability_ids, 'orchestrators.read'))
    _clear(env.broker)
    return env, notice


def context(env, notice):
    return env.fabric._chat_request_system_context(env.owner, notice.request_id, notice=notice)


def accept(env, notice, value):
    env.fabric.event_store.append_command(command_id='accept-completion-context', command={},
        stream_id=session_stream_id(env.owner.session), stream_kind='session', session=env.owner.session,
        operation_id=None, correlation_id=notice.request_id,
        events=(HarnessEventSpec('chat.notification.message', {'content': notice.content,
            'system_context_sha256': hashlib.sha256(value.encode()).hexdigest()}),
            HarnessEventSpec('turn.context.stored', {'system_context': value,
            'system_context_sha256': hashlib.sha256(value.encode()).hexdigest()})))


def test_completion_restores_exact_command_and_copy_without_new_attempts(tmp_path, monkeypatch):
    env, notice = completed(tmp_path, monkeypatch)
    before = env.auth._records(env.owner, 'task')
    value = context(env, notice)
    assert MARKER in value
    assert _canonical_json(OPTIONS, name='options').decode() in value
    assert 'application.orchestrators.create_workflow' in value
    assert 'application.orchestrators.run_workflow' in value
    assert 'original ceilings, not remaining attempts' in value
    assert 'do not guess commands, timeout or working directory' in value
    assert env.auth._records(env.owner, 'task') == before
    assert not env.auth._records(env.owner, notice.request_id)
    assert len(env.native.calls) == 1  # Only the original fixture test ran.


@pytest.mark.parametrize('old', [False, True])
def test_accepted_context_is_exact_after_revoke_and_expiry(tmp_path, monkeypatch, old):
    env, notice = completed(tmp_path, monkeypatch)
    value = context(env, notice)
    assert MARKER in value
    if old:
        value = value.split(MARKER, 1)[0]  # Previous C1172 context, including synthesis.
    accept(env, notice, value)
    env.auth.revoke(USER, capsule_id='owner', request_id='task')
    rows = env.auth._records(env.owner, 'task')
    monkeypatch.setattr('agent_rocko.task_workspace_authorization.time',
        SimpleNamespace(time_ns=lambda: rows[0].payload['expires_at_ns'] + 1))
    assert context(env, notice) == value
    assert env.fabric._chat_request_system_context(env.owner, notice.request_id) == value
    assert env.auth._records(env.owner, 'task') == rows
    assert env.auth.status(USER, capsule_id='owner')['grants'][0]['state'] == 'revoked'


@pytest.mark.parametrize('case', ['wrong_owner', 'wrong_request'])
def test_card_refuses_other_owner_or_notice(tmp_path, monkeypatch, case):
    env, notice = completed(tmp_path, monkeypatch)
    capsule = replace(env.owner, capsule_id='stranger') if case == 'wrong_owner' else env.owner
    request = 'other-request' if case == 'wrong_request' else notice.request_id
    with pytest.raises(MediatedToolPermissionDenied):
        env.auth.workflow_continuation_context(capsule, request, 'workspace-task')


def test_missing_workspace_grant_does_not_invent_one(tmp_path, monkeypatch):
    # Source191: with no grant the workflow is refused at creation, so nothing completes and no grant appears.
    env = setup_task(tmp_path, monkeypatch, granted=False)
    with pytest.raises(ValueError, match='no active workspace permission'):
        env.prepare()
    assert not env.auth._records(env.owner, 'task') and not env.native.calls


@pytest.mark.parametrize('overflow', ['characters', 'utf8'])
def test_workspace_card_cannot_overflow_notification_context(tmp_path, monkeypatch, overflow):
    env, notice = completed(tmp_path, monkeypatch)
    baseline = context(env, notice).split(MARKER, 1)[0]
    assert len(baseline.encode()) < 32 * 1024
    room = 32 * 1024 - len(baseline.encode())  # retfix1: the runtime's system_context bound is the one that binds
    card = ('x' * (room + 1)) if overflow == 'characters' else '\U0001f600' * room
    monkeypatch.setattr(env.auth, 'workflow_continuation_context', lambda *args: card)
    bounded = context(env, notice)
    assert bounded == baseline
    assert len(bounded.encode()) <= 32 * 1024
