"""Focused integration tests for real listener-authority checkpoints."""

from __future__ import annotations

import errno
import os

import pytest

from agent_rocko.contract_spine.ingress import ListenerLease
from agent_rocko.internal_listener_authority import (
    InternalListenerAuthorityState,
    ReadyEvidence,
    commit_listener,
    discover_listeners,
    release_listener,
    reserve_listener,
)
from agent_rocko.internal_listener_authority_checkpoint_store import (
    CheckpointError,
    CollectionBoundsError,
    CorruptCheckpointError,
    DuplicateIdentityError,
    DuplicateLeaseError,
    MissingCheckpointError,
    OversizedCheckpointError,
    decode_checkpoint,
    encode_checkpoint,
    load_checkpoint,
    restore_authority_state,
    store_checkpoint,
)


def _lease(generation=1, expiry=30, port=18443, instance="instance"):
    return ListenerLease(1, "tq", "build", instance, "capability", generation,
                         expiry, {"host": "127.0.0.1", "port": port})


def _state():
    outcome, state = reserve_listener(InternalListenerAuthorityState(), "lease-a", "holder-a", _lease(), 1)
    assert outcome.accepted
    outcome, state = commit_listener(state, "lease-a", "holder-a", ReadyEvidence("lease-a", 1, 2), 2)
    assert outcome.accepted
    outcome, state = reserve_listener(state, "lease-b", "holder-b", _lease(2, 40, 18444, "second"), 3)
    assert outcome.accepted
    return state


def test_real_authority_round_trip_restart_demotes_and_enforces_generation(tmp_path):
    state = _state()
    path = tmp_path / "checkpoint.json"
    store_checkpoint(state, str(path))
    decoded = load_checkpoint(str(path))
    restored = restore_authority_state(decoded, 5)
    assert isinstance(restored, InternalListenerAuthorityState)
    assert restored.last_now == 5
    record = restored.reservations["lease-a"]
    assert record.holder_id == "holder-a"
    assert record.lease == _lease()
    assert record.status == "reserved" and record.ready_evidence is None
    assert discover_listeners(restored, 5) == ()
    rejected, _ = reserve_listener(restored, "new", "holder", _lease(1, 50, 18445), 5)
    assert rejected.reason == "non_monotonic_generation"
    accepted, later = reserve_listener(restored, "new", "holder", _lease(2, 50, 18445), 5)
    assert accepted.accepted and later.generations[("tq", "instance", "capability")] == 2


def test_checkpoint_round_trips_distinct_generations_of_one_capability():
    state = InternalListenerAuthorityState()
    for generation, port in [(1, 18443), (2, 18444)]:
        outcome, state = reserve_listener(state, f"lease-{generation}", "holder", _lease(generation, 30, port), generation)
        assert outcome.accepted
    assert decode_checkpoint(encode_checkpoint(state)) == state
    _, state = release_listener(state, "lease-1", "holder", 3)
    assert decode_checkpoint(encode_checkpoint(state)) == state
    restored = restore_authority_state(state, 4)
    assert tuple(restored.reservations) == ("lease-2",)
    assert restored.generations[("tq", "instance", "capability")] == 2


def test_restoration_discards_released_but_unexpired_reservation_and_keeps_live_peer():
    state = _state()
    _, state = release_listener(state, "lease-b", "holder-b", 3)
    live_record = state.reservations["lease-a"]
    live_lease = _lease(expiry=40)
    state = InternalListenerAuthorityState(
        {**state.reservations, "lease-a": type(live_record)(
            live_record.lease_id, live_record.holder_id, live_lease,
            live_record.status, live_record.ready_evidence)},
        dict(state.generations), state.last_now)

    restored = restore_authority_state(state, 3)

    assert "lease-b" not in restored.reservations
    live = restored.reservations["lease-a"]
    assert live.lease_id == "lease-a"
    assert live.holder_id == "holder-a"
    assert live.lease == live_lease
    assert live.status == "reserved"
    assert live.ready_evidence is None
    assert restored.generations == state.generations


def test_restoration_expires_leases_during_downtime_and_preserves_generation_floors():
    state = _state()
    expired_lease = _lease(expiry=4)
    expiring_record = state.reservations["lease-a"]
    state = InternalListenerAuthorityState(
        {**state.reservations, "lease-a": type(expiring_record)(
            expiring_record.lease_id, expiring_record.holder_id, expired_lease,
            expiring_record.status, expiring_record.ready_evidence)},
        dict(state.generations), state.last_now)

    restored = restore_authority_state(state, 4)

    assert "lease-a" not in restored.reservations
    assert "lease-b" in restored.reservations
    assert restored.last_now == 4
    assert restored.generations == state.generations
    assert ("tq", "instance", "capability") in restored.generations


def test_restoration_demotes_survivors_and_requires_fresh_readiness():
    state = _state()

    restored = restore_authority_state(state, 3)

    assert discover_listeners(restored, 3) == ()
    for lease_id, prior in state.reservations.items():
        record = restored.reservations[lease_id]
        assert record.lease_id == prior.lease_id
        assert record.holder_id == prior.holder_id
        assert record.lease == prior.lease
        assert record.status == "reserved"
        assert record.ready_evidence is None


@pytest.mark.parametrize("recovery_now", [True, "4", 2])
def test_restoration_rejects_invalid_or_backward_recovery_clock(recovery_now):
    with pytest.raises(ValueError):
        restore_authority_state(_state(), recovery_now)


def test_restoration_rejects_negative_recovery_clock_before_backward_clock_check():
    state = _state()
    object.__setattr__(state, "last_now", -2)

    with pytest.raises(ValueError):
        restore_authority_state(state, -1)


