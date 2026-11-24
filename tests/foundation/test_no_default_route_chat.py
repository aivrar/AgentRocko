"""Explicit connections and cancellation do not require an inherited model."""
from .test_model_route_switching import choose, metadata
from .test_orchestrator_fabric import _Executor, _ModelRouteResolver, _route_execution_fabric
from .test_paused_chat_deadline_settlement import paused


def test_explicit_selected_route_can_chat_without_inherited_default(tmp_path):
    selected = _Executor('selected.worker', 'selected-model', 'Selected connection works.', 18122)
    resolver = _ModelRouteResolver({'endpoint:selected': selected})
    resolver.configured_model_routes = lambda: [metadata('endpoint:selected', selected)]
    fabric, broker, old, _ = _route_execution_fabric(tmp_path, resolver)
    choose(fabric, 'endpoint:selected')
    fabric.harness.runtime.worker = None
    result = fabric.chat(capsule_id='rocko', request_id='explicit-no-default', prompt='Acknowledge.')
    assert result['status'] == 'completed' and result['result']['requested_model'] == 'selected-model'
    assert len(selected.requests) == 1 and old.requests == []
    assert broker.snapshot()['active_count'] == 0


def test_cancel_paused_request_needs_no_available_default_or_model_call(tmp_path, monkeypatch):
    import time
    fabric, broker, worker, calls, pending, deadline = paused(tmp_path)
    monkeypatch.setattr(time, 'time_ns', lambda: deadline - 1)
    assert fabric.transcript(capsule_id='rocko')['turns'][-1]['status'] == 'waiting_approval'
    def unavailable(*args, **kwargs):
        raise AssertionError('Cancellation must not resolve any AI connection')
    monkeypatch.setattr(fabric, '_capsule_model_executor', unavailable)
    fabric.harness.runtime.worker = None
    result = fabric.cancel_chat(capsule_id='rocko', request_id='paused-deadline')
    assert result['status'] == 'cancelled'
    assert broker.snapshot()['active_count'] == 0 and not calls and len(worker.requests) == 2
