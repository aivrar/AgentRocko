"""imgfix6 D (road line 4): the worker's picture from its submit to the written file. Six real tries each found the next
defect on this path; the last, try 55's run 6, was refused at submit because the chat delivery origin took only a chat
capsule.

What is real: the workflow (journal, controller, supervisor, lease broker) created from a person's Full auto message
to Rocko, with the grant given the real way (TaskExecutionAuthorization.grant) and the lineage check done by AR's own
authorize; the worker step's own (context, binding) as the orchestrator hands it to run_worker; AR's real
job_tool_hooks over the fabric's real Full auto check and a real service registry with AR's real comfy bindings, the
real completion delivery and the real artifact reads (build_core_product_application_services); the real
ComfyWorkflowRuntime and artifact store; the real JobToolServer, called through AR's own bridge as a CLI calls it.
Stand-ins: ComfyUI itself (test_comfy_api's HTTP server: object_info, prompt, history, view), the routes' plain answers
(test_orchestration_workflow's scenario, as test_restart_reruns_step opens it), and the CLI child: the test calls
the bridge itself, from inside the worker step, in place of the CLI (the auditor's smaller test; the child and the
bridge are proven by real rows)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab, job_tool_server
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_comfy_api import PNG, _server
from .test_comfy_workflow_runtime import _Instances
from .test_job_tools_4a import _client, _tool
from .test_restart_reruns_step import _open
from .test_task_execution_authorization import grant
from .test_workflow_task_requirements import create_from_user

PLAN = {"nodes": [{"key": "model", "class": "CheckpointLoaderSimple", "params": {}},
                  {"key": "save", "class": "SaveImage", "params": {}}],
        "connections": [{"from": "model.MODEL", "to": "save.images"}]}
FILE = "images/hero.png"
PROMPT = "Add a hero picture to the project and review it."


class _Compiled:
    """The stand-in ComfyUI's check of the submitted prompt: whatever AR compiled (this test is not about the compiler);
    it keeps what came."""

    def __init__(self):
        self.seen = []

    def __eq__(self, other):
        self.seen.append(other)
        return isinstance(other, dict) and {node.get("class_type") for node in other.values()} == {
            "CheckpointLoaderSimple", "SaveImage"}


def _registry(tmp_path, port, workflow_runtime, rows):
    store = ProductArtifactStore(tmp_path / "artifacts")
    comfy = ComfyWorkflowRuntime(DurableJobDocumentStore(tmp_path / "jobs.sqlite3"), store, _Instances(port),
                                 operation_directory=ProductOperationProjectionDirectory())
    delivery = ComfyCompletionDelivery(workflow_runtime, comfy)
    workflow_runtime.delivery.bind_comfy_completion(delivery)
    bindings = build_comfy_application_service_bindings(comfy, completion_delivery=delivery)
    return build_core_product_application_services(lambda: {"status": "ready"}, artifact_store=store,
                                                   additional_bindings=bindings, audit_sink=rows.append)


def _flow(tmp_path, monkeypatch, port, *, granted=True):
    scenario = _open(tmp_path / "wf", create=True, host_only=False)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    rows = []
    before = getattr(scenario.fabric, "_application_services", None)
    assert before is None, "the scenario's fabric has no services of its own to keep"
    scenario.fabric._application_services = _registry(tmp_path / "comfy", port, runtime, rows)
    authority = scenario.fabric.task_execution_authority = TaskExecutionAuthorization(runtime)
    if granted:
        grant((scenario, runtime, authority), maximum=8, prompt=PROMPT)
    create_from_user(scenario, runtime, PROMPT)
    flow = SimpleNamespace(scenario=scenario, rows=rows, job_rows=[], answers=[], copy=tmp_path / "copy",
                           hooks=None)
    flow.copy.mkdir()
    real_step = fab.own_tools_step

    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False, report=True, exact=False):
        if spec["workload_id"] == "wa":
            return "own", executor
        return real_step(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                         workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job,
                         report=report, exact=exact)

    def run_worker(fabric, *, executor, capsule_id, spec, request, prompt, workspace_task, workflow_context,
                   cancellation=None, on_stream_event=None, job_context=None, server_factory=None):
        # The worker's step, as AR runs it, up to its CLI: AR's real hooks from the step's own context and binding,
        # AR's real tool server in the job's copy, and the two tools called through AR's bridge as a CLI calls them.
        flow.hooks = fab.job_tool_hooks(fabric, job_context, capsule_id)
        authorize, service = flow.hooks
        server = job_tool_server.JobToolServer(
            tmp_path / "tools.sock", capsule_id=capsule_id, copy=flow.copy, deadline=time.monotonic() + 120,
            service=service, authorize=authorize, record=lambda kind, row: flow.job_rows.append((kind, dict(row))))
        with server:
            client = _client(server)
            try:
                flow.answers.append(_tool(client, "image_nodes", {"query": "SaveImage"}))
                flow.answers.append(_tool(client, "image_generate", {"plan": PLAN, "file": FILE}))
            finally:
                client.close()
        return executor.execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    real_exec = scenario.fabric._execute_mediated_recursive
    step_job_context = {}

    def capture_exec(context, capsule, request, binding, *args, **kwargs):
        step_job_context[capsule.capsule_id] = (context, binding)
        return real_exec(context, capsule, request, binding, *args, **kwargs)

    def run_read_only_step(fabric, cli, capsule, request, server_factory, cancellation, **_more):
        return run_worker(fabric, executor=cli, capsule_id=capsule.capsule_id, spec={"workload_id": "wa"},
                          request=request, prompt="", workspace_task=None, workflow_context={},
                          cancellation=cancellation, job_context=step_job_context.get(capsule.capsule_id),
                          server_factory=server_factory)

    monkeypatch.setattr(scenario.fabric, "_execute_mediated_recursive", capture_exec)
    monkeypatch.setattr(fab, "own_tools_step", own_tools_step)
    monkeypatch.setattr(fab, "run_worker", run_worker)
    monkeypatch.setattr(fab, "run_read_only_step", run_read_only_step)
    return flow


def test_a_worker_s_picture_goes_from_its_submit_through_ar_to_the_file_in_its_copy(tmp_path, monkeypatch):
    with _server() as (state, port):
        state.expected_prompt = _Compiled()
        state.history["prompt-runtime"] = {"status": {"completed": True}, "outputs": {
            "2": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}}}
        flow = _flow(tmp_path, monkeypatch, port)
        result = flow.scenario.controller.run(workflow_id=flow.scenario.workflow_id, run_id="test-run")
    assert flow.hooks is not None, ("the step handed run_worker its context and binding", {k: v for k, v in result.items() if k in ("status", "reason", "blocked_reason", "state", "stop_reason", "result")})
    (nodes_error, nodes), (image_error, image) = flow.answers
    assert not nodes_error and "SaveImage" in nodes, nodes
    assert not image_error, image
    assert (flow.copy / FILE).read_bytes() == PNG, "the picture's bytes are in the job's copy under the name asked"
    kinds = {kind: row for kind, row in flow.job_rows}
    assert kinds[job_tool_server.NODES_ROW]["outcome"] == "read"
    assert kinds[job_tool_server.ROW]["outcome"] == "made" and kinds[job_tool_server.ROW].get("bytes") == len(PNG)
    assert state.expected_prompt.seen, "ComfyUI was asked"
    assert result["status"] == "accepted", result


def test_without_the_person_s_full_auto_grant_the_same_submit_is_refused_and_nothing_is_written(tmp_path, monkeypatch):
    """The check above is AR's own: the same message without its grant gets the plain words, and ComfyUI is never
    asked."""
    with _server() as (state, port):
        state.expected_prompt = _Compiled()
        flow = _flow(tmp_path, monkeypatch, port, granted=False)
        flow.scenario.controller.run(workflow_id=flow.scenario.workflow_id, run_id="test-run")
    (_, _), (image_error, image) = flow.answers
    assert image_error and image == job_tool_server.NEEDS_FULL_AUTO
    assert not (flow.copy / FILE).exists() and not state.expected_prompt.seen
