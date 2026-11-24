"""A failed cleanup must not turn a paused request into an unverified stop."""
import time

import pytest

from agent_rocko.orchestrator_application_services import _translate
from agent_rocko.orchestrator_fabric import ChatForegroundCleanupPending
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_paused_chat_deadline_settlement import paused


def test_cancel_cleanup_failure_preserves_pending_turn_until_owned_retry(tmp_path, monkeypatch):
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    original = fabric._release_chat_tool_lease

    def unavailable(**_kwargs):
        raise RuntimeError('simulated resource cleanup unavailable')

    monkeypatch.setattr(fabric, '_release_chat_tool_lease', unavailable)
    with pytest.raises(ChatForegroundCleanupPending, match='Resource cleanup could not be verified') as failure:
        fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    assert str(failure.value.__cause__) == 'simulated resource cleanup unavailable'
    translated = _translate(failure.value, 'orchestrators.chat')
    assert translated.code == 'orchestrators.chat.cleanup_pending' and translated.status == 503
    assert translated.diagnostic_cause is failure.value
    assert 'simulated resource cleanup unavailable' not in str(translated)
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'paused-deadline')
    assert fabric._operation_authority(operation).snapshot().status == 'failed'
    assert broker.snapshot()['active_count'] == 1
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'waiting_approval'
    assert not calls and len(worker.requests) == 2
    with pytest.raises(RuntimeError, match='not active'):
        fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='approve',
            invocation_id=pending['invocation']['invocation_id'],
            expected_invocation_sha256=pending['invocation_sha256'], approval_id='interrupted-approval',
            approved_by='user', expires_at_ns=deadline + 60_000_000_000)
    authority = fabric._operation_authority(operation)
    assert not authority.event_store.read_stream_events_by_type(authority.stream_id, 'mediated_tool.approved')
    assert not calls and len(worker.requests) == 2

    monkeypatch.setattr(fabric, '_release_chat_tool_lease', original)
    result = fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    assert result['status'] == 'cancelled' and result['accepted']
    assert broker.snapshot()['active_count'] == 0
    assert not calls and len(worker.requests) == 2


def test_failed_stop_cleanup_can_settle_on_expiry_read(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    original = fabric._release_chat_tool_lease
    monkeypatch.setattr(fabric, '_release_chat_tool_lease',
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError('cleanup unavailable')))
    with pytest.raises(ChatForegroundCleanupPending, match='Resource cleanup could not be verified'):
        fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    monkeypatch.setattr(fabric, '_release_chat_tool_lease', original)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)
    fabric.chat_activity(capsule_id='rocko')
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'failed'
    assert broker.snapshot()['active_count'] == 0
    assert not calls and len(worker.requests) == 2


def test_persistent_cleanup_failure_blocks_new_chat_when_expiry_is_settled(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    monkeypatch.setattr(fabric, '_release_chat_tool_lease',
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError('cleanup unavailable')))
    with pytest.raises(ChatForegroundCleanupPending, match='Resource cleanup could not be verified'):
        fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)
    with pytest.raises(RuntimeError, match='cleanup unavailable'):
        fabric.chat(capsule_id='rocko', request_id='new-chat', prompt='A new task')
    assert broker.snapshot()['active_count'] == 1
    assert not calls and len(worker.requests) == 2


def test_foreground_cleanup_failure_has_safe_typed_service_response(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    monkeypatch.setattr(fabric, '_release_chat_tool_lease',
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError('private diagnostic sentinel')))
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    context = ApplicationServiceContext('cancel-fixture', ApplicationPrincipal.internal('user', ('orchestrators:chat',)))
    result = registry.invoke('orchestrators.chat', context,
        {'action':'cancel', 'capsule_id':'rocko', 'request_id':'paused-deadline'})
    assert not result.ok and result.status == 503
    assert result.error_code == 'orchestrators.chat.cleanup_pending'
    assert 'Resource cleanup could not be verified' in result.error_message
    assert 'private diagnostic sentinel' not in result.error_message
    records = fabric.operation_log.tail(limit=5, event_type='orchestrator.chat.cancel_cleanup_failed')
    assert len(records) == 1 and records[0]['details']['error_type'] == 'RuntimeError'
    assert 'private diagnostic sentinel' not in str(records)
    assert broker.snapshot()['active_count'] == 1
    assert not calls and len(worker.requests) == 2


def test_failed_diagnostic_log_does_not_hide_unconfirmed_cleanup(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    monkeypatch.setattr(fabric, '_release_chat_tool_lease',
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError('cleanup unavailable')))
    monkeypatch.setattr(fabric, '_emit', lambda **_kwargs: (_ for _ in ()).throw(RuntimeError('log unavailable')))
    with pytest.raises(ChatForegroundCleanupPending) as failure:
        fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    assert str(failure.value.__cause__) == 'cleanup unavailable'
    assert broker.snapshot()['active_count'] == 1
    assert not calls and len(worker.requests) == 2