def test_restoration_accepts_equal_recovery_clock_and_rejects_invalid_state():
    state = _state()
    assert restore_authority_state(state, state.last_now).last_now == state.last_now
    with pytest.raises(TypeError):
        restore_authority_state(object(), 3)


def test_encoding_is_deterministic_and_preserves_complete_lease_data():
    state = _state()
    payload = encode_checkpoint(state)
    assert payload == encode_checkpoint(state)
    item = payload["reservations"][0]
    assert set(item) == {"lease_id", "holder_id", "lease", "status", "ready_evidence"}
    assert item["lease"] == state.reservations[item["lease_id"]].lease.as_dict()
    assert decode_checkpoint(payload) == state


@pytest.mark.parametrize("mutate", [
    lambda p: p.pop("last_now"),
    lambda p: p["reservations"][0].pop("holder_id"),
    lambda p: p["reservations"][0]["lease"].pop("endpoint"),
    lambda p: p["reservations"][0]["ready_evidence"].pop("observed_at"),
    lambda p: p["generations"][0].pop("capability_id"),
])
def test_decode_rejects_missing_nested_fields(mutate):
    payload = encode_checkpoint(_state())
    mutate(payload)
    with pytest.raises(CheckpointError):
        decode_checkpoint(payload)


def test_decode_rejects_duplicate_reservations_and_generation_identities():
    payload = encode_checkpoint(_state())
    payload["reservations"].append(dict(payload["reservations"][0]))
    with pytest.raises(DuplicateLeaseError):
        decode_checkpoint(payload)
    payload = encode_checkpoint(_state())
    payload["generations"].append(dict(payload["generations"][0]))
    with pytest.raises(DuplicateIdentityError):
        decode_checkpoint(payload)


def test_duplicate_json_object_keys_are_rejected(tmp_path):
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema_version":1,"schema_version":1,"last_now":0,"reservations":[],"generations":[]}')
    with pytest.raises(CorruptCheckpointError, match="duplicate JSON object key"):
        load_checkpoint(str(path))


def test_count_bounds_and_malformed_content_are_rejected():
    from agent_rocko.internal_listener_authority_checkpoint_store import MAX_GENERATION_ENTRIES, MAX_RESERVATIONS
    payload = encode_checkpoint(_state())
    payload["reservations"] = [{}] * (MAX_RESERVATIONS + 1)
    with pytest.raises(CollectionBoundsError):
        decode_checkpoint(payload)
    payload = encode_checkpoint(_state())
    payload["generations"] = [{}] * (MAX_GENERATION_ENTRIES + 1)
    with pytest.raises(CollectionBoundsError):
        decode_checkpoint(payload)


def test_loader_classifies_missing_empty_truncated_and_oversized(tmp_path):
    with pytest.raises(MissingCheckpointError):
        load_checkpoint(str(tmp_path / "missing"))
    path = tmp_path / "bad"
    path.write_bytes(b"")
    with pytest.raises(CorruptCheckpointError):
        load_checkpoint(str(path))
    path.write_bytes(b'{"schema_version":1')
    with pytest.raises(CorruptCheckpointError):
        load_checkpoint(str(path))
    path.write_bytes(b"x" * 20)
    with pytest.raises(OversizedCheckpointError):
        load_checkpoint(str(path), max_bytes=10)


def test_bounded_read_rejects_growth_after_initial_stat(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    path.write_bytes(b"{}")
    real_read = os.read
    calls = []
    def grow_after_read(fd, count):
        calls.append(count)
        data = real_read(fd, count)
        path.write_bytes(b"x" * 100)
        return data
    monkeypatch.setattr("agent_rocko.internal_listener_authority_checkpoint_store.os.read", grow_after_read)
    with pytest.raises(OversizedCheckpointError):
        load_checkpoint(str(path), max_bytes=10)
    assert calls and max(calls) <= 11


def test_directory_fsync_supported_failure_surfaces_and_temp_is_cleaned(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    store_checkpoint(_state(), str(path))
    def failed_directory_fsync(_): raise OSError(errno.EIO, "directory disk failure")
    monkeypatch.setattr("agent_rocko.internal_listener_authority_checkpoint_store._fsync_directory", failed_directory_fsync)
    with pytest.raises(OSError, match="disk failure"):
        store_checkpoint(_state(), str(path))
    assert path.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_replace_failure_preserves_prior_checkpoint_and_cleans_temp(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    store_checkpoint(_state(), str(path))
    prior_bytes = path.read_bytes()
    temporary_paths = []

    def failed_replace(temporary, destination):
        temporary_paths.append(temporary)
        assert destination == str(path)
        raise OSError(errno.EIO, "replacement failure")

    monkeypatch.setattr("agent_rocko.internal_listener_authority_checkpoint_store.os.replace", failed_replace)
    with pytest.raises(OSError, match="replacement failure"):
        store_checkpoint(InternalListenerAuthorityState(), str(path))

    assert path.read_bytes() == prior_bytes
    assert temporary_paths and os.path.dirname(temporary_paths[0]) == str(tmp_path)
    assert not os.path.exists(temporary_paths[0])
    assert not list(tmp_path.glob(".checkpoint-*.tmp"))


def test_unsupported_directory_fsync_is_tolerated(tmp_path, monkeypatch):
    path = tmp_path / "checkpoint.json"
    def unsupported(_): raise OSError(errno.EINVAL, "unsupported")
    monkeypatch.setattr("agent_rocko.internal_listener_authority_checkpoint_store.os.fsync", unsupported)
    store_checkpoint(_state(), str(path), fsync=False)
    assert path.exists()
