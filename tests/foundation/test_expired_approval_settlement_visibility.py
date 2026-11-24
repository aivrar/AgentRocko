"""Expiry housekeeping reports deferral and finds a pause behind queued input."""
import json
import time

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from .test_paused_chat_deadline_settlement import paused


def test_expired_pending_reports_busy_closure_then_exactly_once_close(tmp_path, monkeypatch):
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    stream = session_stream_id(capsule.session)
    lease = fabric.event_store.acquire_execution_lease(stream)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)
    try:
        result = fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='pending')
        assert result['approval_window']['expired'] and result['pending'] == []
        assert result['turn_closed'] is False and result['close_deferred'] == 'session_busy'
        projected = fabric.transcript(capsule_id='rocko')['turns'][-1]
        assert projected['status'] == 'unresolved' and projected['pause'] is None
        assert not any(e.event_type == 'model.execution.failed'
                       for e in fabric.event_store.read_correlation(stream, 'paused-deadline'))
        assert not calls and broker.snapshot()['active_count'] == 1
    finally:
        lease.close()
    result = fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='pending')
    assert result['turn_closed'] is True and 'close_deferred' not in result
    before = fabric.event_store.read_correlation(stream, 'paused-deadline')
    assert sum(e.event_type == 'model.execution.failed' for e in before) == 1
    again = fabric.chat_tool_control(capsule_id='rocko', request_id='paused-deadline', action='pending')
    assert again['turn_closed'] is True
    assert fabric.event_store.read_correlation(stream, 'paused-deadline') == before
    assert len(worker.requests) == 2 and not calls and broker.snapshot()['active_count'] == 0


def test_new_queued_notification_does_not_hide_older_expired_pause(tmp_path, monkeypatch):
    fabric, broker, worker, calls, _pending, deadline = paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    stream = session_stream_id(capsule.session)
    # A queued notice records input, not a model start or conversation takeover.
    # This is the starvation boundary: it is newer than the original pause.
    fabric.harness.runtime._append(command_name='fixture.queued-notice', command={'notice': 'later'},
        stream_id=stream, stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='later-notice', events=(HarnessEventSpec(
            'chat.notification.message', {'content': json.dumps({'instruction_authority': False})}),))
    monkeypatch.setattr(time, 'time_ns', lambda: deadline + 1)
    fabric.chat_activity(capsule_id='rocko')
    previous = fabric.event_store.read_correlation(stream, 'paused-deadline')
    failures = [e for e in previous if e.event_type == 'model.execution.failed']
    assert len(failures) == 1 and failures[0].payload['error_code'] == 'task_timeout'
    notice = fabric.event_store.read_correlation(stream, 'later-notice')
    assert len(notice) == 1 and notice[0].event_type == 'chat.notification.message'
    assert len(worker.requests) == 2 and not calls and broker.snapshot()['active_count'] == 0
