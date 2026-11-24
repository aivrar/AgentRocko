"""An owned draining supervisor is not a failed cleanup or a second run."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor

from .test_orchestration_workflow import _Scenario


def test_native_cancel_can_drain_across_workflow_driver_ticks(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create(max_workers=1)
    entered, release = Event(), Event()
    reply = scenario.worker.reply
    supervisors = []
    native_run = RecursiveOperationSupervisor.run

    def retain_owner(self, **kwargs):
        supervisors.append(self)
        return native_run(self, **kwargs)

    def in_flight(document):
        entered.set()
        assert release.wait(10), "test did not release its worker"
        return reply(document)

    monkeypatch.setattr(RecursiveOperationSupervisor, "run", retain_owner)
    scenario.worker.reply = in_flight
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(scenario.run)
        try:
            assert entered.wait(5)
            operation_id = scenario.controller.read(scenario.workflow_id)["current_operation_id"]
            scenario.fabric.control_operation(
                operation_id=operation_id, action="cancel", command_id="ui-cancel")
            first = future.result(timeout=3)
            assert first["status"] not in {"accepted", "blocked"}
            # A later driver tick sees the first supervisor's actual execution
            # lease while that supervisor still owns the unfinished worker.
            resumed = OrchestrationWorkflowController(scenario.fabric)
            during = resumed.run(workflow_id=scenario.workflow_id, run_id="while-draining")
            assert during["status"] not in {"accepted", "blocked", "reviewing"}
            assert during["resource_status"] != "clear"
            assert len(scenario.worker.requests) == 1
            assert not scenario.reviewer.requests
        finally:
            release.set()
            future.result(timeout=10)
            assert all(owner.wait_for_drain(timeout=10) for owner in supervisors)
    final = resumed.run(workflow_id=scenario.workflow_id, run_id="after-drain")
    # The owner releases its lease just after its drain signal, so this tick can return
    # early. The real driver ticks again, and so does this test.
    for tick in range(50):
        if final["status"] != "busy":
            break
        time.sleep(.1)
        final = resumed.run(workflow_id=scenario.workflow_id, run_id=f"after-drain-{tick}")
    assert final["status"] == "blocked"
    assert final["reason"] == "predecessor_cancelled"
    assert final["resource_status"] == "clear"
    assert len(scenario.worker.requests) == 1
    assert not scenario.reviewer.requests
    assert scenario.broker.snapshot()["active_count"] == 0
