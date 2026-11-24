"""Source310b (auditor, letter 021606Z), two ways a Stop did not take. First: a Stop releases a step's lease just after it saves the step as cancelled. The
workflow's driver may read in between and get `cleanup_required`. It reads again, up to the drain deadline, and only
then believes it. Here the real release is held behind a gate while the real driver reads. Second: a pause, resume or
Stop that met a journal write in flight was refused outright. It now waits briefly and goes through."""
import threading

import pytest

from agent_rocko import orchestration_workflow_journal as journal_module
from agent_rocko import orchestration_workflow_runtime as runtime_module
from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _block_worker, _clear, _completion_events, _until


@pytest.mark.parametrize('opens', [True, False], ids=['release_arrives', 'release_never_arrives'])
def test_a_stop_whose_lease_release_is_still_on_its_way(tmp_path, monkeypatch, opens):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    runtime = BoundedWorkflowRuntime(scenario.controller)
    entered, worker_gate, calls = _block_worker(monkeypatch, scenario)
    held, gate = threading.Event(), threading.Event()
    release = scenario.broker.release

    def gated(**row):
        # The step is already saved as cancelled; its lease stays active until the gate opens.
        if row.get('reason') == 'workload_cancelled':
            held.set()
            assert gate.wait(30), 'the held release was never let go'
        return release(**row)

    reads = []  # What the driver's thread read: (workflow status, resource status, release held).
    read = scenario.controller.read

    def watched(workflow_id):
        result = read(workflow_id)
        if threading.current_thread() is not threading.main_thread():
            reads.append((result['status'], result['resource_status'], held.is_set() and not gate.is_set()))
        return result

    monkeypatch.setattr(scenario.broker, 'release', gated)
    monkeypatch.setattr(scenario.controller, 'read', watched)
    if not opens:
        # The deadline is shared with the wait for the step's owner, which has used some of it by then.
        monkeypatch.setattr(runtime_module, '_DRAIN_TIMEOUT_SECONDS', 3)
    early = lambda: reads.count(('stopping', 'cleanup_required', True))  # noqa: E731
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, 'stop-run')
        assert entered.wait(5)
        scenario.control('cancel')
        # The driver is back from its run and waiting for the step's owner; only then does the step finish. Its
        # owner saves it as cancelled and goes to release the lease, on its own thread.
        _until(lambda: ('stopping', 'active', False) in reads)
        worker_gate.set()
        assert held.wait(10), 'no step lease was released as cancelled'
        ran = len(calls)
        if opens:
            # One pass of the driver reads three times. More than that is the driver reading again, and again.
            _until(lambda: early() >= 6)
            assert runtime.snapshot()['state'] != 'cleanup_required'
            assert runtime.completion(scenario.workflow_id) is None
            gate.set()
            completion = _until(lambda: runtime.completion(scenario.workflow_id))
            assert completion['status'] == 'cancelled'
            assert scenario.controller.read(scenario.workflow_id)['resource_status'] == 'clear'
            assert len(_completion_events(runtime, scenario.workflow_id)) == 1
            assert runtime.snapshot()['state'] != 'cleanup_required'
            assert runtime.stop(timeout_seconds=10)['clean']
            _clear(scenario.broker)
        else:
            # A lease that stays held is still reported, after the re-reads and not on the first one.
            _until(lambda: runtime.snapshot()['state'] == 'cleanup_required')
            assert early() >= 5  # One pass reads three times; the rest are the re-reads.
            assert runtime.completion(scenario.workflow_id) is None
        assert len(calls) == ran  # The wait ran no work.
    finally:
        gate.set()
        worker_gate.set()
        runtime.stop(timeout_seconds=10)


@pytest.mark.parametrize('status, control, resources, waits', [
    ('cancelled', 'cancelled', 'cleanup_required', True), ('active', 'cancelled', 'cleanup_required', True),
    ('accepted', 'active', 'cleanup_required', True), ('blocked', 'active', 'cleanup_required', True),
    # Work that is neither stopping nor finished gets no wait, and neither does any other reading.
    ('active', 'active', 'cleanup_required', False), ('active', 'paused', 'cleanup_required', False),
    ('cancelled', 'cancelled', 'active', False), ('accepted', 'active', 'clear', False),
])
def test_only_a_stopping_or_finished_workflow_is_read_again(status, control, resources, waits):
    state = {'status': status, 'desired_control': control}
    assert runtime_module._lease_settling(state, {'resource_status': resources}) is waits


@pytest.mark.parametrize('action, saved', [('cancel', 'cancelled'), ('pause', 'paused')])
def test_a_control_that_meets_a_journal_write_in_flight_waits_and_lands(tmp_path, action, saved):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    taken, free = threading.Event(), threading.Event()

    def writer():  # Another writer of this journal, in the middle of its write.
        with journal._mutation():
            taken.set()
            free.wait(10)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert taken.wait(5)
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            journal._mutation()  # The lease really is held: an untried control would be refused here.
        threading.Timer(.5, free.set).start()
        scenario.control(action)
        assert journal.snapshot()['desired_control'] == saved
    finally:
        free.set()
        thread.join(10)


def test_a_control_whose_journal_stays_busy_is_refused_after_the_tries(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    monkeypatch.setattr(journal_module, 'CONTROL_WAITS', (.01, .02, .03))
    tries = []
    acquire = scenario.controller._journal(scenario.workflow_id).store.acquire_execution_lease

    def counted(stream_id):
        tries.append(stream_id)
        return acquire(stream_id)

    with journal._mutation():
        monkeypatch.setattr(journal.store, 'acquire_execution_lease', counted)
        with pytest.raises(HarnessExecutionLeaseUnavailable):
            scenario.control('cancel')
    assert tries == [journal.stream_id] * 4  # One try and one more after each wait, then the error as before.
    assert journal.snapshot()['desired_control'] == 'active'
