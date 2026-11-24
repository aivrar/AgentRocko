"""Restart results wait for a recovering route without replaying started work."""
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
from agent_rocko.model_harness_runtime import HarnessNotificationDeferred
from .test_application_source_update import updates, installed
from .test_model_harness_runtime import _session


def prepare(updates, monkeypatch, *, failures=2, started_failure=False, wait_reason=None):
    owner, context, _, _, _ = updates
    owner.request(context, 'candidate', 'checkpoint')
    capsule = SimpleNamespace(session=_session(), capsule_id='rocko')
    origin = SimpleNamespace(correlation_id='original', stream_id=session_stream_id(capsule.session))
    monkeypatch.setattr(owner, '_origin', lambda row: (capsule, origin))
    row = owner._load()
    row.update(state='completed', notice_settled=False)
    owner._save(row)
    notice = owner._notice(row)
    now = [1_800_000_000_000_000_000]
    monkeypatch.setattr('agent_rocko.application_source_update.time.time_ns', lambda: now[0])
    calls = []
    def append(kind):
        owner.fabric.event_store.append_command(command_id='fixture-'+kind, command={'kind': kind},
            stream_id=origin.stream_id, stream_kind='session', session=capsule.session,
            operation_id=None, correlation_id=notice.request_id,
            events=(HarnessEventSpec(kind, {}),))
    def notify(**kwargs):
        calls.append(kwargs['notice'].request_id)
        if started_failure:
            append('model.execution.started')
            raise ModelRouteExecutionUnavailable('route_unhealthy', 'fixture route failure after start')
        if len(calls) <= failures:
            if wait_reason is not None:
                raise HarnessNotificationDeferred(wait_reason)
            raise ModelRouteExecutionUnavailable('route_unhealthy', 'fixture model still loading')
        append('model.execution.started')
        append('model.execution.completed')
        return {'status': 'completed'}
    owner.fabric.notify = notify
    return owner, now, calls, capsule, notice


def dispatch(owner):
    owner.scan_page()
    if owner._thread is not None:
        owner._thread.join(3)
        assert not owner._thread.is_alive()


@pytest.mark.parametrize('wait_reason', [None, 'conversation_busy'])
def test_result_resumes_once_when_route_becomes_available(updates, monkeypatch, wait_reason):
    owner, now, calls, capsule, notice = prepare(updates, monkeypatch, wait_reason=wait_reason)
    dispatch(owner)  # First failed route observation.
    owner.scan_page()  # Set bounded delay, no model call.
    row = owner._load()
    assert row['continuation_state'] == 'deferred' and not row['notice_settled']
    for _ in range(5):
        owner.scan_page()
    assert len(calls) == 1
    now[0] = row['continuation_retry_at_ns']
    dispatch(owner)  # Second route observation fails.
    owner.scan_page()
    now[0] = owner._load()['continuation_retry_at_ns']
    dispatch(owner)  # Third observation succeeds and starts exactly once.
    owner.scan_page()
    row = owner._load()
    assert row['notice_settled'] and row['continuation_state'] == 'completed'
    assert 'continuation_error' not in row
    for _ in range(3):
        owner.scan_page()
    events = owner.fabric.event_store.read_correlation(session_stream_id(capsule.session), notice.request_id)
    assert len(calls) == 3 and sum(e.event_type == 'model.execution.started' for e in events) == 1


def test_permanently_unavailable_route_settles_at_bounded_wait(updates, monkeypatch):
    owner, now, calls, capsule, notice = prepare(updates, monkeypatch, failures=100)
    dispatch(owner)
    owner.scan_page()
    assert not owner._load()['notice_settled']
    now[0] += 1801 * 10**9
    dispatch(owner)
    owner.scan_page()
    row = owner._load()
    assert row['notice_settled'] and row['continuation_state'] == 'failed'
    assert row['continuation_error'] == 'route_unavailable:route_unhealthy:wait_limit'
    assert len(calls) == 2


def test_unavailable_exception_after_model_start_is_never_retried(updates, monkeypatch):
    owner, now, calls, capsule, notice = prepare(updates, monkeypatch, started_failure=True)
    dispatch(owner)
    owner.scan_page()
    row = owner._load()
    assert row['notice_settled'] and row['continuation_state'] == 'failed'
    now[0] += 3600 * 10**9
    for _ in range(3):
        owner.scan_page()
    assert len(calls) == 1


def test_new_wait_episode_does_not_inherit_old_clock_after_approval_pause(updates, monkeypatch):
    owner, now, calls, capsule, notice = prepare(updates, monkeypatch)
    monkeypatch.setattr(owner, '_start_notice', lambda row: None)
    row = owner._load()
    owner._completion = (row['request_id'], 'deferred', 'conversation_busy')
    owner.scan_page()
    assert owner._load()['continuation_deferrals'] == 1
    now[0] += 600 * 10**9
    owner._completion = (row['request_id'], 'waiting_approval', None)
    owner.scan_page()
    paused = owner._load()
    assert paused['continuation_state'] == 'waiting_approval'
    assert 'continuation_wait_started_at_ns' not in paused and 'continuation_deferrals' not in paused
    now[0] += 31 * 60 * 10**9
    paused['resume_requested'] = True
    owner._save(paused)
    owner._completion = (row['request_id'], 'deferred', 'conversation_busy')
    owner.scan_page()
    current = owner._load()
    assert current['continuation_state'] == 'deferred' and not current['notice_settled']
    assert current['continuation_deferrals'] == 1 and current['resume_requested']
    assert current['continuation_wait_started_at_ns'] == now[0] and calls == []
