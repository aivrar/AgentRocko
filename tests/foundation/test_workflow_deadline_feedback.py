"""An inherited deadline stops work without being reported as a user's Cancel."""
from threading import Event

import pytest

from agent_rocko.model_cancellation import CombinedCancellationSignal, raise_model_cancellation
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError, _CombinedCancellationSignal
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.orchestrator_fabric import _AnyCancellationSignal
from .test_notification_mediated_admission import make_host as make_host, _clear, _terminal
from .test_mediated_task_budget import _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_notification_model_admission import env as env


class Deadline:
    reason = 'workflow_deadline'

    def __init__(self):
        self.active = False

    def is_set(self):
        return self.active


def test_plain_notification_provider_deadline_is_failed_and_terminal(env):
    from .test_fabric_workflow_notification import _Host, _notify, _terminal
    host = _Host(env.fabric, env.provider)
    signal = Deadline()
    env.provider.observe = lambda *_: setattr(signal, 'active', True)
    env.provider.error = ModelExecutionCancelled()
    with pytest.raises(ModelProviderError) as stopped:
        _notify(host, cancellation=signal)
    assert stopped.value.code == 'workflow_timeout'
    _terminal(host, env.broker, 'failed', expected_quota_records=1)
    assert 'model.execution.cancelled' not in host.types()
    before = host.prior()
    count = len(env.provider.requests)
    with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
        _notify(host)
    assert len(env.provider.requests) == count and host.prior() == before


@pytest.mark.parametrize('explicit_stop', [False, True])
def test_direct_provider_keeps_deadline_and_explicit_cancel_distinct(tmp_path, explicit_stop):
    from .test_model_harness_runtime import _runtime, _session
    signal, stop = Deadline(), Event()
    def reply(request):
        signal.active = True
        if explicit_stop:
            stop.set()
        return ModelExecutionCancelled()
    runtime, worker, _ = _runtime(tmp_path, [reply])
    with pytest.raises(ModelProviderError) as stopped:
        runtime.chat(_session(), request_id='deadline-direct', prompt='Read only',
                     cancellation=CombinedCancellationSignal(signal, stop))
    assert stopped.value.code == ('cancelled' if explicit_stop else 'workflow_timeout')
    assert len(worker.requests) == 1


@pytest.mark.parametrize('wrapper', [CombinedCancellationSignal, _CombinedCancellationSignal, _AnyCancellationSignal])
def test_nested_wrappers_preserve_deadline_and_explicit_stop_precedence(wrapper):
    deadline, stop = Deadline(), Event()
    signal = wrapper(wrapper(deadline), stop)
    assert signal.reason is None and not signal.is_set()
    deadline.active = True
    assert signal.is_set() and signal.reason == 'workflow_deadline'
    with pytest.raises(ModelProviderError) as timeout:
        raise_model_cancellation(signal)
    assert timeout.value.code == 'workflow_timeout'
    stop.set()
    assert signal.reason == 'cancelled'
    with pytest.raises(ModelExecutionCancelled):
        raise_model_cancellation(signal)


@pytest.mark.parametrize('when', ['before', 'admitted', 'provider'])
def test_notification_deadline_keeps_failure_cause_and_never_executes_effect(make_host, monkeypatch, when):
    host, broker, calls = make_host(effect=True)
    signal = Deadline()
    if when == 'before':
        signal.active = True
    elif when == 'admitted':
        host.on_enter = lambda: setattr(signal, 'active', True)
    else:
        original = host.worker.execute
        def execute(request, **kwargs):
            result = original(request, **kwargs)
            signal.active = True
            return result
        monkeypatch.setattr(host.worker, 'execute', execute)
    with pytest.raises(ModelProviderError) as stopped:
        host.call(cancellation=_AnyCancellationSignal(signal))
    assert stopped.value.code == 'workflow_timeout'
    assert calls == []
    assert len(host.worker.requests) == int(when == 'provider')
    if when == 'before':
        assert host.authority().snapshot() is None
        _clear(broker)
        host.assert_released()
    else:
        _terminal(host, broker, 'failed')
    if when == 'provider':
        assert 'model.execution.cancelled' not in host.types()
        failed = [event for event in host.prior() if event.event_type == 'model.execution.failed']
        assert len(failed) == 1 and failed[0].payload['error_code'] == 'workflow_timeout'
        with pytest.raises(ModelHarnessRuntimeError, match='terminal failure'):
            host.call()
        assert len(host.worker.requests) == 1


