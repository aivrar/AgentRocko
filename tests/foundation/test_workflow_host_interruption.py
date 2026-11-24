"""Canonical completion replies retain host causes without replaying child work."""
import threading

import pytest

from agent_rocko.model_cancellation import CombinedCancellationSignal
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.workflow_completion_delivery import WorkflowCompletionDelivery
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_workflow_completion_delivery import _completed_without_delivery


@pytest.mark.parametrize('cause', ['delivery', 'harness', 'both', 'user_stop', 'unknown'])
def test_canonical_host_settlement_and_explicit_stop_remain_distinct(tmp_path, monkeypatch, cause):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    notice = runtime.completion_notice(scenario.workflow_id)
    original = runtime.controller.read(scenario.workflow_id)
    user = threading.Event()
    calls = []

    def interrupted(request, *, cancellation, **kwargs):
        calls.append(request.request_id)
        if cause in {'delivery', 'both', 'user_stop'}:
            runtime.delivery.request_stop()
        if cause in {'harness', 'both'}:
            scenario.fabric.harness.runtime.stop_active()
        if cause in {'user_stop', 'unknown'}:
            user.set()
        assert cancellation.is_set()
        raise ModelExecutionCancelled()

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', interrupted)
    try:
        saved = runtime.delivery.deliver_one(scenario.workflow_id,
            cancellation=CombinedCancellationSignal(runtime.delivery._stop, user))
        explicit = cause in {'user_stop', 'unknown'}
        assert saved['state'] == ('cancelled' if explicit else 'indeterminate'), saved
        assert saved['reason'] == ('model_cancelled' if explicit else 'host_interrupted')
        capsule = scenario.fabric._chat_capsule('rocko')
        events = runtime.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
        cancelled = [event for event in events if event.event_type == 'model.execution.cancelled']
        assert len(cancelled) == 1
        assert cancelled[0].payload['reason'] == ('cancelled' if explicit else 'host_stopping')
        restarted = WorkflowCompletionDelivery(runtime)
        assert restarted.deliver_one(scenario.workflow_id) == saved
        assert calls == [notice.request_id]
        after = runtime.controller.read(scenario.workflow_id)
        limits, limits_before = after.pop('request_limits'), dict(original)
        limits_before = limits_before.pop('request_limits')
        assert after == {key: value for key, value in original.items() if key != 'request_limits'}
        assert limits == {**limits_before, 'automatic_turns': limits_before['automatic_turns'] + 1}
    finally:
        _stop(runtime)
        _clear(scenario.broker)


def test_lost_host_settlement_reconciles_canonical_cause_without_model_replay(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    calls = []

    def interrupted(request, **kwargs):
        calls.append(request.request_id)
        runtime.delivery.request_stop()
        assert kwargs['cancellation'].is_set()
        raise ModelExecutionCancelled()

    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', interrupted)
    update = runtime.delivery.journal.update_delivery

    def lost(workflow_id, request_id, state, **kwargs):
        if state == 'indeterminate':
            raise OSError('isolated settlement write lost')
        return update(workflow_id, request_id, state, **kwargs)

    monkeypatch.setattr(runtime.delivery.journal, 'update_delivery', lost)
    try:
        with pytest.raises(OSError, match='settlement write lost'):
            runtime.delivery.deliver_one(scenario.workflow_id, cancellation=runtime.delivery._stop)
        recovered = WorkflowCompletionDelivery(runtime).deliver_one(scenario.workflow_id)
        assert recovered['state'] == 'indeterminate' and recovered['reason'] == 'host_interrupted'
        assert len(calls) == 1
    finally:
        _stop(runtime)
        _clear(scenario.broker)
