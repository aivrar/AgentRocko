"""Unknown admission stays refused and gains only fixed, non-sensitive causes."""
from types import SimpleNamespace
import subprocess

import pytest

from agent_rocko import host_resource_pressure as pressure
from .test_host_pressure_admission import heavy_request,sample


@pytest.fixture(autouse=True)
def isolate_refusal_hold(monkeypatch):
    # Each case represents a separate counter outcome, not a retry of the
    # previous case's intentionally held refusal.
    monkeypatch.setattr(pressure, '_REFUSAL_HOLD', None)
    # These cases inject the one-shot Windows transport; session faults have their own tests.
    monkeypatch.setattr(pressure, 'sys', SimpleNamespace(platform='win32'))


@pytest.mark.parametrize('fault,expected',[(subprocess.TimeoutExpired(['private-path'],4),'windows_timeout'),
    (OSError('private-path and token'),'windows_unavailable'),(ValueError('secret payload'),'windows_invalid')])
def test_windows_observer_failure_is_finite_and_still_refuses(monkeypatch,fault,expected):
    monkeypatch.setattr(pressure,'windows_host_observer_environment',lambda:{'AR_WINDOWS_RESOURCE_POWERSHELL':'fixed'})
    monkeypatch.setattr(pressure,'_counter_output',lambda *a,**k:(_ for _ in ()).throw(fault))
    guard=pressure.HostResourcePressureGuard(host_observer=pressure._windows_host)
    reason=guard(heavy_request())
    assert reason.startswith('host_pressure_unknown: observation='+expected+';')
    assert all(secret not in reason for secret in ('private-path','token','secret payload'))


def test_stale_sample_and_gpu_failure_stay_distinct(monkeypatch):
    monkeypatch.setattr(pressure,'_REFUSAL_HOLD',None)
    stale=pressure.HostResourcePressureGuard(host_observer=lambda:{**sample(),'collection_started_monotonic':pressure.time.monotonic()-4})
    assert 'observation=sample_stale;' in stale(heavy_request())
    def gpu():raise subprocess.TimeoutExpired(['private-gpu-command'],3)
    guard=pressure.HostResourcePressureGuard(host_observer=sample,gpu_observer=gpu)
    reason=guard(heavy_request(vram={'GPU-a':1024}))
    assert 'observation=gpu_timeout;' in reason and 'private-gpu' not in reason
    assert guard(heavy_request()) is None # A GPU failure cannot poison CPU-only work.


@pytest.mark.parametrize('code,size,expected',[(1,2,'windows_exit'),(0,16385,'windows_output_limit')])
def test_command_exit_and_bounded_output_are_distinct(monkeypatch,code,size,expected):
    monkeypatch.setattr(pressure,'windows_host_observer_environment',lambda:{'AR_WINDOWS_RESOURCE_POWERSHELL':'fixed'})
    def run(*args,**kwargs):
        kwargs['stdout'].write(b'x'*size)
        return SimpleNamespace(returncode=code)
    monkeypatch.setattr(pressure.subprocess,'run',run)
    guard=pressure.HostResourcePressureGuard(host_observer=pressure._windows_host)
    assert 'observation='+expected+';' in guard(heavy_request())
