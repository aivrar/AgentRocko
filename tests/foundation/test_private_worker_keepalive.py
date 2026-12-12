"""Health failures retain accounting; dead/replaced processes cannot renew."""
from types import SimpleNamespace
import time

import pytest

from agent_rocko.private_worker_lifecycle import PrivateWorkerConflict, PrivateWorkerHeartbeat, PrivateWorkerLifecycleAuthority
from .test_private_worker_lifecycle import _authority, _definition, _launch, _port


@pytest.fixture
def ready_worker(tmp_path):
    containment, authority = _authority(tmp_path)
    definition = _definition('keepalive', _port())
    started = time.time_ns()
    reserved = authority.reserve(definition, holder_id='fixture', operation_id='fixture-load',
        command_id='reserve', observed_at_ns=started, lease_duration_ns=10_000_000_000)
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(definition.worker_id, record, expected_generation=reserved.generation,
        command_id='attach', observed_at_ns=time.time_ns())
    worker = authority.mark_ready(definition.worker_id, expected_generation=reserved.generation,
        command_id='ready', observed_at_ns=time.time_ns())
    try:
        yield containment, authority, worker, process, started + 10_000_000_000
    finally:
        authority.stop_worker(definition.worker_id)
        process.wait(timeout=10)


def until(predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.02)


def test_health_loss_keeps_same_worker_and_resource_heartbeats_then_recovers(ready_worker):
    _containment, authority, worker, _process, _expiry = ready_worker
    healthy = [True]
    callbacks = []
    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=worker.worker_id, generation=worker.generation,
        readiness_probe=lambda: healthy[0], heartbeat_callback=lambda: callbacks.append(time.time_ns()),
        interval_seconds=.1, failure_threshold=2)
    heartbeat.start()
    try:
        until(lambda: bool(callbacks))
        healthy[0] = False
        until(lambda: authority.get(worker.worker_id).state == 'degraded')
        degraded = authority.get(worker.worker_id)
        count = len(callbacks)
        until(lambda: authority.get(worker.worker_id).heartbeat_at_ns > degraded.heartbeat_at_ns)
        assert heartbeat.running and len(callbacks) > count
        healthy[0] = True
        until(lambda: authority.get(worker.worker_id).state == 'ready')
        recovered = authority.get(worker.worker_id)
        assert recovered.generation == worker.generation and recovered.process == worker.process
        assert recovered.lease_id == worker.lease_id and recovered.failure_code is None
    finally:
        heartbeat.stop()


@pytest.mark.parametrize('failure', ['dead', 'reused'])
def test_dead_or_reused_os_process_cannot_renew_even_with_active_registry_and_healthy_probe(
    ready_worker, monkeypatch, failure):
    _containment, authority, worker, process, _expiry = ready_worker
    if failure == 'dead':
        process.terminate()
        process.wait(timeout=10)
    else:
        monkeypatch.setattr('agent_rocko.private_worker_lifecycle.observe_process_identity',
            lambda pid, **kwargs: SimpleNamespace(state='running', process_start_token='other-process'), raising=False)
    callbacks = []
    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=worker.worker_id, generation=worker.generation,
        readiness_probe=lambda: True, heartbeat_callback=lambda: callbacks.append(True),
        interval_seconds=.1, failure_threshold=2)
    heartbeat.start()
    try:
        until(lambda: authority.get(worker.worker_id).state == 'degraded')
        until(lambda: heartbeat.last_error_kind == 'process_identity')
        assert heartbeat.running
        assert not callbacks
        assert authority.get(worker.worker_id).heartbeat_at_ns == worker.heartbeat_at_ns
    finally:
        heartbeat.stop()


def test_reconcile_cannot_publish_process_live_before_rejecting_missing_listener(ready_worker, monkeypatch):
    containment, authority, worker, _process, expiry = ready_worker
    future = expiry + 1
    monkeypatch.setattr('agent_rocko.private_worker_lifecycle.time.time_ns', lambda: future)
    restored = PrivateWorkerLifecycleAuthority(authority.database_path, containment=containment,
        build_id=authority.build_id, instance_id=authority.instance_id)
    before = restored.get(worker.worker_id)
    assert before.state == 'quarantined'
    transitions = []
    original_transition = restored.transition

    def observed_transition(*args, **kwargs):
        transitions.append(args[1])
        return original_transition(*args, **kwargs)

    monkeypatch.setattr(restored, 'transition', observed_transition)
    result = restored.reconcile(lambda _worker: True, observed_at_ns=future)
    assert 'process_live' not in transitions and 'ready' not in transitions
    assert not result['adopted_worker_ids']
    assert result['quarantined_worker_ids'] == [worker.worker_id]
    after = restored.get(worker.worker_id)
    assert after.state == 'stopped' and after.failure_code == 'worker.recovery_quarantined'
    assert not containment.active(component_id=worker.definition.component_id)
