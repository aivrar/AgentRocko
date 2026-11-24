"""Completed review and nested-return identities come from their own receipts."""
from types import SimpleNamespace

import pytest

from agent_rocko.recorded_model_identity import recorded_attempt_route, recorded_output_route
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_reasoning_workflow import _ReasoningNested


def test_completed_reviewer_identity_survives_route_rebinding(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    receipt = scenario.fabric.operation(result['current_operation_id'])['outputs']['ra']
    capsule = next(c for c in scenario.fabric.agent_graph.snapshot().capsules
                   if c.capsule_id == receipt['capsule_id'])
    original = scenario.reviewer.route.review_identity
    scenario.reviewer.route = scenario.worker.route
    scenario.resolver.resolve = lambda *a, **k: pytest.fail('Saved identity must not resolve a live route')
    restored = recorded_attempt_route(scenario.fabric, capsule,
        operation_id=receipt['operation_id'], workload_id='ra', attempt=receipt['attempt'],
        role='reviewer', routing_phase=receipt['routing_phase'])
    assert restored.review_identity == original
    assert restored.review_identity != scenario.reviewer.route.review_identity
    assert recorded_attempt_route(scenario.fabric, capsule,
        operation_id=receipt['operation_id'], workload_id='ra', attempt=receipt['attempt'] + 1,
        role='reviewer', routing_phase=receipt['routing_phase']) is None
    with pytest.raises(ValueError, match='recorded_attempt_model_receipt_differs'):
        recorded_attempt_route(scenario.fabric, capsule,
            operation_id=receipt['operation_id'], workload_id='ra', attempt=receipt['attempt'],
            role='worker', routing_phase=receipt['routing_phase'])


def test_nested_author_uses_exact_final_continuation_receipt(tmp_path, monkeypatch):
    scenario = _ReasoningNested(tmp_path)
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'accepted', parent['reason']
        output = parent['outputs']['parent']
        route = recorded_output_route(scenario.fabric, output)
        reference = output['nested_return']['continuation_completed']
        read = scenario.fabric.event_store.read_event
        original = read(reference['stream_id'], reference['event_id'])
        assert original.payload['result']['response_sha256'] == output['model_result_sha256']
        assert route.model == original.payload['result']['requested_model']
        calls = scenario.calls.copy()
        for damage in ('absent', 'wrong_hash', 'wrong_model'):
            def damaged(stream_id, event_id):
                event = read(stream_id, event_id)
                if stream_id != reference['stream_id'] or event_id != reference['event_id']:
                    return event
                if damage == 'absent':
                    return None
                payload = dict(event.payload)
                if damage == 'wrong_model':
                    payload['result'] = {**payload['result'], 'requested_model': 'other-model'}
                return SimpleNamespace(stream_id=event.stream_id, event_id=event.event_id,
                    event_hash='0' * 64 if damage == 'wrong_hash' else event.event_hash,
                    event_type=event.event_type, correlation_id=event.correlation_id,
                    sequence=event.sequence, payload=payload)
            with monkeypatch.context() as patch:
                patch.setattr(scenario.fabric.event_store, 'read_event', damaged)
                with pytest.raises(ValueError, match='recorded_output_'):
                    recorded_output_route(scenario.fabric, output)
        assert scenario.calls == calls
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)
