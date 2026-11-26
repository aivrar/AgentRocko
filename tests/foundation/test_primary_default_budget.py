"""Automatic primary allowance preserves small routes, exact input and saved turns."""

from dataclasses import replace

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_harness_runtime import (
    HarnessChatExecutionPaused, IndeterminateModelAttempt,
)
from agent_rocko.model_provider import ModelProviderError
from .test_model_harness_runtime import _runtime, _session
from .test_workflow_notification_runtime import NotificationHost


@pytest.mark.parametrize('context_tokens,expected', [(16384, 4096), (32768, 4096)])
def test_automatic_primary_budget_fits_actual_route(tmp_path, context_tokens, expected):
    runtime, worker, _ = _runtime(tmp_path, ['ok'])
    worker.context_tokens = context_tokens
    runtime.chat(_session(), request_id='auto', prompt='Make a concise plan.')
    assert worker.requests[0].max_output_tokens == expected
    receipt = next(e for e in runtime.store.read_correlation(session_stream_id(_session()), 'auto')
                   if e.event_type == 'model.execution.routing-bound')
    assert receipt.payload['max_output_tokens'] == expected


def test_automatic_primary_keeps_indivisible_current_input(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok'])
    worker.context_tokens = 16384
    smaller = runtime._chat_context_projector(worker, phase='chat', system_context=None,
                                               max_output_tokens=4096)
    prompt = 'Exact input: ' + 'x' * smaller.max_bytes
    runtime.chat(_session(), request_id='exact-input', prompt=prompt)
    assert worker.requests[0].max_output_tokens == 2048
    assert worker.requests[0].messages[-1].content == prompt


@pytest.mark.parametrize('custom_projector', [False, True])
def test_unmeasured_and_custom_projection_keep_legacy_budget(tmp_path, custom_projector):
    runtime, worker, _ = _runtime(tmp_path, ['ok'])
    if custom_projector:
        worker.context_tokens = 32768
        projector = runtime.context_projector
        runtime.context_projector = lambda events: projector(events)
    runtime.chat(_session(), request_id='unknown', prompt='Hello')
    assert worker.requests[0].max_output_tokens == 2048


@pytest.mark.parametrize('ceiling', [1024, 2048, 7168])
def test_explicit_primary_ceiling_remains_exact(tmp_path, ceiling):
    runtime, worker, _ = _runtime(tmp_path, ['ok'])
    worker.context_tokens = 32768
    runtime.chat_max_output_tokens = ceiling
    runtime.chat(_session(), request_id='explicit', prompt='Hello')
    assert worker.requests[0].max_output_tokens == ceiling


@pytest.mark.parametrize("window", [4096, 8192])
def test_automatic_budget_cannot_make_too_small_route_usable(tmp_path, window):
    runtime, worker, _ = _runtime(tmp_path, ['unused'])
    worker.context_tokens = window
    with pytest.raises(ModelProviderError, match=f'has {window:,} tokens, chat needs about'):
        runtime.chat(_session(), request_id='too-small', prompt='Hello')
    assert worker.requests == []


def _legacy_binding(runtime, monkeypatch, *, value=None):
    append = runtime._append
    def old_append(**kwargs):
        events = []
        for event in kwargs['events']:
            if event.event_type == 'model.execution.routing-bound':
                payload = dict(event.payload)
                payload.pop('max_output_tokens', None)
                if value is not None:
                    payload['max_output_tokens'] = value
                event = replace(event, payload=payload)
            events.append(event)
        return append(**{**kwargs, 'events': tuple(events)})
    monkeypatch.setattr(runtime, '_append', old_append)


@pytest.mark.parametrize('notification', [False, True])
@pytest.mark.parametrize('legacy', [False, True])
def test_paused_turn_reuses_saved_budget_after_startup_change(tmp_path, monkeypatch, notification, legacy):
    runtime, worker, _ = _runtime(tmp_path, [
        HarnessChatExecutionPaused('approval', 'Waiting', {}), 'Done',
    ])
    worker.context_tokens = 32768
    if legacy:
        runtime.chat_max_output_tokens = 2048
        _legacy_binding(runtime, monkeypatch)
    host = NotificationHost(runtime, worker) if notification else None
    call = host.call if host else lambda: runtime.chat(_session(), request_id='pause', prompt='Hello')
    with pytest.raises(HarnessChatExecutionPaused):
        call()
    expected = 2048 if legacy else 4096
    assert worker.requests[0].max_output_tokens == expected
    runtime.chat_max_output_tokens = None if legacy else 7168
    assert call().status == 'completed'
    assert worker.requests[1] == worker.requests[0]
    assert worker.requests[1].max_output_tokens == expected


def test_invalid_saved_budget_does_not_restart_provider(tmp_path, monkeypatch):
    runtime, worker, _ = _runtime(tmp_path, [HarnessChatExecutionPaused('approval', 'Waiting', {}), 'unused'])
    worker.context_tokens = 32768
    _legacy_binding(runtime, monkeypatch, value=True)
    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(_session(), request_id='pause', prompt='Hello')
    with pytest.raises(IndeterminateModelAttempt, match='output budget'):
        runtime.chat(_session(), request_id='pause', prompt='Hello')
    assert len(worker.requests) == 1


def test_notification_automatic_budget_preserves_notice_and_last_user_input(tmp_path):
    runtime, worker, _ = _runtime(tmp_path, ['ok', 'done'])
    worker.context_tokens = 16384
    smaller = runtime._chat_context_projector(worker, phase='chat', system_context=None,
                                               max_output_tokens=4096)
    prompt = 'Keep this exact: ' + 'x' * smaller.max_bytes
    runtime.chat(_session(), request_id='before-notice', prompt=prompt)
    host = NotificationHost(runtime, worker)
    assert host.call().status == 'completed'
    assert worker.requests[-1].max_output_tokens == 2048
    assert any(m.content == prompt for m in worker.requests[-1].messages)
    assert any(host.notice.content in m.content for m in worker.requests[-1].messages)
