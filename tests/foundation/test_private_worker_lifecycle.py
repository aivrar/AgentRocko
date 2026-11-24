from __future__ import annotations

import socket
import sqlite3
import sys
import time
from dataclasses import replace

import pytest

from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.private_worker_lifecycle import (
    MAX_PRIVATE_WORKER_INVENTORY_PAGE,
    PRIVATE_WORKER_STORE_SCHEMA_VERSION,
    PrivateWorkerConflict,
    PrivateWorkerDefinition,
    PrivateWorkerError,
    PrivateWorkerHeartbeat,
    PrivateWorkerInventoryPage,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerListenerLeaseLost,
    PrivateWorkerShutdownParticipant,
)


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _definition(worker_id: str, port: int) -> PrivateWorkerDefinition:
    return PrivateWorkerDefinition(
        schema_version=1,
        worker_id=worker_id,
        component_id=f"component-{worker_id}",
        capability_id=f"capability-{worker_id}",
        host="127.0.0.1",
        port=port,
        readiness_kind="http",
        readiness_target="/health",
        warm_policy="on_demand",
        idle_timeout_seconds=None,
        supports_load=True,
        supports_unload=True,
        supports_cancel=True,
        supports_graceful_stop=True,
        supports_hard_release=True,
        supported_placement_families=("cpu",),
        expected_output_kinds=("artifact",),
        declared_blockers=(),
    )


def _authority(tmp_path):
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-private-worker-test",
    )
    authority = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    return containment, authority


def _launch(containment, definition, tmp_path):
    return containment.launch(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        component_id=definition.component_id,
        operation_id=f"runtime-{definition.worker_id}",
        cwd=tmp_path,
        observed_at_ns=time.time_ns(),
    )


def test_workers_share_capability_generation_across_ports_release_and_restart(tmp_path):
    _, authority = _authority(tmp_path)
    first_definition = _definition("first", 18510)
    second_definition = replace(_definition("second", 18511), capability_id=first_definition.capability_id)
    third_definition = replace(_definition("third", 18510), capability_id=first_definition.capability_id)
    def reserve(definition, command):
        return authority.reserve(definition, holder_id="test-supervisor", operation_id="test-load",
            command_id=command, observed_at_ns=time.time_ns(), check_port=False)
    first = reserve(first_definition, "first-reserve")
    second = reserve(second_definition, "second-reserve")
    assert (first.generation, second.generation) == (1, 2)
    # A distinct worker on an occupied port still cannot bypass H1 ownership.
    with pytest.raises(PrivateWorkerConflict, match="endpoint_already_reserved"):
        reserve(third_definition, "third-occupied")
    assert authority.stop_worker(first.worker_id).cleanup_verified
    third = reserve(third_definition, "third-released-port")
    assert third.generation == 3
    assert reserve(first_definition, "first-reserve") == first  # Durable command replay.
    restarted = PrivateWorkerLifecycleAuthority(authority.database_path, containment=authority.containment,
        build_id=authority.build_id, instance_id=authority.instance_id)
    assert restarted.stop_worker(third.worker_id).cleanup_verified
    resumed = restarted.reserve(first_definition, holder_id="test-supervisor", operation_id="test-load",
        command_id="first-reload", observed_at_ns=time.time_ns(), check_port=False)
    assert resumed.generation == 4
    with pytest.raises(PrivateWorkerConflict, match="generation mismatch"):
        restarted.mark_ready(first.worker_id, expected_generation=first.generation,
            command_id="stale-ready", observed_at_ns=time.time_ns())


