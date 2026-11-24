"""Planning must leave room for owned counter failure cleanup."""
import io
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko.application_services import ApplicationServiceError


def fixture(monkeypatch, platform, kernel, remaining):
    clock = [100.0]
    monkeypatch.setattr(pressure, 'sys', SimpleNamespace(platform=platform))
    monkeypatch.setattr(pressure, 'Path', lambda _: SimpleNamespace(open=lambda **kwargs: io.StringIO(kernel)))
    monkeypatch.setattr(pressure, '_SAMPLING_LOCK', threading.Lock())
    monkeypatch.setattr(pressure, 'time', SimpleNamespace(monotonic=lambda: clock[0],
        monotonic_ns=lambda: int(clock[0] * 1e9), time_ns=time.time_ns))
    deadline = int((clock[0] + remaining) * 1e9)
    context = SimpleNamespace(cancelled=lambda: False,
        deadline_monotonic_ns=deadline, deadline_expired=lambda: int(clock[0]*1e9) >= deadline)
    return context, clock


@pytest.mark.parametrize('remaining', [5.5, 6.6, 10.9])
def test_wsl_planning_refuses_before_start_when_failure_cleanup_would_overrun(monkeypatch, remaining):
    context, _ = fixture(monkeypatch, 'linux', '6.6.87-microsoft-standard-WSL2', remaining)
    monkeypatch.setattr(pressure, 'observe_host_headroom', lambda: pytest.fail('Counter must not start near deadline'))
    assert pressure.observe_planning_headroom(context)['reason'] == 'insufficient_probe_time'
    assert not pressure._SAMPLING_LOCK.locked()


@pytest.mark.parametrize('platform,kernel,remaining', [
    ('linux', '6.6.87-microsoft-standard-WSL2', 11.5),  # red1: WSL minimum is 11 s
    ('linux', '6.6.87-generic', 5.5), ('win32', '', 5.5),
])
def test_sufficient_wsl_budget_and_existing_native_budgets_still_probe(monkeypatch, platform, kernel, remaining):
    context, _ = fixture(monkeypatch, platform, kernel, remaining)
    calls = []
    def unavailable():
        calls.append(True)
        raise RuntimeError('controlled unavailable counter')
    monkeypatch.setattr(pressure, 'observe_host_headroom', unavailable)
    assert pressure.observe_planning_headroom(context)['reason'] == 'fresh_headroom_unavailable'
    assert calls == [True] and not pressure._SAMPLING_LOCK.locked()


def test_deadline_expiring_during_failed_counter_cleanup_is_reported_and_unlocks(monkeypatch):
    context, clock = fixture(monkeypatch, 'linux', 'microsoft-standard-WSL2', 11.5)  # red1: WSL minimum 11 s
    def failed_cleanup():
        clock[0] += 12
        raise RuntimeError('counter timed out after owned cleanup')
    monkeypatch.setattr(pressure, 'observe_host_headroom', failed_cleanup)
    with pytest.raises(ApplicationServiceError) as error:
        pressure.observe_planning_headroom(context)
    assert error.value.code == 'resources.deadline'
    assert not pressure._SAMPLING_LOCK.locked()
