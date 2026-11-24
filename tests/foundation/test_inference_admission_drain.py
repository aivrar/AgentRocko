"""Unload may abandon pre-dispatch waits, never a running model call."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.inference_model_fleet import (
    InferenceModelFleetBusy,
    InferenceModelFleetError,
)
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_route_execution import _fleet_unavailable
from agent_rocko.provider_failure_receipts import (
    capture_provider_failure,
    restore_provider_failure,
)
from .test_inference_effect_pressure import (
    Clock,
    Pressure,
    _empty,
    _invoke,
    _loaded,
    fleet_module,
)
from .test_inference_model_fleet import _model_result


def _release_fixture(manager, config, supervisor, record, monkeypatch):
    manager._save_record(record)
    stops = []
    monkeypatch.setattr(supervisor, "stop", lambda: stops.append("exact-stop"))
    monkeypatch.setattr(manager, "_remove_artifact_reference", lambda _: None)
    return stops


def _release(manager, config):
    return manager.release(
        config.instance_id,
        idempotency_key="drain-release",
        operation_id="drain-release",
        confirmed=True,
    )


def test_release_drains_slow_observer_without_dispatch_and_blocks_new_admission(
    tmp_path, monkeypatch
):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    stops = _release_fixture(manager, config, supervisor, record, monkeypatch)
    entered, observed, finish = threading.Event(), threading.Event(), threading.Event()
    pressure = Pressure()

    def observe(request, *, additional_allocation):
        observed.set()
        assert finish.wait(5)
        return None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    # Observe the real release method entering its drain, without changing its behavior.
    original = manager._release_admission_drain
    from contextlib import contextmanager

    @contextmanager
    def drain(instance, **options):
        # This signal is set from the existing pre-dispatch waiter after release
        # has signalled it, so the test does not depend on scheduling sleeps.
        with original(instance, **options) as owner:
            entered.set()
            yield owner

    monkeypatch.setattr(manager, "_release_admission_drain", drain)
    with ThreadPoolExecutor(max_workers=2) as pool:
        invocation = pool.submit(_invoke, manager, config, request)
        assert observed.wait(2)
        release = pool.submit(_release, manager, config)
        try:
            # Wait for the real per-request event, without holding any app lock.
            with manager._lock:
                pending = next(
                    iter(
                        manager._pending_inference_admissions[
                            (config.instance_id, record["worker_generation"])
                        ]
                    )
                )
            assert pending.wait(2)
            newer = ModelRequest(
                "new-during-drain", (ModelMessage("user", "respond"),), stream=False
            )
            with pytest.raises(InferenceModelFleetBusy, match="release"):
                _invoke(manager, config, newer)
            assert stops == [] and calls == []
        finally:
            finish.set()
        with pytest.raises(InferenceModelFleetBusy, match="has not started.*release"):
            invocation.result(timeout=3)
        assert release.result(timeout=3)["action"] == "release"
    assert entered.is_set() and stops == ["exact-stop"] and calls == []
    assert manager._get_record(config.instance_id)["state"] == "stopped"
    assert (
        not manager._pending_inference_admissions and not manager._releasing_admissions
    )
    with manager._connection() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM inference_model_invocations"
            ).fetchone()[0]
            == 0
        )
    assert (
        _release(manager, config)["action"] == "release"
    )  # command replay, no second stop
    assert stops == ["exact-stop"]


def test_actual_invocation_is_not_cancelled_and_failed_release_leaves_route_usable(
    tmp_path, monkeypatch
):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    stops = _release_fixture(manager, config, supervisor, record, monkeypatch)
    pressure = Pressure()
    pressure.reason = None
    broker.pressure_guard = pressure
    executing, finish = threading.Event(), threading.Event()

    class Adapter:
        def __init__(self, *args, **kwargs):
            pass

        def execute(self, request, **kwargs):
            calls.append(request)
            executing.set()
            assert finish.wait(5)
            return _model_result(request)

    monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", Adapter)
    with ThreadPoolExecutor(max_workers=1) as pool:
        invocation = pool.submit(_invoke, manager, config, request)
        assert executing.wait(2)
        try:
            with pytest.raises(InferenceModelFleetBusy, match="active invocations"):
                _release(manager, config)
            assert (
                stops == []
                and manager._get_record(config.instance_id)["state"] == "ready"
            )
            assert not manager._releasing_admissions
        finally:
            finish.set()
        assert not invocation.result(timeout=3).replayed
    assert _invoke(manager, config, request).replayed
    assert _release(manager, config)["action"] == "release"
    assert stops == ["exact-stop"] and calls == [request]


def _database_error(code):
    e = sqlite3.OperationalError("private database detail")
    if code is not None:
        e.sqlite_errorcode = code
    return e


@pytest.mark.parametrize(
    "code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY | (2 << 8)]
)
def test_busy_ownership_observation_retries_without_claim_or_model_retry(
    tmp_path, monkeypatch, code
):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    pressure = Pressure()
    pressure.reason = None
    broker.pressure_guard = pressure
    monkeypatch.setattr(fleet_module, "time", Clock())
    real = broker.lease_view
    seen = []

    def lease(*args, **kwargs):
        seen.append(1)
        if len(seen) == 2:
            raise _database_error(code)  # post-observation ownership read
        return real(*args, **kwargs)

    monkeypatch.setattr(broker, "lease_view", lease)
    assert not _invoke(manager, config, request).replayed
    assert len(seen) == 4 and calls == [request]
    assert manager._active_invocations_by_instance.get(config.instance_id, 0) == 0


@pytest.mark.parametrize("code", [sqlite3.SQLITE_IOERR, None])
def test_nontransient_ownership_error_never_retries(tmp_path, monkeypatch, code):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    broker.pressure_guard = Pressure()
    fail = _database_error(code)
    seen = []

    def lease(*args, **kwargs):
        seen.append(1)
        raise fail

    monkeypatch.setattr(broker, "lease_view", lease)
    with pytest.raises(InferenceModelFleetError) as error:
        _invoke(manager, config, request)
    assert error.value.__cause__ is fail
    assert seen == [1] and calls == []
    _empty(manager, config)


def test_persistent_busy_preserves_cause_and_same_request_can_later_start(
    tmp_path, monkeypatch
):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    pressure = Pressure()
    pressure.reason = None
    broker.pressure_guard = pressure
    fail = _database_error(sqlite3.SQLITE_BUSY)
    real = broker.lease_view

    def lease(*args, **kwargs):
        raise fail

    monkeypatch.setattr(broker, "lease_view", lease)
    monkeypatch.setattr(fleet_module, "LOCAL_MODEL_RESOURCE_WAIT_SECONDS", 0)
    with pytest.raises(InferenceModelFleetBusy, match="ownership check.*busy") as error:
        _invoke(manager, config, request)
    assert error.value.__cause__ is fail
    assert calls == []
    _empty(manager, config)
    converted = _fleet_unavailable(error.value)
    assert converted.code == "capacity_exhausted" and "ownership check" in str(
        converted
    )
    assert "private database" not in str(converted)
    assert (
        restore_provider_failure(capture_provider_failure(converted)).code
        == "capacity_exhausted"
    )
    monkeypatch.setattr(broker, "lease_view", real)
    monkeypatch.setattr(fleet_module, "LOCAL_MODEL_RESOURCE_WAIT_SECONDS", 30)
    assert not _invoke(manager, config, request).replayed and calls == [request]


def test_slow_observer_outlives_drain_budget_but_cannot_dispatch_after_release_returns(
    tmp_path, monkeypatch
):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    stops = _release_fixture(manager, config, supervisor, record, monkeypatch)
    observed, finish = threading.Event(), threading.Event()
    pressure = Pressure()

    def observe(request, *, additional_allocation):
        observed.set()
        assert finish.wait(5)
        return None

    pressure.for_effect = observe
    broker.pressure_guard = pressure
    monkeypatch.setattr(fleet_module, "LOCAL_MODEL_ADMISSION_DRAIN_SECONDS", 0)
    with ThreadPoolExecutor(max_workers=1) as pool:
        invocation = pool.submit(_invoke, manager, config, request)
        assert observed.wait(2)
        try:
            with pytest.raises(InferenceModelFleetBusy, match="bounded pre-dispatch"):
                _release(manager, config)
            assert stops == [] and not manager._releasing_admissions
        finally:
            finish.set()
        with pytest.raises(InferenceModelFleetBusy, match="confirmed model release"):
            invocation.result(timeout=3)
    assert calls == []
    _empty(manager, config)
    # A failed release has no durable new route state or remaining admission
    # barrier. Exact retry in a later generation gets a fresh per-request event.
    record["worker_generation"] += 1
    manager._save_record(record)
    assert not _invoke(manager, config, request).replayed
    assert calls == [request] and not manager._pending_inference_admissions


def test_busy_wait_cancellation_returns_slot_without_retry(tmp_path, monkeypatch):
    manager, config, broker, supervisor, record, request, calls = _loaded(
        tmp_path, monkeypatch
    )
    broker.pressure_guard = Pressure()
    cancelled = threading.Event()
    seen = []
    monkeypatch.setattr(fleet_module, "time", Clock(cancelled.set))

    def lease(*args, **kwargs):
        seen.append(1)
        raise _database_error(sqlite3.SQLITE_LOCKED)

    monkeypatch.setattr(broker, "lease_view", lease)
    from agent_rocko.model_provider import ModelExecutionCancelled

    with pytest.raises(ModelExecutionCancelled):
        _invoke(manager, config, request, cancellation=cancelled)
    assert seen == [1] and calls == []
    _empty(manager, config)
