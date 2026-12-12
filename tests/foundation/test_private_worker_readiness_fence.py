"""Readiness cannot be attributed to a replaced/dead process after its probe."""
# ruff: noqa: F811
from types import SimpleNamespace
import time

import pytest

from agent_rocko.private_worker_lifecycle import PrivateWorkerHeartbeat
from .test_private_worker_keepalive import ready_worker, until  # noqa: F401


@pytest.mark.parametrize('replacement', ['reused', 'dead'])
def test_healthy_probe_cannot_promote_a_process_replaced_or_killed_during_the_probe(
    ready_worker, monkeypatch, replacement):
    _containment, authority, worker, process, _expiry = ready_worker
    authority.transition(worker.worker_id, 'degraded', expected_generation=worker.generation,
        command_id='temporary-health-failure', observed_at_ns=time.time_ns(), failure_code='worker.readiness_lost')
    transitions = []
    transition = authority.transition

    def observed(*args, **kwargs):
        transitions.append(args[1])
        return transition(*args, **kwargs)

    monkeypatch.setattr(authority, 'transition', observed)

    def probe():
        if replacement == 'dead':
            process.terminate()
            process.wait(timeout=10)
        else:
            monkeypatch.setattr('agent_rocko.private_worker_lifecycle.observe_process_identity',
                lambda pid, **kwargs: SimpleNamespace(state='running', process_start_token='reused'))
        return True

    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=worker.worker_id, generation=worker.generation,
        readiness_probe=probe, interval_seconds=.1, failure_threshold=1)
    heartbeat.start()
    try:
        until(lambda: heartbeat.last_error_kind == 'process_identity')
        assert heartbeat.running
        assert 'ready' not in transitions
        assert authority.get(worker.worker_id).state == 'degraded'
    finally:
        heartbeat.stop()


@pytest.mark.parametrize('when', ['before_probe', 'during_probe'])
def test_reconcile_refuses_stale_registry_or_probe_replacement_without_stopping_process(
    ready_worker, monkeypatch, when):
    containment, authority, worker, process, _expiry = ready_worker
    replaced = [when == 'before_probe']
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.observe_process_identity',
        lambda pid, **kwargs: SimpleNamespace(state='running', process_start_token=
            'another-process' if replaced[0] else worker.process.process_start_token))

    def stop_forbidden(*args, **kwargs):
        raise AssertionError('An identity check must not kill a process')

    def probe(_worker):
        replaced[0] = True
        return True

    with monkeypatch.context() as mp:
        mp.setattr(containment, 'stop_exact', stop_forbidden)
        result = authority.reconcile(probe, observed_at_ns=time.time_ns())
    assert not result['adopted_worker_ids']
    assert result['quarantined_worker_ids'] == [worker.worker_id]
    assert authority.get(worker.worker_id).state != 'ready'
    assert process.poll() is None
