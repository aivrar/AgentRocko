"""Allocation fencing, lost settlement and dead-gateway ownership."""

import time

import pytest

from agent_rocko import speech_worker_resources as speech
from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
from tests.foundation.test_speech_worker_resources import GIB, system as system


def test_slow_observer_cannot_allow_expired_cached_allocation(system, monkeypatch):
    owner, broker = system.owner, system.broker
    with owner.loading("base", ram=2 * GIB, vram=GIB):
        pass
    receipt = owner._models["base"]
    owner.base = broker.renew(
        lease_id=owner.base.lease_id,
        fencing_token=owner.base.fencing_token,
        owner_instance_id=owner.base.request.owner_instance_id,
        now_ns=time.time_ns(),
        lease_duration_ns=300_000_000_000,
    )
    calls = []

    def observer(base):
        calls.append(base.lease_id)
        broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
        return None

    monkeypatch.setattr(broker, "effect_headroom", observer)
    with pytest.raises(GlobalResourceLeaseRejected, match="resident memory ownership"):
        owner.before_effect()
    assert len(calls) == 1 and owner.failure
    assert broker.lease_view(receipt.lease_id).status == "cleanup_required"


def test_successful_native_load_but_failed_settlement_is_visible_and_retained(
    system, monkeypatch
):
    owner, broker = system.owner, system.broker

    def fail(*args):
        raise OSError("settlement response lost")

    monkeypatch.setattr(broker, "release_model_load", fail)
    loaded = []
    with pytest.raises(OSError, match="settlement response lost"):
        with owner.loading("base", ram=2 * GIB, vram=GIB):
            loaded.append(True)
    assert loaded and owner.failure
    assert broker.model_load_phase(owner._models["base"])
    assert len(broker.active_leases()) == 2
    with pytest.raises(RuntimeError, match="settlement failed"):
        owner.before_effect()


def test_rollback_failure_preserves_original_refusal_and_cleanup_marker(
    system, monkeypatch
):
    owner, broker = system.owner, system.broker

    def refuse(*args, **kwargs):
        raise GlobalResourceLeaseRejected("load gate busy")

    def cleanup_failure(*args):
        raise OSError("rollback failed")

    monkeypatch.setattr(broker, "acquire_model_load", refuse)
    monkeypatch.setattr(owner, "_confirm_no_allocation", cleanup_failure)
    with pytest.raises(GlobalResourceLeaseRejected, match="load gate busy"):
        with owner.loading("base", ram=2 * GIB, vram=GIB):
            pytest.fail("native allocation ran")
    assert owner.failure and owner._retired
    assert len(broker.active_leases()) == 2


@pytest.mark.parametrize("condition", ["gone", "reused", "unknown", "worker_changed"])
def test_parent_loss_only_targets_the_workers_own_original_session(
    system, monkeypatch, condition
):
    owner, state = system.owner, system.state
    calls = []
    monkeypatch.setattr(speech.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(
        speech.os, "killpg", lambda pid, sig: calls.append((pid, sig)), raising=False
    )
    if condition == "reused":
        state.parent_birth = "new-gateway"
    elif condition == "unknown":
        state.parent_state = "inaccessible"
        monkeypatch.setattr(speech.os, "getppid", lambda: state.parent_pid)
    else:
        state.parent_state = "absent"
        if condition == "worker_changed":
            state.birth = "not-the-owned-worker"
    with pytest.raises(RuntimeError):
        owner._check_parent()
    assert calls == ([(state.pid, 9)] if condition in {"gone", "reused"} else [])


def test_missing_parent_ticket_refuses_before_binding_or_thread_start(system):
    system.environ.pop(speech._PARENT_ENV)
    with pytest.raises(RuntimeError, match="gateway identity"):
        speech.SpeechWorkerResources.from_environment("whisper")


def test_full_unload_requests_verified_retirement_instead_of_retaining_idle_memory(system):
    owner = system.owner
    with owner.loading("base", ram=2 * GIB, vram=GIB):
        pass
    owner.released_all()
    assert not owner._models and owner._retired and owner.failure
    with pytest.raises(RuntimeError, match="retire this worker"):
        owner.before_effect()
    system.state.state, system.state.group_gone = "absent", True
    system.launch.stopped()
    assert not system.broker.active_leases()
