"""Coordinator read failures never abandon or replay a live owned execution."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_recursive_operation_supervisor import _authority, _work, _passed


@pytest.mark.parametrize('where,persistent,integrity,log_failure', [
    ('snapshot', False, False, False), ('cancel', False, False, False),
    ('snapshot', True, False, False), ('cancel', True, False, False),
    ('snapshot', True, True, False), ('snapshot', True, False, True),
])
def test_observation_error_retains_owner_and_real_settlement(tmp_path, monkeypatch, where, persistent, integrity, log_failure):
    authority, broker = _authority(tmp_path, (_work('worker'),))
    started, release, observed = threading.Event(), threading.Event(), threading.Event()
    effects, failures = [], []

    def execute(context):
        effects.append(context.workload.request.workload_id)
        started.set()
        assert release.wait(6), 'test must release its live executor'
        return _passed('worker')

    def fault():
        if (threading.current_thread().name.startswith('test-coordinator')
                and started.is_set() and (persistent or not failures)):
            failures.append(True)
            observed.set()
            raise (ValueError('injected integrity failure') if integrity else OSError('injected read failure'))

    class Signal:
        def is_set(self):
            if where == 'cancel':
                fault()
            return False

    debug_log = OperationDebugLog(tmp_path / 'logs') if log_failure else None
    logged_failures = []
    if debug_log is not None:
        emit = debug_log.emit

        def emit_failure(**kwargs):
            if kwargs['event_type'] == 'harness.supervisor.observation_failed':
                assert started.is_set() and not release.is_set()
                logged_failures.append(True)
                raise OSError('diagnostic disk unavailable')
            return emit(**kwargs)

        monkeypatch.setattr(debug_log, 'emit', emit_failure)
    supervisor = RecursiveOperationSupervisor(authority, broker, {'worker': execute}, debug_log=debug_log)
    original = supervisor._snapshot

    def snapshot():
        if where == 'snapshot':
            fault()
        return original()

    monkeypatch.setattr(supervisor, '_snapshot', snapshot)
    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='test-coordinator') as caller:
            pending = caller.submit(supervisor.run, run_id='observed', cancellation=Signal())
            assert started.wait(2) and observed.wait(2)
            try:
                if persistent:
                    result = pending.result(timeout=2)
                    assert result.status == 'draining'
                    assert result.blocked_reason == 'coordinator_observation_unavailable'
                    assert len(failures) == (1 if integrity else 3)
                    assert broker.snapshot()['active_count'] == 1
                    assert RecursiveOperationSupervisor(authority, broker, {'worker': execute}).run(run_id='competing').status == 'busy'
                else:
                    assert not pending.done(), 'a transient read must retain the result join'
            finally:
                release.set()
            if not persistent:
                assert pending.result(timeout=3).status == 'completed'
    finally:
        release.set()
    assert supervisor.wait_for_drain(timeout=3)
    assert authority.snapshot().status == 'completed'
    assert broker.snapshot()['active_count'] == broker.snapshot()['active_activity_count'] == 0
    assert effects == ['worker']
    assert bool(logged_failures) == log_failure
    # Ordinary reconciliation reads settled work; no second executor effect.
    assert RecursiveOperationSupervisor(authority, broker, {'worker': execute}).run(run_id='reconcile').status == 'completed'
    assert effects == ['worker']