def test_private_worker_reserve_attach_ready_heartbeat_and_exact_stop(tmp_path):
    containment, authority = _authority(tmp_path)
    definition = _definition("worker-one", _port())
    now = time.time_ns()
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-one",
        command_id="reserve-worker-one",
        observed_at_ns=now,
    )
    process, record = _launch(containment, definition, tmp_path)
    attached = authority.attach_process(
        definition.worker_id,
        record,
        expected_generation=reserved.generation,
        command_id="attach-worker-one",
        observed_at_ns=time.time_ns(),
    )
    ready = authority.mark_ready(
        definition.worker_id,
        expected_generation=attached.generation,
        command_id="ready-worker-one",
        observed_at_ns=time.time_ns(),
    )
    assert ready.state == "ready"
    assert [
        lease.endpoint.port
        for lease in authority.discover(observed_at_ns=time.time_ns())
    ] == [definition.port]
    heartbeat = authority.heartbeat(
        definition.worker_id,
        expected_generation=ready.generation,
        command_id="heartbeat-worker-one",
        observed_at_ns=time.time_ns(),
    )
    assert heartbeat.heartbeat_at_ns is not None

    graceful_calls = []
    receipt = authority.stop_worker(
        definition.worker_id,
        graceful_stop=lambda: graceful_calls.append(True) or {"requested": True},
    )
    process.wait(timeout=10)
    assert graceful_calls == [True]
    assert receipt.cleanup_verified
    assert receipt.process_survivor_pid is None
    assert authority.discover(observed_at_ns=time.time_ns()) == ()
    assert containment.active(component_id=definition.component_id) == ()
    assert authority.integrity_check()["status"] == "ok"
    snapshot = authority.snapshot(observed_at_ns=time.time_ns())
    assert snapshot["active_process_count"] == 0
    assert snapshot["discoverable_listener_count"] == 0
    assert snapshot["cleanup_pending_worker_ids"] == []


def test_private_worker_illegal_transition_and_command_conflict_fail_closed(tmp_path):
    _containment, authority = _authority(tmp_path)
    definition = _definition("worker-conflict", _port())
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-conflict",
        command_id="reserve-worker-conflict",
        observed_at_ns=time.time_ns(),
    )
    with pytest.raises(PrivateWorkerConflict, match="illegal"):
        authority.transition(
            definition.worker_id,
            "loaded",
            expected_generation=reserved.generation,
            command_id="illegal-loaded",
            observed_at_ns=time.time_ns(),
        )
    with pytest.raises(PrivateWorkerConflict, match="different input"):
        authority.reserve(
            _definition("worker-conflict", _port()),
            holder_id="runtime-supervisor",
            operation_id="runtime-worker-conflict",
            command_id="reserve-worker-conflict",
            observed_at_ns=time.time_ns(),
        )


def test_restart_demotes_readiness_then_exact_probe_adopts_same_process(tmp_path):
    containment, authority = _authority(tmp_path)
    definition = _definition("worker-adopt", _port())
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-adopt",
        command_id="reserve-worker-adopt",
        observed_at_ns=time.time_ns(),
    )
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(
        definition.worker_id,
        record,
        expected_generation=reserved.generation,
        command_id="attach-worker-adopt",
        observed_at_ns=time.time_ns(),
    )
    authority.mark_ready(
        definition.worker_id,
        expected_generation=reserved.generation,
        command_id="ready-worker-adopt",
        observed_at_ns=time.time_ns(),
    )

    restarted = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    assert restarted.get(definition.worker_id).state == "reserved"
    assert restarted.discover(observed_at_ns=time.time_ns()) == ()
    result = restarted.reconcile(lambda _worker: True, observed_at_ns=time.time_ns())
    assert result["adopted_worker_ids"] == [definition.worker_id]
    assert restarted.get(definition.worker_id).state == "ready"
    assert process.poll() is None
    restarted_again = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    second = restarted_again.reconcile(
        lambda _worker: True, observed_at_ns=time.time_ns()
    )
    assert second["adopted_worker_ids"] == [definition.worker_id]
    assert restarted_again.get(definition.worker_id).state == "ready"
    restarted_again.stop_worker(definition.worker_id)
    process.wait(timeout=10)


def test_failed_recovery_probe_quarantines_and_cleans_exact_process(tmp_path):
    containment, authority = _authority(tmp_path)
    definition = _definition("worker-quarantine", _port())
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-quarantine",
        command_id="reserve-worker-quarantine",
        observed_at_ns=time.time_ns(),
    )
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(
        definition.worker_id,
        record,
        expected_generation=reserved.generation,
        command_id="attach-worker-quarantine",
        observed_at_ns=time.time_ns(),
    )
    restarted = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    result = restarted.reconcile(lambda _worker: False, observed_at_ns=time.time_ns())
    process.wait(timeout=10)
    assert result["quarantined_worker_ids"] == [definition.worker_id]
    assert restarted.get(definition.worker_id).state == "stopped"
    assert restarted.get(definition.worker_id).cleanup_verified


