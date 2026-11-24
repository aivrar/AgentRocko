"""Fresh cold admission retries only refusals proven to precede allocation."""
from types import SimpleNamespace
import time

import pytest

import agent_rocko.omni_private_worker as module
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from tests.foundation.test_omni_cold_memory import prepared, configuration


def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(
        monotonic=lambda: now[0], monotonic_ns=lambda: int(now[0] * 1e9),
        time_ns=time.time_ns, sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)))
    return now


def ready(tmp_path, monkeypatch):
    manager, _, _, broker = prepared(tmp_path)
    worker = manager._supervisor(configuration())
    state = SimpleNamespace(state="ready", generation=1)
    worker._worker_snapshot = state
    request = worker._resource_request()
    receipt = broker.admit(request, now_ns=request.submitted_at_ns).receipt
    worker._resource_receipt = receipt
    monkeypatch.setattr(worker, "_renew_resources", lambda: None)
    monkeypatch.setattr(worker.worker_lifecycle, "get", lambda *args: state)
    monkeypatch.setattr(worker, "_transition", lambda value: setattr(state, "state", value))
    monkeypatch.setattr(worker, "_degrade", lambda *args: setattr(state, "state", "degraded"))
    posts = []
    monkeypatch.setattr(worker._client, "post", lambda *args, **kw: posts.append(args) or {})
    return worker, broker, receipt, state, posts


def test_transient_pressure_uses_fresh_guard_original_owner_and_one_dispatch(tmp_path, monkeypatch):
    now = clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    checks = []
    def guard(request):
        checks.append(request)
        return "host_pressure_cpu: busy" if len(checks) < 3 else None
    broker.pressure_guard = guard
    assert worker.load()["loaded"] is True
    assert len(checks) == 3 and len(posts) == 1
    assert all(row == checks[0] for row in checks)
    assert checks[0].requested.ram_bytes == worker._cold_ram_bytes
    assert broker.lease_view(receipt.lease_id).receipt == receipt
    assert broker.model_load_phase(receipt) is None
    assert state.state == "loaded" and 100 < now[0] < 115


def test_persistent_pressure_stops_at_budget_with_last_refusal_no_dispatch(tmp_path, monkeypatch):
    now = clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    observations = []
    def guard(request):
        observations.append(now[0])
        return "host_pressure_unknown: original diagnostic"
    broker.pressure_guard = guard
    with pytest.raises(module.OmniPrivateWorkerUnavailable, match="original diagnostic"):
        worker.load()
    assert now[0] < 115 and all(t < 115 for t in observations)
    assert len(observations) == 4 and not posts
    assert state.state == "ready" and broker.model_load_phase(receipt) is None


@pytest.mark.parametrize("when", ["before", "waiting", "after_grant", "deadline"])
def test_cancel_or_deadline_never_dispatches_and_releases_only_its_phase(tmp_path, monkeypatch, when):
    now = clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    cancelled = [when == "before"]
    guards = []
    def guard(request):
        guards.append(request)
        if when != "deadline":
            cancelled[0] = True
        return None if when == "after_grant" else "host_pressure_cpu: busy"
    broker.pressure_guard = guard
    deadline = int(100.2e9) if when == "deadline" else None
    with pytest.raises(module.OmniPrivateWorkerCancelledBeforeEffect):
        worker.load(cancelled=lambda: cancelled[0], deadline_monotonic_ns=deadline)
    assert not posts and state.state == "ready"
    assert bool(guards) == (when != "before")
    assert broker.model_load_phase(receipt) is None
    assert broker.lease_view(receipt.lease_id).receipt == receipt
    assert now[0] < 101


def test_nonpressure_ownership_error_is_not_retried(tmp_path, monkeypatch):
    clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    attempts = []
    def reject(*args, **kwargs):
        attempts.append(args)
        raise GlobalResourceLeaseRejected("lease ownership changed")
    monkeypatch.setattr(broker, "acquire_model_load", reject)
    with pytest.raises(module.OmniPrivateWorkerUnavailable, match="ownership changed"):
        worker.load()
    assert len(attempts) == 1 and not posts


