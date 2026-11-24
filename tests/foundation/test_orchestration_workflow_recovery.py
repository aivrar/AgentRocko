from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Event, get_ident
from types import SimpleNamespace

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
from .test_orchestration_workflow import _Scenario


class _Interrupted(BaseException):
    pass


def _restart(scenario):
    return OrchestrationWorkflowController(fabric=scenario.fabric)


def _assert_current_leases_clear(scenario, projection):
    assert projection["resource_status"] == "clear"
    operation_id = projection["current_operation_id"]
    if operation_id is None:
        return
    operation = scenario.fabric.operation(operation_id)["operation"]
    for state in operation["workloads"]:
        if state.get("lease_id") is not None:
            view = scenario.broker.lease_view(state["lease_id"])
            assert view.status in {"released", "expired", "revoked"}


def test_resume_revisits_terminal_round(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="repair")
    scenario.create()
    native_run = scenario.fabric.run_operation
    interrupted_operation = []

    def interrupt_after_terminal(**kwargs):
        result = native_run(**kwargs)
        assert result["operation"]["status"] == "failed"
        interrupted_operation.append(kwargs["operation_id"])
        raise _Interrupted()

    monkeypatch.setattr(scenario.fabric, "run_operation", interrupt_after_terminal)
    with pytest.raises(_Interrupted):
        scenario.run()
    before = scenario.counts().copy()
    revisited = []

    def observe_resume(**kwargs):
        prior = scenario.fabric.operation(kwargs["operation_id"])["operation"]
        counts = scenario.counts().copy()
        result = native_run(**kwargs)
        if kwargs["operation_id"] == interrupted_operation[0]:
            assert prior["status"] == "failed"
            assert scenario.counts() == counts == before
            revisited.append(kwargs["operation_id"])
        return result

    monkeypatch.setattr(scenario.fabric, "run_operation", observe_resume)
    controller = _restart(scenario)
    result = controller.run(workflow_id=scenario.workflow_id, run_id="recovery-resume")
    assert revisited == interrupted_operation
    assert result["status"] == "accepted"
    assert scenario.counts() == Counter(wa=2, wb=1, ra=2, rb=1)
    assert scenario.fabric.operation(interrupted_operation[0])["operation"]["status"] == "failed"
    _assert_current_leases_clear(scenario, result)
    for row in result["rounds"]:
        operation = scenario.fabric.operation(row["operation_id"])["operation"]
        for state in operation["workloads"]:
            if state.get("lease_id") is not None:
                assert scenario.broker.lease_view(state["lease_id"]).status in {
                    "released", "expired", "revoked"}
    counts = scenario.counts().copy()
    assert controller.run(workflow_id=scenario.workflow_id,
                          run_id="accepted-replay")["status"] == "accepted"
    assert scenario.counts() == counts
    assert len(controller.read(scenario.workflow_id)["rounds"]) == 2