def test_reconcile_worker_filter_does_not_touch_another_subsystem(tmp_path):
    containment, authority = _authority(tmp_path)
    launched = {}
    for worker_id in ("comfy-worker", "tts-worker"):
        definition = _definition(worker_id, _port())
        reserved = authority.reserve(
            definition,
            holder_id="runtime-supervisor",
            operation_id=f"runtime-{worker_id}",
            command_id=f"reserve-{worker_id}",
            observed_at_ns=time.time_ns(),
        )
        process, record = _launch(containment, definition, tmp_path)
        launched[worker_id] = process
        authority.attach_process(
            worker_id,
            record,
            expected_generation=reserved.generation,
            command_id=f"attach-{worker_id}",
            observed_at_ns=time.time_ns(),
        )

    restarted = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    result = restarted.reconcile(
        lambda _worker: False,
        observed_at_ns=time.time_ns(),
        worker_ids=("comfy-worker",),
    )
    launched["comfy-worker"].wait(timeout=10)
    assert result["quarantined_worker_ids"] == ["comfy-worker"]
    assert launched["tts-worker"].poll() is None
    assert restarted.get("tts-worker").state == "reserved"

    restarted.stop_worker("tts-worker")
    launched["tts-worker"].wait(timeout=10)


def test_private_worker_shutdown_participant_releases_every_worker(tmp_path):
    containment, authority = _authority(tmp_path)
    processes = []
    for index in (1, 2):
        definition = _definition(f"worker-{index}", _port())
        reserved = authority.reserve(
            definition,
            holder_id="runtime-supervisor",
            operation_id=f"runtime-worker-{index}",
            command_id=f"reserve-worker-{index}",
            observed_at_ns=time.time_ns(),
        )
        process, record = _launch(containment, definition, tmp_path)
        processes.append(process)
        authority.attach_process(
            definition.worker_id,
            record,
            expected_generation=reserved.generation,
            command_id=f"attach-worker-{index}",
            observed_at_ns=time.time_ns(),
        )
    result = PrivateWorkerShutdownParticipant(authority).stop()
    for process in processes:
        process.wait(timeout=10)
    assert result["clean"]
    assert result["listener_survivors"] == []
    assert result["process_survivors"] == []


@pytest.mark.parametrize("failure", ["probe", "renewal", "heartbeat"])
def test_heartbeat_renews_healthy_worker_and_degrades_repeated_failure(
    tmp_path, monkeypatch, failure,
):
    containment, authority = _authority(tmp_path)
    definition = _definition("worker-heartbeat", _port())
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-heartbeat",
        command_id="reserve-worker-heartbeat",
        observed_at_ns=time.time_ns(),
    )
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(
        definition.worker_id,
        record,
        expected_generation=reserved.generation,
        command_id="attach-worker-heartbeat",
        observed_at_ns=time.time_ns(),
    )
    ready = authority.mark_ready(
        definition.worker_id,
        expected_generation=reserved.generation,
        command_id="ready-worker-heartbeat",
        observed_at_ns=time.time_ns(),
    )
    probe = {"healthy": True}
    callback_count = {"value": 0}

    def heartbeat_callback():
        callback_count["value"] += 1
        if failure == "renewal" and not probe["healthy"]:
            raise RuntimeError("resource renewal failed")

    heartbeat = PrivateWorkerHeartbeat(
        authority,
        worker_id=definition.worker_id,
        generation=ready.generation,
        readiness_probe=lambda: failure != "probe" or probe["healthy"],
        heartbeat_callback=heartbeat_callback,
        interval_seconds=0.1,
        failure_threshold=2,
    )
    heartbeat.start()
    deadline = time.monotonic() + 2
    while authority.get(definition.worker_id).heartbeat_at_ns == ready.heartbeat_at_ns:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert callback_count["value"] >= 1
    if failure == "heartbeat":
        def failed_heartbeat(*args, **kwargs):
            raise RuntimeError("lifecycle heartbeat failed")
        monkeypatch.setattr(authority, "heartbeat", failed_heartbeat)
    probe["healthy"] = False
    deadline = time.monotonic() + 2
    while authority.get(definition.worker_id).state != "degraded":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    heartbeat.stop()
    assert not heartbeat.running
    assert heartbeat.last_error == {
        "probe": "worker readiness failed repeatedly",
        "renewal": "RuntimeError: resource renewal failed",
        "heartbeat": "RuntimeError: lifecycle heartbeat failed",
    }[failure]
    authority.stop_worker(definition.worker_id)
    process.wait(timeout=10)


