"""Service deadlines reach cooperative work without impersonating a user stop."""
import threading

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.model_cancellation import CombinedCancellationSignal, raise_model_cancellation
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError


def test_service_deadline_reaches_the_effective_signal_and_keeps_its_cause(monkeypatch):
    clock = [100]
    monkeypatch.setattr('agent_rocko.application_services.time.monotonic_ns', lambda: clock[0])
    context = ApplicationServiceContext('service-deadline', ApplicationPrincipal.internal('user', ('system:read',)),
        deadline_monotonic_ns=200)
    signal = context.effective_cancellation
    assert signal is not None, 'Long-running services receive no signal for their own request deadline'
    assert not signal.is_set()
    clock[0] = 200
    assert signal.is_set()
    assert context.deadline_expired() and not context.cancelled()
    combined = CombinedCancellationSignal(threading.Event(), signal)
    assert combined.reason == 'application_deadline'
    with pytest.raises(ModelProviderError) as failure:
        raise_model_cancellation(combined)
    assert failure.value.code == 'task_timeout'


def test_explicit_stop_takes_precedence_over_service_deadline(monkeypatch):
    monkeypatch.setattr('agent_rocko.application_services.time.monotonic_ns', lambda: 200)
    stop = threading.Event()
    stop.set()
    context = ApplicationServiceContext('both-stops', ApplicationPrincipal.internal('user', ('system:read',)),
        deadline_monotonic_ns=100, cancel_event=stop)
    combined = CombinedCancellationSignal(context.effective_cancellation)
    assert combined.reason == 'cancelled'
    with pytest.raises(ModelExecutionCancelled):
        raise_model_cancellation(combined)


def test_workflow_preserves_an_expired_service_deadline(monkeypatch):
    from agent_rocko.orchestration_workflow import _Cancellation
    monkeypatch.setattr('agent_rocko.application_services.time.monotonic_ns', lambda: 200)
    context = ApplicationServiceContext('workflow-service-deadline',
        ApplicationPrincipal.internal('user', ('system:read',)), deadline_monotonic_ns=100)
    signal = _Cancellation(None, context.effective_cancellation, 10**30)
    assert signal.is_set()
    assert signal.reason == 'application_deadline'
    with pytest.raises(ModelProviderError) as failure:
        raise_model_cancellation(CombinedCancellationSignal(signal))
    assert failure.value.code == 'task_timeout'
