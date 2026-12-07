"""Only compatible callers already waiting on one observation may share it."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from agent_rocko import host_resource_pressure as pressure
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from .test_global_resource_broker import _broker, _request, _vector
from .test_host_pressure_admission import heavy_request, sample


def _observed_guard():
    started, finish = threading.Event(), threading.Event()
    observations = []

    def observe():
        observations.append(1)
        started.set()
        assert finish.wait(5)
        return sample()

    guard = pressure.HostResourcePressureGuard(
        host_observer=observe,
        gpu_observer=lambda: pytest.fail("resident check queried GPUs"),
    )
    return guard, started, finish, observations


def _joined_callback(joined, stop=lambda: False):
    calls = []

    def check():
        calls.append(1)
        if len(calls) >= 2:
            joined.set()
        return stop()

    return check


def test_concurrent_residents_share_active_sample_but_later_call_is_fresh(monkeypatch):
    # Wave 5: other checks now queue boundedly for the sampling lock; keep that
    # wait short here so the "never borrows this verdict" refusals stay prompt.
    monkeypatch.setattr(pressure, "_SAMPLING_WAIT_SECONDS", 0.05)
    guard, started, finish, observations = _observed_guard()
    joined = threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(guard.for_effect, heavy_request())
        assert started.wait(2)
        follower = pool.submit(
            guard.for_effect_interruptible,
            heavy_request(vram={"GPU-a": 999}),
            interrupted=_joined_callback(joined),
        )
        try:
            assert joined.wait(2)
            assert len(observations) == 1
            # Cold allocation and another guard do not borrow this verdict.
            assert "sampling" in guard(heavy_request())
            assert "sampling" in guard.for_effect(
                heavy_request(), additional_allocation=True
            )
            other = pressure.HostResourcePressureGuard(
                host_observer=lambda: pytest.fail("second sampler")
            )
            assert "sampling" in other.for_effect(heavy_request())
        finally:
            finish.set()
        assert leader.result(timeout=2) is None
        assert follower.result(timeout=2) is None
    assert guard.for_effect(heavy_request()) is None
    assert len(observations) == 2 and guard._resident_observation is None


def test_follower_cancel_does_not_cancel_observer_or_other_caller():
    guard, started, finish, observations = _observed_guard()
    joined, cancel = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(guard.for_effect, heavy_request())
        assert started.wait(2)
        follower = pool.submit(
            guard.for_effect_interruptible,
            heavy_request(),
            interrupted=_joined_callback(joined, cancel.is_set),
        )
        try:
            assert joined.wait(2)
            cancel.set()
            assert "interrupted" in follower.result(timeout=1)
            assert not leader.done() and len(observations) == 1
        finally:
            finish.set()
        assert leader.result(timeout=2) is None
    assert guard._resident_observation is None


def test_follower_bound_and_observer_change_cannot_join(monkeypatch):
    guard, started, finish, observations = _observed_guard()
    joined = threading.Event()
    monkeypatch.setattr(pressure, "_MAX_RESIDENT_OBSERVATION_FOLLOWERS", 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(guard.for_effect, heavy_request())
        assert started.wait(2)
        follower = pool.submit(
            guard.for_effect_interruptible,
            heavy_request(),
            interrupted=_joined_callback(joined),
        )
        try:
            assert joined.wait(2)
            assert "cohort is unavailable" in guard.for_effect(heavy_request())
            old = guard.host_observer
            guard.host_observer = lambda: pytest.fail("new observer used inside cohort")
            assert "cohort is unavailable" in guard.for_effect(heavy_request())
            guard.host_observer = old
        finally:
            finish.set()
        assert leader.result(timeout=2) is None and follower.result(timeout=2) is None
    assert observations == [1]


@pytest.mark.parametrize("failure", ["stale", "unknown"])
def test_joined_observation_never_turns_stale_or_missing_facts_into_health(failure):
    started, finish, joined = threading.Event(), threading.Event(), threading.Event()

    def observe():
        started.set()
        assert finish.wait(5)
        if failure == "unknown":
            raise OSError("counter missing")
        return {**sample(), "collection_started_monotonic": time.monotonic() - 4}

    guard = pressure.HostResourcePressureGuard(host_observer=observe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(guard.for_effect, heavy_request())
        assert started.wait(2)
        follower = pool.submit(
            guard.for_effect_interruptible,
            heavy_request(),
            interrupted=_joined_callback(joined),
        )
        try:
            assert joined.wait(2)
        finally:
            finish.set()
        assert "unknown" in leader.result(timeout=2)
        assert "unknown" in follower.result(timeout=2)


def test_shared_observation_still_checks_each_exact_lease_after_sample(tmp_path):
    broker = _broker(tmp_path)
    requests = [
        _request(str(i), submitted_at_ns=time.time_ns(), duration_ns=60 * 10**9)
        for i in range(2)
    ]
    leases = [broker.admit(v, now_ns=v.submitted_at_ns).receipt for v in requests]
    assert all(leases)
    guard, started, finish, observations = _observed_guard()
    broker.pressure_guard = guard
    joined = threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(broker.effect_headroom, leases[0])
        assert started.wait(2)
        follower = pool.submit(
            broker.effect_headroom, leases[1], interrupted=_joined_callback(joined)
        )
        try:
            assert joined.wait(2)
            lease = leases[1]
            broker.release(
                lease_id=lease.lease_id,
                fencing_token=lease.fencing_token,
                owner_instance_id=lease.request.owner_instance_id,
                operation_id=lease.request.operation_id,
                now_ns=time.time_ns(),
                reason="revoked while observing",
            )
        finally:
            finish.set()
        assert leader.result(timeout=2) is None
        with pytest.raises(GlobalResourceLeaseRejected):
            follower.result(timeout=2)
    assert observations == [1]


def test_new_cold_load_during_observation_defers_resident_dispatch(tmp_path):
    broker = _broker(tmp_path)
    now = time.time_ns()
    # Above the size that competes with a model load (2% of the budget's memory), or the fence doesn't apply.
    requests = [
        _request(str(i), submitted_at_ns=now, duration_ns=60 * 10**9,
                 resources=_vector(cpu=100, ram=300, processes=1)) for i in range(2)
    ]
    leases = [broker.admit(v, now_ns=now).receipt for v in requests]
    assert all(leases)

    def observe():
        # The separate load starts after the resident's pre-observation fence.
        guard = broker.pressure_guard
        broker.pressure_guard = None
        try:
            broker.acquire_model_load(leases[1], now_ns=time.time_ns())
        finally:
            broker.pressure_guard = guard
        return sample()

    broker.pressure_guard = pressure.HostResourcePressureGuard(host_observer=observe)
    assert "host_pressure_loading" in broker.effect_headroom(leases[0])


def test_allocation_sized_requests_and_interactive_work_do_not_join():
    seen = []
    guard = pressure.HostResourcePressureGuard(
        host_observer=lambda: seen.append(1) or sample(ram=100)
    )
    request = heavy_request()
    assert guard.for_effect(request) is None  # no new resident allocation
    assert "host_pressure_ram" in guard.for_effect(request, additional_allocation=True)
    interactive = replace(
        request, admission_class=type(request.admission_class)("interactive")
    )
    assert guard.for_effect(interactive) is None and len(seen) == 2


def test_fleet_worker_and_broker_forward_cancellation_to_joined_observer(
    tmp_path, monkeypatch
):
    from agent_rocko.model_provider import (
        ModelExecutionCancelled,
        ModelMessage,
        ModelRequest,
    )
    from .test_inference_effect_pressure import _invoke, _loaded

    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    guard, started, finish, observations = _observed_guard()
    broker.pressure_guard = guard
    joined, cancel = threading.Event(), threading.Event()
    original = guard.for_effect_interruptible

    def check(request, *, additional_allocation, interrupted):
        assert interrupted is not None  # real fleet -> supervisor -> broker seam
        return original(
            request,
            additional_allocation=additional_allocation,
            interrupted=_joined_callback(joined, interrupted),
        )

    monkeypatch.setattr(guard, "for_effect_interruptible", check)
    second = ModelRequest("second", (ModelMessage("user", "respond"),), stream=False)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(_invoke, manager, config, request)
        assert started.wait(2)
        follower = pool.submit(_invoke, manager, config, second, cancellation=cancel)
        try:
            assert joined.wait(2)
            cancel.set()
            with pytest.raises(ModelExecutionCancelled):
                follower.result(timeout=1)
            assert (
                calls == []
                and manager._active_invocations_by_instance[config.instance_id] == 1
            )
        finally:
            finish.set()
        assert not leader.result(timeout=2).replayed
    assert calls == [request] and observations == [1]
    assert not manager._pending_inference_admissions
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0


def test_resident_followers_wait_for_preparation_then_share_only_the_fresh_sample(monkeypatch):
    from types import SimpleNamespace
    clock=[100.0]
    entered,finish,joined=threading.Event(),threading.Event(),threading.Event()
    seen=[]
    monkeypatch.setattr(pressure,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(pressure,'_REFUSAL_HOLD',None)
    def prepare():
        entered.set()
        assert finish.wait(2)
    def observe():
        seen.append(1)
        return sample()
    guard=pressure.HostResourcePressureGuard(host_observer=observe,host_preparer=prepare)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader=pool.submit(guard.for_effect,heavy_request())
        assert entered.wait(1)
        clock[0]+=3.5  # Cold setup elapsed, no measurements exist yet.
        follower=pool.submit(guard.for_effect_interruptible,heavy_request(),interrupted=_joined_callback(joined))
        try:
            assert joined.wait(1) and not follower.done()
            assert guard._resident_observation.started is None
        finally:
            finish.set()
        assert leader.result(timeout=1) is None and follower.result(timeout=1) is None
    assert seen == [1] and guard._resident_observation is None