@pytest.mark.parametrize('failure_stage', ['before_probe', 'after_probe'])
def test_identity_uncertainty_keeps_monitoring_without_admitting_work(tmp_path, monkeypatch, failure_stage):
    containment, authority = _authority(tmp_path)
    definition = _definition('worker-identity-recovery', _port())
    reserved = authority.reserve(definition, holder_id='runtime-supervisor',
        operation_id='runtime-worker-identity-recovery', command_id='reserve-identity',
        observed_at_ns=time.time_ns())
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(definition.worker_id, record, expected_generation=reserved.generation,
        command_id='attach-identity', observed_at_ns=time.time_ns())
    ready = authority.mark_ready(definition.worker_id, expected_generation=reserved.generation,
        command_id='ready-identity', observed_at_ns=time.time_ns())
    original = authority.exact_process_is_live
    state = {'confirmed': False, 'observations': 0, 'probes': 0}

    def identity(snapshot):
        state['observations'] += 1
        if state['confirmed']:
            return original(snapshot)
        return failure_stage == 'after_probe' and state['observations'] % 2 == 1

    def probe():
        state['probes'] += 1
        return True

    monkeypatch.setattr(authority, 'exact_process_is_live', identity)
    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=definition.worker_id,
        generation=ready.generation, readiness_probe=probe, interval_seconds=0.1,
        failure_threshold=2)
    try:
        heartbeat.start()
        deadline = time.monotonic() + 3
        while state['observations'] < 4 or authority.get(definition.worker_id).state != 'degraded':
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert heartbeat.running
        assert process.poll() is None
        assert authority.get(definition.worker_id).process == ready.process
        if failure_stage == 'before_probe':
            assert state['probes'] == 0
        state['confirmed'] = True
        deadline = time.monotonic() + 3
        while authority.get(definition.worker_id).state != 'ready':
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert authority.get(definition.worker_id).generation == ready.generation
        assert heartbeat.last_error is None
    finally:
        heartbeat.stop()
        authority.stop_worker(definition.worker_id)
        process.wait(timeout=10)


def test_expired_listener_is_distinct_and_never_revived(tmp_path, monkeypatch):
    containment, authority = _authority(tmp_path)
    definition = _definition('worker-expired-listener', _port())
    reserved = authority.reserve(definition, holder_id='runtime-supervisor',
        operation_id='runtime-expired-listener', command_id='reserve-expired',
        observed_at_ns=time.time_ns(), lease_duration_ns=1_000_000_000)
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(definition.worker_id, record, expected_generation=reserved.generation,
        command_id='attach-expired', observed_at_ns=time.time_ns())
    ready = authority.mark_ready(definition.worker_id, expected_generation=reserved.generation,
        command_id='ready-expired', observed_at_ns=time.time_ns())
    # Simulate elapsed time; no real lease-length wait and no database mutation.
    with pytest.raises(PrivateWorkerListenerLeaseLost, match='lease_not_active'):
        authority.heartbeat(definition.worker_id, expected_generation=ready.generation,
            command_id='expired-renewal', observed_at_ns=ready.updated_at_ns+2_000_000_000)
    assert authority.get(definition.worker_id).heartbeat_at_ns == ready.heartbeat_at_ns

    failures = {'count': 0}

    def lost(*args, **kwargs):
        failures['count'] += 1
        if failures['count'] <= 3:
            raise RuntimeError('transient renewal failure before expiry')
        raise PrivateWorkerListenerLeaseLost('listener renewal failed: lease_not_active')

    monkeypatch.setattr(authority, 'heartbeat', lost)
    heartbeat = PrivateWorkerHeartbeat(authority, worker_id=definition.worker_id,
        generation=ready.generation, readiness_probe=lambda: True, interval_seconds=0.1)
    try:
        heartbeat.start()
        deadline = time.monotonic()+3
        while heartbeat.running:
            assert time.monotonic()<deadline
            time.sleep(0.02)
        current = authority.get(definition.worker_id)
        assert current.state == 'degraded'
        assert current.failure_code == 'worker.listener_lease_lost'
        reloaded = PrivateWorkerLifecycleAuthority(authority.database_path,
            containment=containment, build_id='build-test', instance_id='distro-private-worker-test')
        assert reloaded.get(definition.worker_id).failure_code == 'worker.listener_lease_lost'
        assert heartbeat.last_error_kind == 'listener_lease_lost'
        assert process.poll() is None
    finally:
        heartbeat.stop()
        authority.stop_worker(definition.worker_id)
        process.wait(timeout=10)