def test_observed_workflow_deadline_is_durable_and_never_retried(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [ModelExecutionCancelled()])
    signal = Deadline()
    original = provider.execute
    def execute(*args, **kwargs):
        signal.active = True
        return original(*args, **kwargs)
    monkeypatch.setattr(provider, 'execute', execute)
    with pytest.raises(ModelProviderError) as stopped:
        _compose(env, provider).runner.run(_request(), cancellation=_AnyCancellationSignal(signal))
    assert stopped.value.code == 'workflow_timeout'
    before = _events(env)
    failed = _one(before, 'mediated_model_turn.model_failed')
    assert failed.payload['provider_failure']['code'] == 'workflow_timeout'
    assert not any(e.event_type == 'mediated_model_turn.task_timeout' for e in before)
    # The recorded external deadline must not become a fresh local 300s budget.
    signal.active = False
    with pytest.raises(ModelProviderError) as replay:
        _compose(env, provider).runner.run(_request())
    assert replay.value.code == 'workflow_timeout'
    assert len(provider.requests) == 1 and _events(env) == before


def test_already_recorded_cancellation_is_not_reclassified_from_a_later_deadline(tmp_path):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [ModelExecutionCancelled()])
    with pytest.raises(ModelExecutionCancelled):
        _compose(env, provider).runner.run(_request())
    before = _events(env)
    signal = Deadline()
    signal.active = True
    with pytest.raises(ModelExecutionCancelled):
        _compose(env, provider).runner.run(_request(), cancellation=signal)
    assert len(provider.requests) == 1 and _events(env) == before


@pytest.mark.parametrize("code,reason", [("workflow_timeout", "workflow_deadline"),
                                         ("timeout", "provider_timeout"),
                                         ("provider_failed", "model_failed")])
def test_workflow_delivery_saves_exact_deadline_reason_and_does_not_retry(tmp_path, monkeypatch, code, reason):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow import _Scenario
    from .test_workflow_completion_delivery import _completed_without_delivery
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    workflow_before = scenario.controller.read(scenario.workflow_id)
    child_calls_before = scenario.counts()
    calls = []
    def timeout(*args, **kwargs):
        calls.append(True)
        raise ModelProviderError(code, 'Private provider prose must not be copied')
    monkeypatch.setattr(scenario.bootstrap_worker, 'execute', timeout)
    try:
        result = runtime.delivery.deliver_one(scenario.workflow_id)
        assert result['state'] == 'failed' and result['reason'] == reason
        assert runtime.delivery.deliver_one(scenario.workflow_id) == result
        assert calls == [True]
        assert scenario.counts() == child_calls_before
        # Source309c: request_limits is a live count of the whole request. The failed return spent exactly the one
        # automatic turn its attempt reserved (and the repeat call above reserved no second one); the workflow's own
        # record, and every other number of the request, stand as they were.
        after = scenario.controller.read(scenario.workflow_id)
        own = lambda read: {key: value for key, value in read.items() if key != 'request_limits'}
        assert own(after) == own(workflow_before)
        spent = workflow_before['request_limits']['automatic_turns'] + 1
        assert after['request_limits'] == {**workflow_before['request_limits'], 'automatic_turns': spent}
        assert workflow_before['status'] == 'accepted'
        _clear(scenario.broker)
    finally:
        runtime.stop()
