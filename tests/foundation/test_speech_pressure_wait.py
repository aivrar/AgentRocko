"""Speech launch waits for transient pressure without starting or leaking a child."""

import asyncio
import sqlite3
import threading
from types import SimpleNamespace
import sys

import pytest
from agent_rocko import speech_worker_resources as speech
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from tests.foundation.test_speech_worker_resources import system as system
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


def test_transient_counter_failure_retries_the_same_request_before_launch(system):
    requests = []

    def pressure(request):
        requests.append(request)
        return (
            "host_pressure_unknown: sample unavailable" if len(requests) == 1 else None
        )

    system.broker.pressure_guard = pressure
    launch = speech.SpeechWorkerLaunch.prepare("kokoro-" + "d" * 32, "cpu")
    assert len(requests) == 2 and requests[0] == requests[1]
    assert len(system.broker.active_leases()) == 2
    launch.not_spawned()
    assert len(system.broker.active_leases()) == 1


@pytest.mark.parametrize("wait_seconds", [0, 1])
def test_busy_admission_preserves_request_identity_and_never_double_allocates(system, monkeypatch, wait_seconds):
    request = speech._request("kokoro-" + "d" * 32,
        speech._vector(ram=0, gpu=None, vram=0, base=True), base=True)
    original = system.broker.admit
    calls = []
    busy = sqlite3.OperationalError("database is locked")
    busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
    def admit(selected, **kwargs):
        calls.append(selected)
        if len(calls) == 1:
            raise busy
        return original(selected, **kwargs)
    monkeypatch.setattr(system.broker, "admit", admit)
    if wait_seconds == 0:
        with pytest.raises(GlobalResourceLeaseRejected, match="broker_busy"):
            speech._admit(system.broker, request)
        assert len(calls) == 1 and len(system.broker.active_leases()) == 1
    else:
        receipt = speech._admit(system.broker, request, wait_seconds=wait_seconds)
        assert len(calls) == 2 and calls[0] is calls[1] is request
        assert receipt.request == request and len(system.broker.active_leases()) == 2


@pytest.mark.parametrize("case", ["timeout", "cancelled", "permanent"])
def test_wait_is_bounded_and_never_swallows_permanent_admission_errors(
    system, monkeypatch, case
):
    calls = []
    cancelled = threading.Event()
    now = [0.0]
    monkeypatch.setattr(speech.time, "monotonic", lambda: now[0])

    def wait(seconds):
        now[0] += seconds
        if case == "cancelled":
            cancelled.set()

    monkeypatch.setattr(cancelled, "wait", wait)

    def admit(request, **kwargs):
        calls.append(request)
        return SimpleNamespace(
            admitted=False,
            receipt=None,
            reason="host_pressure_cpu: busy"
            if case != "permanent"
            else "capacity_exceeded",
        )

    monkeypatch.setattr(system.broker, "admit", admit)
    with pytest.raises(GlobalResourceLeaseRejected):
        speech._admit(
            system.broker,
            system.owner.base.request,
            wait_seconds=1,
            cancelled=cancelled,
        )
    assert len(calls) == (4 if case == "timeout" else 1)
    assert now[0] <= 1


def test_cancellation_after_late_admission_releases_ticket_and_never_spawns(
    manager_env, monkeypatch
):
    manager, processes = manager_env
    module = sys.modules["worker_manager"]
    entered = threading.Event()
    released = []

    def prepare(worker_id, device, *, cancelled, **_launch_options):
        entered.set()
        assert cancelled.wait(3)
        return SimpleNamespace(not_spawned=lambda: released.append(worker_id))

    monkeypatch.setattr(module.SpeechWorkerLaunch, "prepare", prepare)
    ports = set(manager.registry._port_pool)

    async def run():
        task = asyncio.create_task(manager._spawn_worker_unlocked("kokoro", "cpu"))
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert len(released) == 1 and not processes
    assert manager.registry._port_pool == ports and not manager.registry.all_workers()
