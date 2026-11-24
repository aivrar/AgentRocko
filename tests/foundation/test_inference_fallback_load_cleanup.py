"""Restart cleanup must settle a cold-load gate only with exact child evidence."""
import os
import subprocess
import sys
import time

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetError
from agent_rocko.process_identity import observe_process_identity
from tests.foundation.test_global_resource_broker import _request
from tests.foundation.test_inference_model_fleet import _composition, _configuration, _manager, _port


@pytest.mark.parametrize("already_stopped,expired", [(False, False), (True, False), (True, True)])
def test_restart_fallback_settles_bound_dead_load(tmp_path, already_stopped, expired):
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    broker = composition[3]
    config = _configuration(_port())
    now = time.time_ns()
    receipt = broker.admit(_request("cold", owner=manager.resource_owner_instance_id,
        operation_id=config.operation_id, submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    phase = broker.acquire_model_load(receipt, now_ns=now + 1)
    child = subprocess.Popen([sys.executable, "-B", "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE, start_new_session=(os.name == "posix"))
    try:
        identity = observe_process_identity(child.pid, observed_at_ns=time.time_ns())
        broker.bind_process(receipt, pid=child.pid, process_start_token=identity.process_start_token,
            process_group_id=child.pid if os.name == "posix" else None, now_ns=time.time_ns())
    finally:
        child.communicate(timeout=10)
    if already_stopped:
        broker.confirm_process_stopped(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id, operation_id=config.operation_id,
            pid=child.pid, process_start_token=identity.process_start_token, now_ns=time.time_ns(), reason="prior stop")
    if expired:
        broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
        assert broker.lease_view(receipt.lease_id).status == "cleanup_required"
    assert broker.model_load_phase(receipt) == phase
    manager._fallback_stop(config)
    assert broker.model_load_phase(receipt) is None
    assert not broker.active_leases()
    manager._fallback_stop(config)  # exact cleanup is safely repeatable


@pytest.mark.parametrize("evidence", ["unbound", "live", "descendant", "unconfirmed_launch"])
def test_restart_fallback_keeps_uncertain_load(tmp_path, monkeypatch, evidence):
    import agent_rocko.inference_model_fleet as fleet
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    broker = composition[3]
    config = _configuration(_port())
    now = time.time_ns()
    receipt = broker.admit(_request("cold", owner=manager.resource_owner_instance_id,
        operation_id=config.operation_id, submitted_at_ns=now, duration_ns=10**11), now_ns=now).receipt
    phase = broker.acquire_model_load(receipt, now_ns=now + 1)
    if evidence != "unbound":
        identity = observe_process_identity(os.getpid(), observed_at_ns=now)
        broker.bind_process(receipt, pid=os.getpid(), process_start_token=identity.process_start_token, now_ns=now+2)
        if evidence != "live":
            from types import SimpleNamespace
            from dataclasses import replace
            monkeypatch.setattr(fleet, "observe_process_identity", lambda *_args, **_kwargs:
                SimpleNamespace(state="absent", exact_identity=None))
            if evidence == "descendant":
                original = broker.process_bindings
                monkeypatch.setattr(broker, "process_bindings", lambda **kwargs:
                    tuple(replace(item, process_group_id=item.pid) for item in original(**kwargs)))
                monkeypatch.setattr(fleet, "process_group_execution_absent", lambda _group: False)
            else:
                broker.bind_activity(receipt, activity_kind="native_process_launch", activity_id="uncertain",
                    now_ns=now+3)
    from agent_rocko.global_resource_broker import GlobalResourceLeaseRejected
    with pytest.raises((InferenceModelFleetError, GlobalResourceLeaseRejected)):
        manager._fallback_stop(config)
    assert broker.model_load_phase(receipt) == phase
    assert len(broker.active_leases()) == 1
