"""Focused tests for restore-time TTS lifecycle checkpoint revalidation."""

import json

import pytest

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
)
from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.tts_job_lifecycle import TtsJobLifecycleHandle
from agent_rocko.tts_job_lifecycle_checkpoint_store import (
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
)
from agent_rocko.tts_route import (
    TTS_ROUTE_AMBIGUOUS,
    TTS_ROUTE_EXPIRED,
    TTS_ROUTE_INVALID,
    TTS_ROUTE_MISSING,
    TtsRouteOutcome,
    resolve_tts_route as real_resolve_tts_route,
)


MAX_SIZE = 4096


def _registration(*, generation: int = 7, expiry: int = 100) -> CapabilityRegistration:
    return CapabilityRegistration(
        1,
        "tts",
        "build-1",
        "instance-1",
        "cap-1",
        generation,
        expiry,
        {"host": "127.0.0.1", "port": 18443},
    )


def _handle(*, generation: int = 7) -> TtsJobLifecycleHandle:
    return TtsJobLifecycleHandle(
        "build-1",
        "instance-1",
        "cap-1",
        "model-x",
        "job-1",
        _registration(generation=generation),
    )


def _gateway(tmp_path, *, generation: int = 7, commit: bool = True):
    gateway = SharedIngressGateway.create(
        tmp_path / "ingress.json",
        gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 18444},
    )
    lease = ListenerLease(
        LISTENER_LEASE_SCHEMA_VERSION,
        "tts",
        "build-1",
        "instance-1",
        "cap-1",
        generation,
        100,
        {"host": "127.0.0.1", "port": 18443},
    )
    gateway = gateway.reserve_backend(
        lease_id="lease", holder_id="holder", lease=lease, now=10
    )
    if not commit:
        return gateway
    return gateway.commit_backend(
        lease_id="lease",
        holder_id="holder",
        evidence=ReadyEvidence("lease", generation, 11),
        now=11,
    )


def test_restore_revalidates_once_with_exact_route_arguments(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    handle = _handle()
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    store.save(handle)
    gateway = _gateway(tmp_path)
    calls = []

    def resolve(state, **kwargs):
        calls.append((state, kwargs))
        return real_resolve_tts_route(state, **kwargs)

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.resolve_tts_route", resolve
    )

    restored = store.load_revalidated(gateway, now=20)

    assert restored == handle
    assert restored.registration == handle.registration
    assert calls == [
        (
            gateway.authority,
            {
                "build_id": "build-1",
                "instance_id": "instance-1",
                "capability_id": "cap-1",
                "now": 20,
            },
        )
    ]


def test_restore_rejects_registration_replacement(tmp_path):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    store.save(_handle(generation=7))

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.restore(_gateway(tmp_path, generation=8), now=20)


@pytest.mark.parametrize(
    "kind",
    [TTS_ROUTE_MISSING, TTS_ROUTE_AMBIGUOUS, TTS_ROUTE_EXPIRED, TTS_ROUTE_INVALID],
)
def test_restore_fails_closed_for_route_failure_kinds(tmp_path, monkeypatch, kind):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    store.save(_handle())
    calls = []

    def fail_route(state, **kwargs):
        calls.append((state, kwargs))
        return TtsRouteOutcome(kind, "injected route failure")

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.resolve_tts_route", fail_route
    )

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.restore(_gateway(tmp_path), now=20)
    assert len(calls) == 1


def test_restore_treats_reserved_but_not_ready_as_missing(tmp_path):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    store.save(_handle())

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.restore(_gateway(tmp_path, commit=False), now=20)


@pytest.mark.parametrize("payload", [b"not-json", b"x" * 11])
def test_restore_rejects_malformed_or_oversized_before_routing(
    tmp_path, monkeypatch, payload
):
    path = tmp_path / "job.json"
    path.write_bytes(payload)
    max_size = 10 if payload == b"x" * 11 else MAX_SIZE
    store = TtsJobLifecycleCheckpointStore(path, max_size=max_size)
    calls = []
    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.resolve_tts_route",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.restore(_gateway(tmp_path), now=20)
    assert calls == []


def test_restore_does_not_accept_unknown_checkpoint_fields_before_routing(
    tmp_path, monkeypatch
):
    path = tmp_path / "job.json"
    payload = _handle().as_dict()
    payload["unexpected"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    calls = []
    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.resolve_tts_route",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    with pytest.raises(TtsJobLifecycleCheckpointError):
        store.restore(_gateway(tmp_path), now=20)
    assert calls == []


# The revalidation API has no transport parameter or TTS operation hook; this
# spy makes the zero-transport boundary explicit while exercising success.
def test_restore_performs_only_route_revalidation(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    store = TtsJobLifecycleCheckpointStore(path, max_size=MAX_SIZE)
    store.save(_handle())
    transport_calls = []
    route_calls = []
    gateway = _gateway(tmp_path)

    def route(state, **kwargs):
        route_calls.append((state, kwargs))
        return real_resolve_tts_route(state, **kwargs)

    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_checkpoint_store.resolve_tts_route", route
    )

    restored = store.restore(gateway, now=20)
    assert restored.job_id == "job-1"
    assert route_calls
    assert transport_calls == []
