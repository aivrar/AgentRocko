"""The user's goal in one test: a full provider, a one-at-a-time route, and everything still finishes."""
from __future__ import annotations

import threading
import time

from agent_rocko.endpoint_model_pool import _PoolExecutor
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_configuration import DEFAULT_PROVIDER_SLOTS
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_fabric import OrchestratorFabric
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor

from .test_orchestrator_fabric import ROOT, _EvidenceReviewerExecutor, _Executor

WORKERS = 12  # More than the provider can seat at once, and at the workflow limit's order of size.
WORK = "Produce evidence."
CHAT = "Chat while the pool is full."
WAIT = 60


class _OneAtATime(_Executor):
    """A fake provider. Calls stay shut behind `open` so the test can fill the line first."""

    context_tokens = 32768

    def __init__(self):
        super().__init__("worker.test", "worker-model", "worker evidence", 18001)
        self.open = threading.Event()
        self.lock = threading.Lock()
        self.started, self.active, self.peak = [], 0, 0

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        with self.lock:
            self.started.append("chat" if any(CHAT in message.content for message in request.messages) else "work")
            self.active += 1
            self.peak = max(self.peak, self.active)
        assert self.open.wait(WAIT)
        try:
            return super().execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
        finally:
            with self.lock:
                self.active -= 1


def _until(condition):
    deadline = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _fabric(tmp_path, route):
    state = tmp_path / "state"
    slots = {"worker.test": DEFAULT_PROVIDER_SLOTS, "reviewer.test": DEFAULT_PROVIDER_SLOTS}
    gib = 1024**3
    broker = GlobalResourceBroker(state / "resources.sqlite3", ResourceBudget(
        ResourceVector(8_000, 16 * gib, 64, 0, 0, {}, provider_slots_by_provider=slots),
        ResourceVector(1_000, 2 * gib, 2, 0, 0, {}, provider_slots_by_provider={"worker.test": 1}),
        ResourceVector(0, 0, 0, 0, 0, {})))
    worker = ResourceVector(100, 10_000_000, 1, 0, 0, {}, provider_slots_by_provider={"worker.test": 1})
    reviewer = ResourceVector(100, 10_000_000, 1, 0, 0, {}, provider_slots_by_provider={"reviewer.test": 1})
    runtime = ModelHarnessRuntime(
        HarnessEventStore(state / "harness" / "events.sqlite3"), route, reviewer=_EvidenceReviewerExecutor(),
        artifact_root=state / "harness" / "artifacts",
        resource_governor=HarnessResourceGovernor(broker, owner_instance_id="distro-one",
            phase_resources={"chat": worker, "worker": worker, "reviewer": reviewer},
            lease_duration_ns=600_000_000_000))
    fabric = OrchestratorFabric(state_root=state, source_root=ROOT, build_id="build-one", instance_id="instance-one",
        resource_broker=broker, harness=HarnessBootstrap(runtime, ROOT, broker),
        operation_log=OperationDebugLog(tmp_path / "logs"))
    return fabric, broker


def _workflow(fabric):
    names = [f"worker-{number}" for number in range(WORKERS)]
    for capsule_id, kind in (*((name, "worker") for name in names), ("reviewer-one", "reviewer")):
        fabric.create_capsule(capsule_id=capsule_id, parent_capsule_id="rocko", capsule_kind=kind, origin="delegated",
            name=capsule_id, objective=f"Execute {kind} duties.", isolation_level="logical", project_ids=(),
            capability_ids=(), can_create_children=False, max_descendant_depth=0, command_id=f"create-{capsule_id}")
    fabric.create_operation(operation_id="operation-one", owner_capsule_id="rocko",
        workloads=(*({"workload_id": f"work-{name}", "capsule_id": name, "role": "worker",
                      "routing_phase": "operation.repository-analysis.worker", "prompt": WORK, "depends_on": [],
                      "max_output_tokens": 256} for name in names),
                   {"workload_id": "review-one", "capsule_id": "reviewer-one", "role": "reviewer",
                    "routing_phase": "operation.repository-analysis.reviewer", "prompt": "Review the supplied evidence.",
                    "depends_on": [f"work-{name}" for name in names], "max_output_tokens": 256}),
        attached_client_ids=(), command_id="create-operation-one")


def _run(call):
    box = {}

    def run():
        try:
            box["result"] = call()
        except BaseException as error:
            box["error"] = error
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, box


def test_more_workers_than_slots_and_a_chat_all_finish_on_one_login(tmp_path):
    provider = _OneAtATime()
    route = _PoolExecutor(provider, 1)
    fabric, broker = _fabric(tmp_path, route)
    _workflow(fabric)
    seated = DEFAULT_PROVIDER_SLOTS - 1  # The chat's reserved slot stays free.
    workflow, outcome = _run(lambda: fabric.run_operation(operation_id="operation-one", run_id="run-one", max_workers=16))
    _until(lambda: route.status("endpoint:test")["queued_invocation_count"] == seated - 1)
    assert provider.started == ["work"] and broker.snapshot()["active_count"] == seated

    chat, answer = _run(lambda: fabric.chat(capsule_id="rocko", request_id="chat-while-full", prompt=CHAT))
    _until(lambda: route.status("endpoint:test")["queued_invocation_count"] == seated)
    provider.open.set()
    workflow.join(WAIT), chat.join(WAIT)

    assert not workflow.is_alive() and not chat.is_alive()
    assert "error" not in outcome and "error" not in answer, (outcome, answer)
    assert outcome["result"]["supervisor_status"] == "completed"
    assert set(outcome["result"]["outputs"]) == {f"work-worker-{number}" for number in range(WORKERS)} | {"review-one"}
    assert answer["result"]["status"] == "completed"
    assert provider.started[:2] == ["work", "chat"], "the chat goes ahead of batch calls already in line"
    assert provider.peak == 1
    assert broker.snapshot()["active_count"] == 0
    kinds = [event["event_type"] for event in broker.events()]
    # Each workload and the chat was seated once and released once, so nothing was refused and retried.
    assert kinds.count("admitted") == kinds.count("released") == WORKERS + 2