@pytest.mark.parametrize("action", ["cancel", "pause", "cancel_conflict"])
def test_inflight_control_reports_owned_resources(tmp_path, action, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    entered, release = Event(), Event()
    original_reply = scenario.worker.reply
    if action == "cancel_conflict":
        from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
        action = "cancel"
        native_control = scenario.fabric.control_operation
        def concurrent_cancel(**kwargs):
            result = native_control(**kwargs)
            if kwargs['action'] == 'cancel':
                raise HarnessExecutionLeaseUnavailable('concurrent cancel already committed')
            return result
        monkeypatch.setattr(scenario.fabric, 'control_operation', concurrent_cancel)
    supervisors = []
    native_supervise = RecursiveOperationSupervisor.run

    def capture_supervisor(self, **kwargs):
        supervisors.append(self)
        return native_supervise(self, **kwargs)

    monkeypatch.setattr(RecursiveOperationSupervisor, "run", capture_supervisor)

    def blocked_reply(payload):
        entered.set()
        if not release.wait(5):
            raise AssertionError("worker release timed out")
        return original_reply(payload)

    scenario.worker.reply = blocked_reply
    controller = _restart(scenario)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(scenario.run)
        try:
            assert entered.wait(5)
            projection = controller.control(
                workflow_id=scenario.workflow_id, action=action,
                command_id="inflight-" + action)
            assert projection["status"] == ("stopping" if action == "cancel" else "pausing")
            assert projection["resource_status"] == "active"
            assert controller.read(scenario.workflow_id)["resource_status"] == "active"
            result = future.result(timeout=2)
            assert result["status"] == ("stopping" if action == "cancel" else "pausing")
            assert result["resource_status"] == "active"
        finally:
            release.set()
            future.result(timeout=10)
            assert all(owner.wait_for_drain(timeout=10) for owner in supervisors)
    result = controller.read(scenario.workflow_id)
    assert result["status"] in ({"cancelled"} if action == "cancel" else {"paused", "accepted"})
    assert len(result["rounds"]) == 1
    _assert_current_leases_clear(scenario, result)
    assert all(payload["round_index"] == 0 for payload in scenario.worker.payloads)
    if action == "cancel":
        counts = scenario.counts().copy()
        native_run = scenario.fabric.run_operation
        reconciled = []

        def cancelled_only(**kwargs):
            assert scenario.fabric.operation(kwargs["operation_id"])["operation"]["status"] == "cancelled"
            reconciled.append(kwargs["operation_id"])
            return native_run(**kwargs)

        scenario.fabric.run_operation = cancelled_only
        try:
            resumed = _restart(scenario).run(
                workflow_id=scenario.workflow_id, run_id="cancelled-replay")
        finally:
            scenario.fabric.run_operation = native_run
        assert reconciled == [result["current_operation_id"]]
        assert resumed["status"] == "cancelled"
        assert len(resumed["rounds"]) == 1
        assert scenario.counts() == counts
        _assert_current_leases_clear(scenario, resumed)
    else:
        controller.control(workflow_id=scenario.workflow_id, action="resume", command_id="resume-paused")
        resumed = controller.run(workflow_id=scenario.workflow_id, run_id="paused-resume")
        assert resumed["status"] == "accepted"
        assert scenario.counts() == Counter(wa=1, wb=1, ra=1, rb=1)
        _assert_current_leases_clear(scenario, resumed)


def test_read_rejects_foreign_lease_fence(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    entered, release = Event(), Event()
    original_reply = scenario.worker.reply

    def blocked_reply(payload):
        entered.set()
        if not release.wait(5):
            raise AssertionError("worker release timed out")
        return original_reply(payload)

    scenario.worker.reply = blocked_reply
    controller = _restart(scenario)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(scenario.run)
        try:
            assert entered.wait(5)
            projection = controller.read(scenario.workflow_id)
            assert projection["resource_status"] == "active"
            operation = scenario.fabric.operation(projection["current_operation_id"])["operation"]
            lease_id = next(state["lease_id"] for state in operation["workloads"]
                            if state.get("lease_id") is not None
                            and scenario.broker.lease_view(state["lease_id"]).status == "active")
            original_view = scenario.broker.lease_view
            inspection_thread = get_ident()

            def foreign_view(requested_id):
                view = original_view(requested_id)
                # Corrupt only this read. The real execution monitor must keep
                # seeing its actual lease while the inspection is in progress.
                if requested_id != lease_id or get_ident() != inspection_thread:
                    return view
                return SimpleNamespace(
                    status=view.status,
                    receipt=SimpleNamespace(
                        fencing_token=view.receipt.fencing_token + 1,
                        request=view.receipt.request))

            with monkeypatch.context() as patch:
                patch.setattr(scenario.broker, "lease_view", foreign_view)
                with pytest.raises(ValueError, match="lease receipt mismatch"):
                    controller.read(scenario.workflow_id)
        finally:
            release.set()
            result = future.result(timeout=10)
    assert result["status"] == "accepted"
    _assert_current_leases_clear(scenario, result)