@pytest.mark.parametrize('state', ['ready', 'degraded'])
def test_reconcile_quarantines_expired_listener_without_blocking_healthy_worker(tmp_path, state):
    containment, authority = _authority(tmp_path)
    processes=[]
    for name, duration in [('expired-worker', 10_000_000_000), ('healthy-worker', 120_000_000_000)]:
        definition=_definition(name, _port())
        reserved=authority.reserve(definition, holder_id='runtime-supervisor', operation_id='runtime-'+name,
            command_id='reserve-'+name, observed_at_ns=time.time_ns(), lease_duration_ns=duration)
        process, record=_launch(containment, definition, tmp_path)
        processes.append(process)
        authority.attach_process(name, record, expected_generation=reserved.generation,
            command_id='attach-'+name, observed_at_ns=time.time_ns())
        authority.mark_ready(name, expected_generation=reserved.generation,
            command_id='ready-'+name, observed_at_ns=time.time_ns())
        if name == 'expired-worker' and state == 'degraded':
            authority.transition(name, 'degraded', expected_generation=reserved.generation,
                command_id='degrade-'+name, observed_at_ns=time.time_ns(), failure_code='worker.readiness_lost')
    now=time.time_ns()+20_000_000_000
    try:
        result=authority.reconcile(lambda worker: True, observed_at_ns=now)
        assert result['quarantined_worker_ids'] == ['expired-worker']
        assert result['adopted_worker_ids'] == ['healthy-worker']
        expired=authority.get('expired-worker')
        assert expired.state == 'stopped' and expired.cleanup_verified
        assert expired.failure_code == 'worker.recovery_quarantined'
        assert authority.get('healthy-worker').state == 'ready'
        assert processes[0].poll() is not None
        assert processes[1].poll() is None
    finally:
        authority.stop_worker('healthy-worker', observed_at_ns=now+1)
        for process in processes:process.wait(timeout=10)


def test_private_worker_heartbeat_stop_rejects_a_surviving_thread(tmp_path):
    class SurvivingThread:
        @staticmethod
        def join(_timeout: float) -> None:
            return None

        @staticmethod
        def is_alive() -> bool:
            return True

    _containment, authority = _authority(tmp_path)
    heartbeat = PrivateWorkerHeartbeat(
        authority,
        worker_id="worker-survivor",
        generation=1,
        readiness_probe=lambda: True,
    )
    heartbeat._thread = SurvivingThread()  # type: ignore[assignment]
    with pytest.raises(PrivateWorkerError, match="survived shutdown"):
        heartbeat.stop(join_timeout_seconds=0)


def test_new_distro_instance_reaps_prior_exact_worker_before_rebinding(tmp_path):
    containment, authority = _authority(tmp_path)
    definition = _definition("worker-prior-instance", _port())
    reserved = authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-prior-instance",
        command_id="reserve-worker-prior-instance",
        observed_at_ns=time.time_ns(),
    )
    process, record = _launch(containment, definition, tmp_path)
    authority.attach_process(
        definition.worker_id,
        record,
        expected_generation=reserved.generation,
        command_id="attach-worker-prior-instance",
        observed_at_ns=time.time_ns(),
    )

    next_containment = DistroProcessContainment(
        containment.database_path,
        distro_instance_id="distro-private-worker-next",
    )
    rebound = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=next_containment,
        build_id="build-next",
        instance_id="distro-private-worker-next",
    )
    process.wait(timeout=10)
    prior = rebound.get(definition.worker_id)
    assert prior.state == "stopped"
    assert prior.cleanup_verified
    assert prior.failure_code == "worker.previous_instance_reaped"
    assert next_containment.active() == ()

    next_generation = rebound.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-prior-instance-next",
        command_id="reserve-worker-prior-instance-next",
        observed_at_ns=time.time_ns(),
    )
    assert next_generation.generation == reserved.generation + 1