def test_generation_change_during_wait_is_refused(tmp_path, monkeypatch):
    clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    def guard(request):
        monkeypatch.setattr(worker.worker_lifecycle, "get", lambda *args: SimpleNamespace(state="ready", generation=2))
        return "host_pressure_cpu: busy"
    broker.pressure_guard = guard
    with pytest.raises(module.OmniPrivateWorkerConflict, match="worker changed"):
        worker.load()
    assert not posts and broker.model_load_phase(receipt) is None


def test_post_dispatch_timeout_is_never_retried_and_retains_cleanup_phase(tmp_path, monkeypatch):
    clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    def timeout(*args, **kwargs):
        posts.append(args)
        raise TimeoutError("native outcome unknown")
    monkeypatch.setattr(worker._client, "post", timeout)
    with pytest.raises(TimeoutError, match="native outcome unknown"):
        worker.load()
    assert len(posts) == 1 and state.state == "degraded"
    assert broker.model_load_phase(receipt) is not None


def test_management_forwards_actual_request_controls(tmp_path, monkeypatch):
    from dataclasses import replace
    from agent_rocko.omni_application_services import build_omni_management_application_service_binding
    from tests.foundation.test_omni_engine_catalog import _GenericManager, _context, _installed_core_state
    manager = _GenericManager()
    context = replace(_context(), deadline_monotonic_ns=time.monotonic_ns() + 10**9)
    calls = []
    def load(worker_id, request, **kwargs):
        calls.append(kwargs)
        return {"worker_id": worker_id, "loaded": True}
    monkeypatch.setattr(manager, "load", load)
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, component_state=_installed_core_state(tmp_path))
    binding.handler(context, {"action": "worker_load", "worker_id": "exact-worker",
        "request": {}, "confirmation": "load:exact-worker"})
    assert calls == [{"cancelled": context.cancelled, "deadline_monotonic_ns": context.deadline_monotonic_ns}]


@pytest.mark.parametrize("kind", ["cancel", "deadline", "rollback_failure"])
def test_controls_changed_inside_loading_transition_never_dispatch(tmp_path, monkeypatch, kind):
    now = clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    cancelled = [False]
    def transition(value):
        if value == "ready" and kind == "rollback_failure":
            raise RuntimeError("fixture state reconciliation failed")
        state.state = value
        if value == "loading":
            cancelled[0] = kind != "deadline"
            now[0] = 101.0
    monkeypatch.setattr(worker, "_transition", transition)
    with pytest.raises(RuntimeError if kind == "rollback_failure" else module.OmniPrivateWorkerCancelledBeforeEffect):
        worker.load(cancelled=lambda: cancelled[0], deadline_monotonic_ns=int(100.5e9))
    assert not posts
    assert state.state == ("loading" if kind == "rollback_failure" else "ready")
    assert (broker.model_load_phase(receipt) is not None) == (kind == "rollback_failure")
    assert broker.lease_view(receipt.lease_id).receipt == receipt


def test_fresh_capacity_refusal_is_not_retried_and_releases_phase(tmp_path, monkeypatch):
    from agent_rocko.host_resource_pressure import HostResourcePressureGuard
    now = clock(monkeypatch)
    worker, broker, receipt, state, posts = ready(tmp_path, monkeypatch)
    observations = []
    def observe():
        observations.append(now[0])
        return {"cpu_busy_fraction": 0.1, "ram_headroom_bytes": 1024**3,
                "collection_started_monotonic": module.time.monotonic(),
                "domains": [{"domain": "fixture", "ram_total_bytes": 2*1024**3,
                             "margin_bytes": 512*1024**2}]}
    # Match the pressure clock without sleeping or invoking any host observer.
    import agent_rocko.host_resource_pressure as pressure
    monkeypatch.setattr(pressure, "time", module.time)
    broker.pressure_guard = HostResourcePressureGuard(host_observer=observe)
    with pytest.raises(module.OmniPrivateWorkerUnavailable, match="host_capacity_exceeded"):
        worker.load()
    assert len(observations) == 1 and not posts and state.state == "ready"
    assert broker.model_load_phase(receipt) is None
