"""Recovery must accept real runner records, without weakening exit proof."""
import os
import sys
import time
from dataclasses import replace

import pytest

from agent_rocko import global_resource_broker as resources
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from tests.foundation.test_resource_governed_native_process import _broker, _request


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX session/group evidence")


@pytest.mark.parametrize("lost_stop_ack", [False, True])
def test_real_runner_binding_recovers_interrupted_cold_load(tmp_path, monkeypatch, lost_stop_ack):
    broker = _broker(tmp_path)
    receipt = broker.admit(_request("real-group"), now_ns=time.time_ns()).receipt
    phase = broker.acquire_model_load(receipt, now_ns=time.time_ns())
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    original_ack = broker.confirm_activity_stopped
    observed_live = []

    def acknowledge_launch(**kwargs):
        result = original_ack(**kwargs)
        # This is the actual launched child, after its launch guard is settled.
        binding, = broker.process_bindings(lease_id=receipt.lease_id)
        observed_live.append(binding)
        assert not broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns())
        assert broker.model_load_phase(receipt) == phase
        return result

    with monkeypatch.context() as patch:
        patch.setattr(broker, "confirm_activity_stopped", acknowledge_launch)
        if lost_stop_ack:
            def fail_ack(**kwargs):
                raise resources.GlobalResourceBrokerError("interrupted stop receipt")
            patch.setattr(broker, "confirm_process_stopped", fail_ack)
        def run():
            return runner.run_borrowed(
                receipt, [sys.executable, "-B", "-c", "import time; time.sleep(.3)"],
                execution_id="group-recovery", cwd=tmp_path, timeout_seconds=5,
            )
        if lost_stop_ack:
            with pytest.raises(resources.GlobalResourceBrokerError, match="interrupted stop receipt"):
                run()
        else:
            assert run().status == "completed"

    binding, = broker.process_bindings(lease_id=receipt.lease_id)
    assert len(observed_live) == 1
    assert binding.process_group_id == binding.pid
    assert binding.status == ("active" if lost_stop_ack else "stopped")
    assert broker.lease_view(receipt.lease_id).status == "active"
    assert broker.model_load_phase(receipt) == phase
    with pytest.raises(resources.GlobalResourceLeaseRejected):
        broker.recover_stopped_local_requests(
            replace(receipt, fencing_token=receipt.fencing_token + 1), now_ns=time.time_ns(),
        )
    # Surviving descendants or unreadable group state still retain capacity,
    # even if the exact leader has already been reaped by the real runner.
    with monkeypatch.context() as patch:
        patch.setattr(resources, "_process_group_absent", lambda group: False)
        assert not broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns())
        assert broker.model_load_phase(receipt) == phase
    assert broker.recover_stopped_local_requests(receipt, now_ns=time.time_ns())
    assert broker.model_load_phase(receipt) is None
    assert broker.snapshot()["active_count"] == 0
    assert not broker.recover_stopped_local_requests(
        broker.lease_view(receipt.lease_id).receipt, now_ns=time.time_ns(),
    )
