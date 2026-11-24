"""Admitted CLI CPU limits survive provider wrappers without shared mutation."""
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import threading
from contextlib import contextmanager

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko import runtime_limits
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from .test_resource_governed_execution import (
    _budget, _clock, _model_request, _result, _vector,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_governed_execution import ResourceGovernedModelExecutor


class Observer:
    def process_started(self, **event):
        pass

    def process_stopped(self, **event):
        pass


@pytest.mark.parametrize('provider', [native.CodexCliModelAdapter,
                                     native.GrokCliModelAdapter, ClaudeSdkModelAdapter])
@pytest.mark.parametrize('managed', [False, True])
def test_parallel_calls_fence_each_exact_claim_and_keep_adapter_sterile(monkeypatch, tmp_path, provider, managed):
    monkeypatch.setattr(runtime_limits, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(runtime_limits, 'os', SimpleNamespace(sched_getaffinity=lambda _: set(range(12))))
    original_which = runtime_limits.shutil.which
    monkeypatch.setattr(runtime_limits.shutil, 'which',
        lambda name: '/usr/bin/' + name if name in ('nice', 'taskset') else original_which(name))
    monkeypatch.setattr(native.NativeCliModelAdapter, 'process_group_recovery_supported', property(lambda _: True))
    adapter = provider(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                       environment={'OMP_NUM_THREADS': '40', 'OPENBLAS_NUM_THREADS': '60'})
    if managed:
        @contextmanager
        def execution(*args, **kwargs):
            yield (sys.executable, sys.executable) if provider is ClaudeSdkModelAdapter else sys.executable

        if provider is ClaudeSdkModelAdapter:
            adapter.managed_sdk_state_root = tmp_path
            monkeypatch.setattr('agent_rocko.claude_sdk_runtime.ClaudeSdkRuntimeStore.execution', execution)
        else:
            adapter.managed_cli_state_root = tmp_path
            monkeypatch.setattr('agent_rocko.native_cli_runtime.NativeCliRuntimeStore.execution', execution)
    baseline = dict(adapter.environment)
    barrier = threading.Barrier(2)
    launches = []

    def launch(command, **kwargs):
        barrier.wait(timeout=5)
        launches.append((command, kwargs))
        raise ModelProviderError('boundary', 'observed bounded launch')

    monkeypatch.setattr(native, '_run_bounded_process', launch)

    def run(cpu):
        request = ModelRequest('bounded-' + str(cpu), (ModelMessage('user', 'Reply ready.'),))
        with pytest.raises(ModelProviderError, match='observed bounded launch'):
            adapter.execute_with_process_observer(request, process_observer=Observer(),
                cpu_millicores=cpu, operation_id='operation-' + str(cpu))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, (500, 2000)))
    assert sorted(len(command[5].split(',')) for command, _ in launches) == [1, 2]
    for command, kwargs in launches:
        assert command[:5] == ('/usr/bin/nice', '-n', '10', '/usr/bin/taskset', '--cpu-list')
        assert command[6] == sys.executable
        assert kwargs['contain_process_tree'] is True
        assert isinstance(kwargs['process_observer'], Observer)
        assert kwargs['environment']['OMP_NUM_THREADS'] == kwargs['environment']['OPENBLAS_NUM_THREADS']
        assert kwargs['environment']['OMP_THREAD_LIMIT'] in ('1', '2')
    assert adapter.environment == baseline
    assert not list(tmp_path.glob('agent-rocko-grok-*.json'))


def test_governed_dispatch_uses_its_receipt_cpu_and_operation(monkeypatch, tmp_path):
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', _budget())
    adapter = native.CodexCliModelAdapter(executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path)
    seen = []

    def execute(request, *, process_observer, cpu_millicores, operation_id, **kwargs):
        receipt = process_observer.receipt
        assert broker.lease_view(receipt.lease_id).status == 'active'
        assert cpu_millicores == receipt.request.requested.cpu_millicores
        assert operation_id == receipt.request.operation_id
        seen.append(cpu_millicores)
        return _result(request.request_id)

    monkeypatch.setattr(adapter, 'execute_with_process_observer', execute)
    governed = ResourceGovernedModelExecutor(adapter, broker, owner_instance_id='instance-1',
        requested=_vector(50), clock_ns=_clock(100, 110, 111, 112, 113, 114, 115, 116), lease_duration_ns=100)
    assert governed.execute(_model_request()).content == 'ok'
    assert seen == [50]
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('cpu,operation', [(0, 'job'), (True, 'job'), (1000, '')])
def test_bad_cpu_claim_never_reaches_a_child(monkeypatch, tmp_path, cpu, operation):
    monkeypatch.setattr(native.NativeCliModelAdapter, 'process_group_recovery_supported', property(lambda _: True))
    adapter = native.CodexCliModelAdapter(executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path)
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **k: pytest.fail('child launched'))
    with pytest.raises(ValueError):
        adapter.execute_with_process_observer(_model_request(), process_observer=Observer(),
            cpu_millicores=cpu, operation_id=operation)
