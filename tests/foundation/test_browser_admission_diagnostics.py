"""Refusal categories stay useful without disclosing another owner's details."""
from types import SimpleNamespace
import pytest

from agent_rocko.browser_control import BrowserControlBusy, BrowserControlUnavailable
from .test_browser_control import _context, _runtime, _FakeFactory, _FakeResourceBroker


@pytest.mark.parametrize('reason,expected', [
    ('insufficient_resources', 'insufficient_resources'),
    ('host_pressure_ram: domain=windows private-details', 'host_pressure_ram'),
    ('host_pressure_cpu: private-details', 'host_pressure_cpu'),
    ('exclusive_workspace_conflict:private-owner', 'exclusive_workspace_conflict'),
    ('provider_token_quota_exceeded:private-provider', 'provider_token_quota_exceeded'),
    ('unrecognized:private-details', 'resource_admission_rejected'),
    (None, 'resource_admission_rejected'),
    (['host_pressure_ram'], 'resource_admission_rejected'),
    ('host_pressure_unknown: observation=windows_timeout; private-path', 'host_pressure_unknown; observation=windows_timeout'),
    ('host_pressure_unknown: observation=secret-token; private-path', 'host_pressure_unknown'),
    ('host_pressure_unknown: private-owner observation=windows_timeout', 'host_pressure_unknown'),
])
def test_refusal_keeps_only_safe_code_before_any_browser_start(tmp_path, reason, expected):
    broker = _FakeResourceBroker(admitted=False)
    broker.admit = lambda *_args, **_kwargs: SimpleNamespace(admitted=False, receipt=None, reason=reason)
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    with pytest.raises(BrowserControlBusy) as error:
        runtime.open_session(_context(), viewport=(1280, 800))
    assert str(error.value) == 'global browser resource admission was rejected (' + expected + ')'
    assert not factory.drivers and runtime.list_sessions(_context())['session_count'] == 0


def test_admitted_without_receipt_is_unavailable_not_a_capacity_refusal(tmp_path):
    broker = _FakeResourceBroker()
    broker.admit = lambda *_args, **_kwargs: SimpleNamespace(admitted=True, receipt=None, reason='insufficient_resources')
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory, resource_broker=broker)
    with pytest.raises(BrowserControlUnavailable, match='inconsistent: admitted without receipt'):
        runtime.open_session(_context(), viewport=(1280, 800))
    assert not factory.drivers and runtime.list_sessions(_context())['session_count'] == 0
