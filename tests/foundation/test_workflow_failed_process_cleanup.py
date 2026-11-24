"""Failed workflows recover proven stopped process capacity without redoing work."""
import subprocess
import sys
import time

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import (
    BoundedWorkflowRuntime, WorkflowRuntimeCleanupRequired,
)
from agent_rocko.process_identity import observe_process_identity
from tests.foundation.test_orchestration_workflow import _Scenario

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Exact Linux process-group recovery")


@pytest.mark.parametrize("entry_point", ["new_controller", "runtime_recover"])
def test_failed_workload_preserves_result_and_recovers_exact_child(
    tmp_path, entry_point,
):
    scenario = _Scenario(tmp_path, mode="provider_failure")
    scenario.create(max_workers=1)
    children = []
    original = scenario.worker.reply

    def failed_worker(document):
        if document["assignment"]["workload_id"] == "wa":
            receipt, = [view.receipt for view in scenario.broker.active_leases()
                        if view.receipt.request.workload_id == "wa"]
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                     start_new_session=True)
            children.append(child)
            observed = observe_process_identity(child.pid, observed_at_ns=time.time_ns())
            assert observed.state == "running"
            scenario.broker.bind_process(receipt, pid=child.pid,
                process_start_token=observed.process_start_token,
                process_group_id=child.pid, now_ns=time.time_ns())
        return original(document)

    scenario.worker.reply = failed_worker
    try:
        scenario.run()
        controller = OrchestrationWorkflowController(scenario.fabric)
        journal = controller._journal(scenario.workflow_id)
        assert journal.snapshot()["status"] == "blocked"
        operation_id = controller.read(scenario.workflow_id)["current_operation_id"]
        authority = scenario.fabric._operation_authority(operation_id)
        failed, = [row for row in authority.snapshot().workloads if row.workload_id == "wa"]
        assert failed.state == "failed"
        assert failed.lease_id and failed.fencing_token
        before_operation = authority.snapshot().as_dict()
        before_journal = journal.snapshot()
        before_calls = scenario.counts().copy()
        runtime = BoundedWorkflowRuntime(controller)
        if entry_point == "runtime_recover":
            runtime._record_failure(scenario.workflow_id, "fixture_retained_child", cleanup=True)
            with pytest.raises(WorkflowRuntimeCleanupRequired, match="resources"):
                runtime.recover_cleanup(scenario.workflow_id)
        else:
            still_live = controller.run(workflow_id=scenario.workflow_id, run_id="live-child-proof")
            assert still_live["resource_status"] == "cleanup_required"
        assert scenario.broker.lease_view(failed.lease_id).status == "active"
        assert children[0].poll() is None

        children[0].terminate()
        children[0].wait(timeout=5)
        assert observe_process_identity(children[0].pid, observed_at_ns=time.time_ns()).state == "absent"
        if entry_point == "runtime_recover":
            assert runtime.recover_cleanup(scenario.workflow_id)["recovered"]
            assert runtime.snapshot()["clean"]
        else:
            controller.run(workflow_id=scenario.workflow_id, run_id="stopped-child-proof")
        after = controller.read(scenario.workflow_id)
        assert after["status"] == "blocked"
        assert after["resource_status"] == "clear"
        assert authority.snapshot().as_dict() == before_operation
        assert journal.snapshot() == before_journal
        assert scenario.counts() == before_calls
        assert scenario.broker.lease_view(failed.lease_id).status == "released"
        for key in ("active_count", "active_process_count", "active_activity_count"):
            assert scenario.broker.snapshot()[key] == 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)
