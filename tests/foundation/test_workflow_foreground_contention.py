"""Foreground admission during real workflow ownership, with deterministic replies."""
import json
import threading
import time

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_global_resource_broker import _request, _vector
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _release, _stop, _until


@pytest.mark.parametrize("fail_worker", [False, True])
def test_foreground_finishes_while_two_workers_fill_batch_capacity(tmp_path, fail_worker):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create(max_repair_rounds=0)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    entered = {name: threading.Event() for name in ("wa", "wb")}
    release = threading.Event()
    original = scenario.worker.reply
    observed = {}
    filler = None

    def reply(document):
        name = document["assignment"]["workload_id"]
        entered[name].set()
        assert release.wait(15), "test did not release its worker gate"
        if fail_worker and name == "wa":
            raise ModelProviderError("transport_error", "Controlled endpoint interruption")
        return original(document)

    scenario.worker.reply = reply
    # Simple foreground work uses one direct call and creates no team/workflow.
    before_workflow = scenario.fabric.chat(capsule_id="rocko", request_id="direct-control", prompt="Reply briefly.")
    assert before_workflow["result"]["content"] == "bootstrap worker reply"
    assert len(scenario.bootstrap_worker.requests) == 1 and not scenario.worker.requests
    started = time.monotonic()
    try:
        runtime.start()
        runtime.submit(scenario.workflow_id, "contention-run")
        assert all(signal.wait(10) for signal in entered.values())
        # Fill only the remaining batch CPU partition; leave the existing
        # interactive reserve intact. This owns no real CPU/GPU workload.
        batch_cpu = sum(view.receipt.request.requested.cpu_millicores
                        for view in scenario.broker.active_leases()
                        if view.receipt.request.admission_class.name == "batch")
        filler = scenario.broker.admit(_request("batch-filler", resources=_vector(cpu=1500-batch_cpu),
            submitted_at_ns=time.time_ns(), duration_ns=30_000_000_000), now_ns=time.time_ns()).receipt
        assert filler is not None
        refused = scenario.broker.admit(_request("extra-batch", resources=_vector(cpu=1),
            submitted_at_ns=time.time_ns(), duration_ns=30_000_000_000), now_ns=time.time_ns())
        assert not refused.admitted and refused.reason.startswith("insufficient_resources:")
        foreground_started = time.monotonic()
        foreground = scenario.fabric.chat(capsule_id="rocko", request_id="foreground-control", prompt="Reply briefly again.")
        observed["foreground_seconds"] = time.monotonic() - foreground_started
        assert foreground["result"]["content"] == "bootstrap worker reply"
        assert not release.is_set() and runtime.completion(scenario.workflow_id) is None
        assert len(scenario.bootstrap_worker.requests) == 2
        assert len(scenario.worker.requests) == 2 and not scenario.reviewer.requests
        # Release the artificial filler before reviewer admission, then finish
        # or fail the held workers. No background ownership is silently stolen.
        _release(scenario.broker, filler)
        filler = None
        release.set()
        failure_started = time.monotonic()
        _until(lambda: runtime.completion(scenario.workflow_id))
        state = scenario.controller.read(scenario.workflow_id)
        observed.update(terminal_seconds=time.monotonic()-failure_started,
                        total_seconds=time.monotonic()-started, status=state["status"],
                        worker_calls=len(scenario.worker.requests), reviewer_calls=len(scenario.reviewer.requests))
        assert state["status"] == ("blocked" if fail_worker else "accepted")
        if fail_worker:
            assert state["reason"] == "model_recovery_blocked:recovery_budget_exhausted"
            assert all(document["assignment"]["depends_on"] != ["wa"]
                       for document in scenario.reviewer.payloads)
        else:
            assert len(scenario.reviewer.requests) == 2
        # Duplicate submit of completed work cannot rerun either worker.
        runtime.submit(scenario.workflow_id, "contention-run")
        assert len(scenario.worker.requests) == 2
        print(json.dumps({"controlled_failure": fail_worker, **observed,
                          "tokens": "not measured: deterministic adapters", "live_model_claim": False}))
    finally:
        if filler is not None:
            _release(scenario.broker, filler)
        release.set()
        _stop(runtime)
        _clear(scenario.broker)
