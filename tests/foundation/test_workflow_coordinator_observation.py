"""A coordinator-only read fault must not classify successful live work as blocked."""
import threading
from concurrent.futures import ThreadPoolExecutor

from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear


def test_workflow_accepts_real_owner_results_after_coordinator_read_fault(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    started, fault_seen = threading.Event(), threading.Event()
    execute = scenario.worker.execute
    snapshot = RecursiveOperationSupervisor._snapshot
    calls = []

    def worker(request, **kwargs):
        calls.append(request.request_id)
        started.set()
        assert fault_seen.wait(5), 'coordinator must observe this live worker'
        return execute(request, **kwargs)

    def observe(self):
        if (threading.current_thread().name.startswith('workflow-caller')
                and started.is_set() and not fault_seen.is_set()):
            fault_seen.set()
            raise OSError('coordinator-only transient read')
        return snapshot(self)

    monkeypatch.setattr(scenario.worker, 'execute', worker)
    monkeypatch.setattr(RecursiveOperationSupervisor, '_snapshot', observe)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='workflow-caller') as caller:
        result = caller.submit(scenario.run).result(timeout=15)
    assert fault_seen.is_set()
    assert result['status'] == 'accepted' and result['resource_status'] == 'clear'
    assert len(calls) == len(set(calls)) == 2
    assert len(result['rounds']) == 1
    _clear(scenario.broker)
