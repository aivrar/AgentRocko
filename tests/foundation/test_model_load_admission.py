"""Cold allocations cannot spend the same headroom or lose their fence on timeout."""
from dataclasses import replace
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko.global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor
from tests.foundation.test_global_resource_broker import _budget, _request, _vector


def setup_broker(tmp_path, **kwargs):
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget(), **kwargs)
    first = broker.admit(_request("first", duration_ns=10**11), now_ns=100).receipt
    second = broker.admit(_request("second", duration_ns=10**11), now_ns=100).receipt
    return broker, first, second


def headroom(broker, receipt):
    # Represent a significant cold peak on both the tiny and real-size fixtures.
    return broker.effect_headroom(receipt, now_ns=receipt.admitted_at_ns + 10,
                                 required_ram_bytes=max(1, broker.budget.total.ram_bytes // 10))


def release(broker, receipt, now_ns=110):
    return broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                          owner_instance_id=receipt.request.owner_instance_id,
                          operation_id=receipt.request.operation_id, now_ns=now_ns, reason="done")


def test_concurrent_brokers_allow_one_cold_load_then_ready_work_can_overlap(tmp_path):
    broker, first, second = setup_broker(tmp_path)
    other = GlobalResourceBroker(broker.database_path, _budget())
    barrier = threading.Barrier(2)
    outcomes = []

    def acquire(owner, receipt):
        barrier.wait(timeout=3)
        try:
            outcomes.append((receipt, owner.acquire_model_load(receipt, now_ns=101)))
        except GlobalResourceLeaseRejected as error:
            outcomes.append((receipt, str(error)))

    threads = [threading.Thread(target=acquire, args=pair)
               for pair in ((broker, first), (other, second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    winners = [(receipt, value) for receipt, value in outcomes if not value.startswith("host_pressure_")]
    assert len(winners) == 1 and len(outcomes) == 2
    winner, token = winners[0]
    loser = second if winner == first else first
    # Reopening the broker does not forget the unconfirmed allocation.
    reopened = GlobalResourceBroker(broker.database_path, _budget())
    assert headroom(reopened, loser).startswith("host_pressure_loading")
    assert reopened.admit(loser.request, now_ns=102).receipt == loser
    reopened.release_model_load(winner, token)
    next_token = reopened.acquire_model_load(loser, now_ns=103)
    reopened.release_model_load(loser, next_token)
    assert headroom(reopened, first) is None
    assert headroom(reopened, second) is None
    assert reopened.snapshot()["active_count"] == 2


def test_stale_or_foreign_finish_cannot_release_a_new_phase(tmp_path):
    broker, first, second = setup_broker(tmp_path)
    token = broker.acquire_model_load(first, now_ns=101)
    with pytest.raises(GlobalResourceLeaseRejected):
        broker.release_model_load(second, token)
    with pytest.raises(GlobalResourceLeaseRejected):
        broker.release_model_load(replace(first, fencing_token=first.fencing_token + 9), token)
    broker.release_model_load(first, token)
    current = broker.acquire_model_load(first, now_ns=102)
    with pytest.raises(GlobalResourceLeaseRejected):
        broker.release_model_load(first, token)
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_loading"):
        broker.acquire_model_load(second, now_ns=103)
    broker.release_model_load(first, current)


def test_pressure_refusal_releases_only_the_phase_and_checks_outside_sqlite_lock(tmp_path):
    broker, first, second = setup_broker(tmp_path)
    calls = []

    def guard(request):
        with sqlite3.connect(broker.database_path, timeout=.05) as other:
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
        calls.append(request.request_id)
        return "host_pressure_ram: wait" if len(calls) == 1 else None

    broker.pressure_guard = guard
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_ram"):
        broker.acquire_model_load(first, now_ns=101)
    token = broker.acquire_model_load(second, now_ns=102)
    broker.release_model_load(second, token)
    assert calls == ["first", "second"]
    assert broker.snapshot()["active_count"] == 2


def test_load_blocks_new_heavy_work_but_not_control_cleanup_or_exact_replay(tmp_path):
    broker, first, _ = setup_broker(tmp_path)
    token = broker.acquire_model_load(first, now_ns=101)
    blocked = broker.admit(_request("gpu", resources=_vector(vram={"GPU-stable-a": 100})), now_ns=102)
    assert not blocked.admitted and blocked.reason.startswith("host_pressure_loading")
    assert broker.admit(_request("control"), now_ns=102).admitted
    assert broker.admit(_request("cleanup", admission_class="recovery"), now_ns=102).admitted
    assert broker.admit(first.request, now_ns=102).receipt == first
    broker.release_model_load(first, token)
    assert broker.admit(_request("gpu", resources=_vector(vram={"GPU-stable-a": 100})), now_ns=103).admitted


def test_pending_load_with_live_process_survives_expiry_until_confirmed_cleanup(tmp_path):
    import os
    from agent_rocko.process_identity import observe_process_identity
    broker, first, _ = setup_broker(tmp_path)
    pid = os.getpid()
    identity = observe_process_identity(pid, observed_at_ns=101)
    broker.bind_process(first, pid=pid, process_start_token=identity.process_start_token, now_ns=101)
    broker.acquire_model_load(first, now_ns=102)
    fresh = broker.admit(_request("fresh", submitted_at_ns=10**11+101, duration_ns=10**11), now_ns=10**11+101).receipt
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_loading"):
        broker.acquire_model_load(fresh, now_ns=10**11+102)
    assert broker.lease_view(first.lease_id).status == "cleanup_required"
    # No name-based kill or automatic phase release is attempted by the gate.
    assert identity.process_start_token == observe_process_identity(pid, observed_at_ns=202).process_start_token


def test_unbound_phase_survives_expiry_and_only_explicit_settlement_unblocks(tmp_path):
    broker, first, _ = setup_broker(tmp_path)
    token = broker.acquire_model_load(first, now_ns=101)
    with pytest.raises(GlobalResourceLeaseRejected, match="unresolved model load"):
        release(broker, first)
    fresh = broker.admit(_request("fresh", submitted_at_ns=10**11+101,
                                  duration_ns=10**11), now_ns=10**11+101).receipt
    assert broker.lease_view(first.lease_id).status == "cleanup_required"
    assert broker.integrity_check()["cleanup_required_count"] == 1
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_loading"):
        broker.acquire_model_load(fresh, now_ns=10**11+102)
    # In this fixture nothing was dispatched; the holder can prove and settle it.
    broker.release_model_load(first, token)
    assert broker.lease_view(first.lease_id).status == "expired"
    current = broker.acquire_model_load(fresh, now_ns=10**11+103)
    broker.release_model_load(fresh, current)


def test_schema_three_upgrades_without_rewriting_old_receipt(tmp_path):
    broker, first, _ = setup_broker(tmp_path)
    with sqlite3.connect(broker.database_path) as connection:
        connection.execute("DROP TABLE global_resource_model_load")
        connection.execute("PRAGMA user_version=3")
    upgraded = GlobalResourceBroker(broker.database_path, _budget())
    assert upgraded.admit(first.request, now_ns=101).receipt == first
    token = upgraded.acquire_model_load(first, now_ns=102)
    upgraded.release_model_load(first, token)
    with sqlite3.connect(broker.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 5


@pytest.mark.parametrize("times_out", [False, True])
def test_minimax_load_releases_only_on_confirmed_response(tmp_path, monkeypatch, times_out):
    now = time.time_ns()
    broker = GlobalResourceBroker(tmp_path / "resources.sqlite3", _budget())
    receipt = broker.admit(_request("minimax", submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    other = broker.admit(_request("other", submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    states = []

    def request(*_args, **_kwargs):
        assert headroom(broker, other).startswith("host_pressure_loading")
        if times_out:
            raise TimeoutError("load outcome unknown")
        return {"model_loaded": True}

    owner = SimpleNamespace(_check_start_allowed=lambda: None, _renew_resources=lambda: None,
                            _resource_lock=threading.RLock(), _resource_receipt=receipt,
                            resource_broker=broker, _transition=lambda state, **_: states.append(state),
                            _request=request)
    if times_out:
        with pytest.raises(TimeoutError):
            MiniMaxMusic3Supervisor.load(owner)
        assert states == ["loading", "degraded"]
        assert headroom(broker, other).startswith("host_pressure_loading")
    else:
        assert MiniMaxMusic3Supervisor.load(owner)["model_loaded"]
        assert states == ["loading", "loaded"]
        assert headroom(broker, other) is None


def test_minimax_deferral_never_dispatches_or_marks_healthy_worker_degraded(tmp_path):
    broker, first, second = setup_broker(tmp_path)
    broker.acquire_model_load(first, now_ns=101)
    owner = SimpleNamespace(_check_start_allowed=lambda: None, _renew_resources=lambda: None,
                            _resource_lock=threading.RLock(), _resource_receipt=second,
                            resource_broker=broker, _transition=lambda *_: pytest.fail("state changed"),
                            _request=lambda *_: pytest.fail("effect dispatched"))
    # Supply the fixture clock at the real engine boundary.
    from unittest.mock import patch
    with patch("agent_rocko.omni_runtime_supervisor.time.time_ns", return_value=102):
        with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_loading"):
            MiniMaxMusic3Supervisor.load(owner)


def test_standalone_minimax_without_product_broker_keeps_explicit_legacy_mode():
    states = []
    owner = SimpleNamespace(_check_start_allowed=lambda: None, _renew_resources=lambda: None,
                            _resource_lock=threading.RLock(), _resource_receipt=None,
                            resource_broker=None, _transition=lambda state: states.append(state),
                            _request=lambda *_args, **_kwargs: {"model_loaded": True})
    assert MiniMaxMusic3Supervisor.load(owner)["model_loaded"]
    assert states == ["loading", "loaded"]


def test_omni_unknown_load_outcome_keeps_gate_until_exact_worker_cleanup(tmp_path, monkeypatch):
    from tests.foundation.test_omni_private_worker import _manager, _configuration
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration()
    manager.start(configuration)
    worker = manager._require_worker(configuration.worker_id)
    now = time.time_ns()
    other = broker.admit(_request("other", submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    real_post = worker._client.post

    def unknown(path, *args, **kwargs):
        if path == "/load":
            assert headroom(broker, other).startswith("host_pressure_loading")
            raise TimeoutError("response lost after dispatch")
        return real_post(path, *args, **kwargs)

    monkeypatch.setattr(worker._client, "post", unknown)
    try:
        with pytest.raises(TimeoutError, match="response lost"):
            worker.load()
        assert lifecycle.get(configuration.worker_id).state == "degraded"
        reopened = GlobalResourceBroker(broker.database_path, broker.budget)
        assert headroom(reopened, other).startswith("host_pressure_loading")
    finally:
        manager.stop(configuration.worker_id)
    assert not containment.active()
    assert headroom(broker, other) is None
    release(broker, other, time.time_ns())


def test_inference_load_deferral_preserves_unavailable_contract_and_cleans_reservation(tmp_path, monkeypatch):
    from agent_rocko.inference_model_worker import InferenceModelWorkerSupervisor, InferenceModelWorkerUnavailable
    from tests.foundation.test_inference_model_worker import _configuration, _port, _runtime_and_model, _owners
    configuration = _configuration(_port())
    runtime, model = _runtime_and_model(tmp_path, configuration)
    instance, containment, lifecycle, broker = _owners(tmp_path)
    now = time.time_ns()
    blocker = broker.admit(_request("loader", submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    owner = InferenceModelWorkerSupervisor(
        configuration, runtime=runtime, model=model, cache_root=tmp_path / "cache",
        run_root=tmp_path / "run", log_root=tmp_path / "logs", containment=containment,
        worker_lifecycle=lifecycle, resource_broker=broker, resource_owner_instance_id=instance,
        startup_timeout_seconds=10, require_linux=False,
    )
    real_admit = owner._admit_resources

    def admit_then_other_load(snapshot, **kwargs):
        real_admit(snapshot, **kwargs)
        broker.acquire_model_load(blocker, now_ns=time.time_ns())

    monkeypatch.setattr(owner, "_admit_resources", admit_then_other_load)
    monkeypatch.setattr("agent_rocko.inference_model_worker.MAX_STARTUP_RESOURCE_WAIT_SECONDS", .05)
    # Platform discovery may invoke Windows `ver`; it is not the worker under
    # test and must not hit the no-worker-launch sentinel below.
    import platform
    selected_platform = platform.system()
    monkeypatch.setattr("agent_rocko.inference_model_contracts.platform.system", lambda: selected_platform)
    monkeypatch.setattr("agent_rocko.inference_model_worker.subprocess.Popen",
                        lambda *_args, **_kwargs: pytest.fail("launched under a pending load"))
    with pytest.raises(InferenceModelWorkerUnavailable, match="host_pressure_loading"):
        owner.start()
    assert not containment.active()
    assert broker.snapshot()["active_count"] == 1  # the other loader still owns its lease
    broker.release_model_load(blocker, broker.model_load_phase(blocker))
    release(broker, blocker, time.time_ns())


def test_effect_rechecks_lease_after_observer_releases_it(tmp_path):
    broker, first, _ = setup_broker(tmp_path)
    def observe(_):
        release(broker, first)
        return None
    broker.pressure_guard = observe
    with pytest.raises(GlobalResourceLeaseRejected, match="no longer active"):
        headroom(broker, first)


def test_slow_probe_cannot_dispatch_under_an_expired_lease(tmp_path, monkeypatch):
    broker, first, _ = setup_broker(tmp_path)
    clock = [0]
    monkeypatch.setattr("agent_rocko.global_resource_broker.time.monotonic_ns", lambda: clock[0])
    def observe(_):
        clock[0] += 10**11
        return None
    broker.pressure_guard = observe
    with pytest.raises(GlobalResourceLeaseRejected, match="no longer active"):
        broker.acquire_model_load(first, now_ns=101)
    assert broker.model_load_phase(first) is None  # acquisition never dispatched an effect


def test_minimax_transition_failure_returns_never_dispatched_phase(tmp_path):
    broker, first, second = setup_broker(tmp_path)
    def fail_transition(_):
        raise RuntimeError("local transition failed")
    owner = SimpleNamespace(_check_start_allowed=lambda: None, _renew_resources=lambda: None,
                            _resource_lock=threading.RLock(), _resource_receipt=first,
                            resource_broker=broker, _transition=fail_transition,
                            _request=lambda *_: pytest.fail("effect dispatched"))
    from unittest.mock import patch
    with patch("agent_rocko.omni_runtime_supervisor.time.time_ns", return_value=102):
        with pytest.raises(RuntimeError, match="local transition failed"):
            MiniMaxMusic3Supervisor.load(owner)
    assert broker.model_load_phase(first) is None
    assert headroom(broker, second) is None


def test_omni_transition_failure_returns_never_dispatched_phase(tmp_path, monkeypatch):
    from tests.foundation.test_omni_private_worker import _manager, _configuration
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration()
    manager.start(configuration)
    worker = manager._require_worker(configuration.worker_id)
    real_transition = worker._transition
    def transition(state, *args, **kwargs):
        if state == "loading":
            raise RuntimeError("local transition failed")
        return real_transition(state, *args, **kwargs)
    monkeypatch.setattr(worker, "_transition", transition)
    try:
        with pytest.raises(RuntimeError, match="local transition failed"):
            manager.load(configuration.worker_id)
        assert lifecycle.get(configuration.worker_id).state == "ready"
        assert broker.model_load_phase(worker._resource_receipt) is None
    finally:
        manager.stop(configuration.worker_id)
    assert not containment.active()


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_omni_failed_load_retires_exact_owner_or_keeps_recoverable_handle(tmp_path, monkeypatch, cleanup_fails):
    from tests.foundation.test_omni_private_worker import _manager, _configuration
    from agent_rocko.omni_private_worker import OmniPrivateWorkerConflict
    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration()
    manager.start(configuration)
    worker = manager._require_worker(configuration.worker_id)
    receipt = worker._resource_receipt
    real_post, real_stop = worker._client.post, worker.stop
    def failed_load(path, *args, **kwargs):
        if path == "/load":
            raise TimeoutError("lost load response")
        return real_post(path, *args, **kwargs)
    def stop_failed(**kwargs):
        raise RuntimeError("surviving worker")
    monkeypatch.setattr(worker._client, "post", failed_load)
    if cleanup_fails:
        monkeypatch.setattr(worker, "stop", stop_failed)
    try:
        if cleanup_fails:
            with pytest.raises(OmniPrivateWorkerConflict, match="lost load response.*cleanup is incomplete") as error:
                manager.load(configuration.worker_id)
            assert isinstance(error.value.__cause__, TimeoutError)
            assert manager._require_worker(configuration.worker_id) is worker
            assert broker.model_load_phase(receipt) is not None
            assert lifecycle.get(configuration.worker_id).state == "degraded"
            monkeypatch.setattr(worker, "stop", real_stop)
            manager.stop(configuration.worker_id)
        else:
            with pytest.raises(TimeoutError, match="lost load response"):
                manager.load(configuration.worker_id)
            assert configuration.worker_id not in manager._workers
        assert broker.model_load_phase(receipt) is None
        assert not containment.active()
        manager.start(configuration)
        replacement = manager._require_worker(configuration.worker_id)
        assert replacement is not worker
        assert manager.load(configuration.worker_id)["loaded"]
    finally:
        monkeypatch.setattr(worker, "stop", real_stop)
        manager.stop(configuration.worker_id)
