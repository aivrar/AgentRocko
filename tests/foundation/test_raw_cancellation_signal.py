"""Public is_set-only cancellation signals preserve fresh Stop and captured host cause."""
import threading
import time

import pytest

from agent_rocko.mediated_model_tools import _TaskBudget
from agent_rocko.model_cancellation import CombinedCancellationSignal, HostShutdownSignal, model_cancellation_cause
from agent_rocko.model_provider import ModelExecutionCancelled


@pytest.mark.parametrize('active', [False, True])
def test_raw_stop_and_wrapped_stop_have_the_same_unwind_cause(active):
    signal = threading.Event()
    if active:
        signal.set()
    error = ModelExecutionCancelled(cancellation_reason='host_stopping')
    expected = 'cancelled' if active else 'host_stopping'
    assert model_cancellation_cause(error, signal) == expected
    assert model_cancellation_cause(error, CombinedCancellationSignal(signal)) == expected


@pytest.mark.parametrize('active', [False, True])
def test_unset_host_marker_cannot_reclassify_legacy_cancellation(active):
    signal = HostShutdownSignal()
    if active:
        signal.set()
    assert model_cancellation_cause(ModelExecutionCancelled(), signal) == ('host_stopping' if active else 'cancelled')


@pytest.mark.parametrize('active', [False, True])
def test_direct_task_budget_checks_raw_stop_after_provider_host_interruption(active):
    signal = threading.Event()
    if active:
        signal.set()
    # The application's budget has expired during provider unwind. This does
    # not erase a captured host cause; a fresh explicit Stop still takes priority.
    budget = _TaskBudget(signal, lambda: 20, deadline_ns=10, observed_wall_ns=0,
                         attached_wall_ns=0, attached_monotonic_ns=time.monotonic_ns())
    error = ModelExecutionCancelled(cancellation_reason='host_stopping')
    with pytest.raises(ModelExecutionCancelled) as caught:
        budget.check(interrupted=error)
    assert caught.value.cancellation_reason == ('cancelled' if active else 'host_stopping')
    assert caught.value.code == 'cancelled'
