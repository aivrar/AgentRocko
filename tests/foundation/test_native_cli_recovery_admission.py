import sys
from types import SimpleNamespace

import pytest

from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor
from agent_rocko.global_resource_broker import GlobalResourceBroker
from tests.foundation.test_native_cli_provider import _request
from tests.foundation.test_resource_governed_execution import _budget, _vector, _clock


@pytest.mark.parametrize('adapter_type', [CodexCliModelAdapter, GrokCliModelAdapter])
def test_managed_windows_cli_is_rejected_before_prompt_or_process_creation(tmp_path, monkeypatch, adapter_type):
    executable = tmp_path/'cli.EXE'
    executable.write_text('unexecuted fixture')
    executable.chmod(0o700)
    adapter = adapter_type(executable=executable, workspace_root=tmp_path, scratch_root=tmp_path)
    def unexpected(*args, **kwargs):
        pytest.fail('unsupported CLI reached execution')
    monkeypatch.setattr(adapter, '_execute', unexpected)
    observer = SimpleNamespace(process_started=unexpected, process_stopped=unexpected)
    with pytest.raises(ModelProviderError) as error:
        adapter.execute_with_process_observer(_request(), process_observer=observer)
    assert error.value.code == 'unsupported_process_recovery'
    assert not list(tmp_path.glob('agent-rocko-*.json'))


def test_recovery_admission_failure_releases_reserved_resources(tmp_path, monkeypatch):
    executable = tmp_path/'cli.exe'
    executable.write_text('unexecuted fixture')
    executable.chmod(0o700)
    adapter = CodexCliModelAdapter(executable=executable, workspace_root=tmp_path, scratch_root=tmp_path)
    monkeypatch.setattr(adapter, '_execute', lambda *args, **kwargs: pytest.fail('provider launched'))
    broker = GlobalResourceBroker(tmp_path/'resources.sqlite3', _budget())
    governed = ResourceGovernedModelExecutor(adapter, broker,
        owner_instance_id='owner', requested=_vector(50), clock_ns=_clock(100,110), lease_duration_ns=100)
    with pytest.raises(ModelProviderError) as error:
        governed.execute(_request())
    assert error.value.code == 'unsupported_process_recovery'
    snapshot = broker.snapshot()
    for field in ('active_count', 'active_process_count', 'active_activity_count', 'cleanup_required_count'):
        assert snapshot[field] == 0


def test_native_linux_cli_keeps_the_existing_owned_execution_path(tmp_path, monkeypatch):
    adapter = CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    observer = SimpleNamespace(process_started=lambda **kwargs: None, process_stopped=lambda **kwargs: None)
    expected = object()
    def execute(request, **kwargs):
        assert kwargs['process_observer'] is observer
        return expected
    monkeypatch.setattr(adapter, '_execute', execute)
    assert adapter.execute_with_process_observer(_request(), process_observer=observer) is expected