def test_private_worker_inventory_is_revisioned_bounded_keyset_page(
    tmp_path, monkeypatch
):
    _containment, authority = _authority(tmp_path)
    empty = authority.inventory_page(limit=1)
    assert isinstance(empty, PrivateWorkerInventoryPage)
    assert empty.revision == 1
    assert empty.workers == ()
    assert empty.next_worker_id is None
    assert not empty.has_more

    definitions = {}
    for worker_id in ("worker-c", "worker-a", "worker-b"):
        definition = _definition(worker_id, _port())
        definitions[worker_id] = definition
        authority.reserve(
            definition,
            holder_id="runtime-supervisor",
            operation_id=f"runtime-{worker_id}",
            command_id=f"reserve-{worker_id}",
            observed_at_ns=time.time_ns(),
        )

    decoded_rows = 0
    original_decoder = PrivateWorkerLifecycleAuthority._snapshot_row

    def counting_decoder(row):
        nonlocal decoded_rows
        decoded_rows += 1
        return original_decoder(row)

    monkeypatch.setattr(
        PrivateWorkerLifecycleAuthority,
        "_snapshot_row",
        staticmethod(counting_decoder),
    )
    first = authority.inventory_page(limit=2)
    assert decoded_rows == 2
    assert first.revision == empty.revision + 3
    assert [worker.worker_id for worker in first.workers] == [
        "worker-a",
        "worker-b",
    ]
    assert first.after_worker_id is None
    assert first.next_worker_id == "worker-b"
    assert first.requested_limit == 2
    assert first.has_more

    decoded_rows = 0
    second = authority.inventory_page(after_worker_id=first.next_worker_id, limit=2)
    assert decoded_rows == 1
    assert second.revision == first.revision
    assert [worker.worker_id for worker in second.workers] == ["worker-c"]
    assert second.next_worker_id == "worker-c"
    assert not second.has_more

    replayed = authority.reserve(
        definitions["worker-a"],
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-a",
        command_id="reserve-worker-a",
        observed_at_ns=time.time_ns(),
    )
    assert replayed.worker_id == "worker-a"
    assert authority.inventory_page(limit=1).revision == first.revision

    authority.complete_stop(
        "worker-a",
        expected_generation=1,
        command_id="stop-worker-a",
        observed_at_ns=time.time_ns(),
        cleanup_verified=True,
    )
    assert authority.inventory_page(limit=1).revision == first.revision + 1
    for worker_id in ("worker-b", "worker-c"):
        authority.complete_stop(
            worker_id,
            expected_generation=1,
            command_id=f"stop-{worker_id}",
            observed_at_ns=time.time_ns(),
            cleanup_verified=True,
        )
    durable_revision = authority.inventory_page(limit=1).revision
    restarted = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=authority.containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    assert restarted.inventory_page(limit=1).revision == durable_revision

    with pytest.raises(ValueError, match="limit"):
        authority.inventory_page(limit=0)
    with pytest.raises(ValueError, match="limit"):
        authority.inventory_page(limit=MAX_PRIVATE_WORKER_INVENTORY_PAGE + 1)
    with pytest.raises(ValueError, match="limit"):
        authority.inventory_page(limit=True)
    with pytest.raises(ValueError, match="after_worker_id"):
        authority.inventory_page(after_worker_id="")


def test_private_worker_v1_store_migrates_to_durable_inventory_revision(tmp_path):
    _containment, authority = _authority(tmp_path)
    definition = _definition("worker-legacy", _port())
    authority.reserve(
        definition,
        holder_id="runtime-supervisor",
        operation_id="runtime-worker-legacy",
        command_id="reserve-worker-legacy",
        observed_at_ns=time.time_ns(),
    )
    with sqlite3.connect(authority.database_path) as connection:
        connection.executescript(
            """
            BEGIN IMMEDIATE;
            ALTER TABLE private_worker_metadata RENAME TO private_worker_metadata_v2;
            CREATE TABLE private_worker_metadata (
                singleton INTEGER PRIMARY KEY CHECK (singleton=1),
                schema_version INTEGER NOT NULL,
                build_id TEXT NOT NULL,
                instance_id TEXT NOT NULL,
                listener_state_json BLOB NOT NULL
            );
            INSERT INTO private_worker_metadata
                (singleton,schema_version,build_id,instance_id,listener_state_json)
            SELECT singleton,1,build_id,instance_id,listener_state_json
            FROM private_worker_metadata_v2;
            DROP TABLE private_worker_metadata_v2;
            PRAGMA user_version=1;
            COMMIT;
            """
        )

    migrated = PrivateWorkerLifecycleAuthority(
        authority.database_path,
        containment=authority.containment,
        build_id="build-test",
        instance_id="distro-private-worker-test",
    )
    page = migrated.inventory_page(limit=1)
    assert [worker.worker_id for worker in page.workers] == ["worker-legacy"]
    assert page.revision >= 1
    assert migrated.integrity_check()["worker_collection_revision"] == page.revision
    with sqlite3.connect(authority.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == (
            PRIVATE_WORKER_STORE_SCHEMA_VERSION
        )
        metadata = connection.execute(
            "SELECT schema_version,worker_collection_revision "
            "FROM private_worker_metadata WHERE singleton=1"
        ).fetchone()
    assert metadata == (PRIVATE_WORKER_STORE_SCHEMA_VERSION, page.revision)
