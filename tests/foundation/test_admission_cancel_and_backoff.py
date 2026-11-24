"""Admission avoids known blockers and retains late tickets through cancellation."""

import asyncio
import sqlite3
import sys
import threading
from types import SimpleNamespace

import pytest
from agent_rocko import speech_worker_resources as speech
from agent_rocko.global_resource_broker import (
    GlobalResourceBroker,
    GlobalResourceLeaseRejected,
)
from tests.foundation.test_global_resource_broker import _budget, _request, _vector
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize("cancels", [1, 2, 3])
def test_repeated_cancel_keeps_the_late_admission_cleanup_owner(
    manager_env, monkeypatch, cancels
):
    manager, processes = manager_env
    entered, release_admission, cancel_seen = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    releases = []

    def prepare(worker_id, device, *, cancelled, **_launch_options):
        entered.set()
        assert cancelled.wait(3)
        cancel_seen.set()
        assert release_admission.wait(3)
        return SimpleNamespace(not_spawned=lambda: releases.append(worker_id))

    monkeypatch.setattr(
        sys.modules["worker_manager"].SpeechWorkerLaunch, "prepare", prepare
    )
    ports = set(manager.registry._port_pool)

    async def run():
        task = asyncio.create_task(manager._spawn_worker_unlocked("kokoro", "cpu"))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            task.cancel("first cancellation")
            assert await asyncio.to_thread(cancel_seen.wait, 3)
            for _ in range(cancels - 1):
                task.cancel("repeated cancellation")
                await asyncio.sleep(0)
                assert not task.done(), "late ticket cleanup must still have an owner"
        finally:
            release_admission.set()
        with pytest.raises(asyncio.CancelledError, match="first cancellation"):
            await task

    asyncio.run(run())
    assert len(releases) == 1 and not processes
    assert (
        set(manager.registry._port_pool) == ports and not manager.registry.all_workers()
    )


def test_pending_load_skips_probe_but_preserves_replay_cleanup_and_fresh_admission(
    tmp_path,
):
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", _budget())
    owner = broker.admit(_request("owner", duration_ns=10**11), now_ns=100).receipt
    token = broker.acquire_model_load(owner, now_ns=101)
    calls = []

    def probe(request):
        with sqlite3.connect(broker.database_path, timeout=0.05) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ROLLBACK")
        calls.append(request.request_id)

    broker.pressure_guard = probe
    request = _request("waiting", resources=_vector(vram={"GPU-stable-a": 100}))
    for _ in range(3):
        assert broker.admit(request, now_ns=102).reason.startswith(
            "host_pressure_loading"
        )
    assert broker.admit(owner.request, now_ns=102).receipt == owner
    assert broker.admit(
        _request("cleanup", admission_class="recovery"), now_ns=102
    ).admitted
    assert calls == []
    broker.release_model_load(owner, token)
    assert broker.admit(request, now_ns=103).admitted
    assert calls == ["waiting"]


def test_load_beginning_during_probe_still_blocks_at_the_transaction(tmp_path):
    broker = GlobalResourceBroker(tmp_path / "race.sqlite3", _budget())
    owner = broker.admit(_request("owner", duration_ns=10**11), now_ns=100).receipt
    other = GlobalResourceBroker(broker.database_path, _budget())

    def probe(request):
        other.acquire_model_load(owner, now_ns=101)

    broker.pressure_guard = probe
    result = broker.admit(
        _request("racing", resources=_vector(vram={"GPU-stable-a": 100})), now_ns=102
    )
    assert not result.admitted and result.reason.startswith("host_pressure_loading")
    assert broker.snapshot()["active_count"] == 1


def test_request_local_backoff_reduces_slow_probe_work_and_remains_cancellable(
    monkeypatch,
):
    clock = [0.0]
    probes, waits = [], []
    cancel = threading.Event()
    monkeypatch.setattr(
        speech, "time", SimpleNamespace(monotonic=lambda: clock[0], time_ns=lambda: 100)
    )

    def wait(delay):
        waits.append(delay)
        clock[0] += delay

    monkeypatch.setattr(cancel, "wait", wait)

    def admit(request, **kwargs):
        probes.append(request)
        clock[0] += 2  # Declared simulated counter cost, never an actual CPU load.
        return SimpleNamespace(
            admitted=False, receipt=None, reason="host_pressure_ram: wait"
        )

    request = _request("same")
    with pytest.raises(GlobalResourceLeaseRejected, match="host_pressure_ram"):
        speech._admit(
            SimpleNamespace(admit=admit), request, wait_seconds=30, cancelled=cancel
        )
    assert len(probes) == 10 and all(x is request for x in probes)
    assert max(waits) == 2 and clock[0] <= 32
    # A different caller has its own first attempt and is not delayed or refused.
    ticket = object()
    assert (
        speech._admit(
            SimpleNamespace(
                admit=lambda *a, **k: SimpleNamespace(admitted=True, receipt=ticket)
            ),
            _request("smaller"),
        )
        is ticket
    )
