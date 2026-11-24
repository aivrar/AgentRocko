"""imgfix6 (road line 4), the small pieces: try 55's run 6 showed every worker's image_generate refused at submit with
"The plan did not compile: chat is limited to master and sub-orchestrator capsules". The submit asked for a chat
delivery origin, and that lookup takes only a chat capsule.
A: a caller capsule that is not a chat capsule gets no chat delivery (None), decided by its kind; a missing capsule
   still raises; a chat capsule still goes to the continuation lookup.
B: only the compiler's codes are "The plan did not compile"; comfy.invalid_request is AR's own refusal.
C: a refused image leaves two rows joined by one id: the registry's capability row (the error's type and frames, the
   compiler's error count, never its words) and the job's job_tools row (service_request)."""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from agent_rocko import comfy_completion_delivery, job_tool_server
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceDefinition, ApplicationServiceRegistry,
                                              _exception_diagnostic, _frame_file)
from agent_rocko.cli_job_fabric import JobServiceRefused, job_tool_hooks
from agent_rocko.comfy_application_services import _translate
from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from agent_rocko.comfy_symbolic_compiler import ComfyPlanCompilationError
from agent_rocko.contract_spine.json_value import thaw_json_value
from .test_job_tools_4a import Service
from .test_job_tools_4b import _plain_server
from .test_mediated_application_services import _status

SECRET = "chat is limited to master and sub-orchestrator capsules"  # Words that must never reach a row.


# --- A: the origin -------------------------------------------------------------------------------------------------

def _delivery(kinds, monkeypatch, looked):
    def retained(capsule_id):
        if capsule_id not in kinds:
            raise KeyError(capsule_id)
        return SimpleNamespace(capsule_id=capsule_id, capsule_kind=kinds[capsule_id])

    def continuation(workflow, context, **values):
        looked.append(values["owner_capsule_id"])
        raise LookupError("the chat path was taken")
    monkeypatch.setattr(comfy_completion_delivery, "resolve_workflow_continuation", continuation)
    delivery = ComfyCompletionDelivery.__new__(ComfyCompletionDelivery)
    delivery.fabric = SimpleNamespace(_retained_capsule=retained)
    delivery.workflow = SimpleNamespace()
    return delivery


def _as(capsule):
    return ApplicationServiceContext(request_id="r", principal=ApplicationPrincipal.internal(
        "capsule/" + capsule, ("comfy:manage",)))


def test_a_worker_capsule_gets_no_chat_delivery_and_never_asks_the_chat_lookup(monkeypatch):
    looked = []
    delivery = _delivery({"w1": "worker", "rocko": "master_orchestrator", "sub": "sub_orchestrator"}, monkeypatch, looked)
    assert delivery.origin(_as("w1")) is None
    assert looked == []
    for chat in ("rocko", "sub"):  # A chat capsule's path is the one it was.
        with pytest.raises(LookupError, match="the chat path was taken"):
            delivery.origin(_as(chat))
    assert looked == ["rocko", "sub"]
    with pytest.raises(KeyError):  # A capsule that does not exist is still refused, never silently None.
        delivery.origin(_as("gone"))
    assert looked == ["rocko", "sub"]


# --- B: the words ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code", ["comfy.plan_invalid", "comfy.workflow_invalid"])
def test_b_only_the_compiler_s_codes_send_the_model_to_its_plan(code):
    refused = job_tool_server._service_refusal(JobServiceRefused(code, "node 2 has no input 'seed'"))
    assert refused.words.startswith("The plan did not compile: ") and refused.outcome == "plan_invalid"


def test_b_ar_s_own_refusal_of_the_request_is_not_called_a_plan_fault():
    refused = job_tool_server._service_refusal(JobServiceRefused("comfy.invalid_request", SECRET))
    assert refused.words == job_tool_server.AR_REFUSED and not refused.words.startswith("The plan did not compile")
    assert SECRET not in refused.words and "Correct the plan" not in refused.words
    assert "not at fault" not in refused.words  # AR cannot know that: a plain ValueError a plan causes has this code.
    assert "once more with a simpler plan" in refused.words and "without the image" in refused.words
    assert (refused.outcome, refused.code, refused.settled) == ("refused", "comfy.invalid_request", True)


# --- C: the rows ----------------------------------------------------------------------------------------------------

def test_c_a_compiler_refusal_s_row_counts_its_errors_and_holds_none_of_them():
    try:
        raise ComfyPlanCompilationError("plan does not compile", errors=("first secret", "second secret"))
    except ComfyPlanCompilationError as error:
        translated = _translate(error)
    assert translated.code == "comfy.plan_invalid" and translated.diagnostic_cause is not None
    diagnostic = _exception_diagnostic(translated.diagnostic_cause)
    assert diagnostic["error_count"] == 2 and diagnostic["type"] == "ComfyPlanCompilationError"
    assert "secret" not in json.dumps(diagnostic) and diagnostic["message_omitted"] is True


REFUSED = {"image_generate": ("comfy.workflows", "submit", job_tool_server.ROW),
           "image_nodes": ("comfy.manage", "node_search", job_tool_server.NODES_ROW)}


def _registry(rows, service, refused):
    """A real registry for the three job services: everything answers as 4a's stand-in, except the one refused call,
    which fails inside AR the way try 55's submit did (a ValueError, through comfy's own _translate)."""
    registry = ApplicationServiceRegistry(audit_sink=lambda event: rows.append(dict(event)))
    for capability in ("comfy.manage", "comfy.workflows", "artifacts.content"):
        registry.declare(ApplicationServiceDefinition(capability, f"Test {capability}.", required_scopes=("x:y",)))

        def handler(context, payload, capability=capability):
            if (capability, payload.get("action")) == refused:
                try:
                    raise ValueError(SECRET)
                except ValueError as error:
                    raise _translate(error) from None
            return service(context.principal.principal_id, capability, thaw_json_value(payload), 30)
        registry.bind(capability, handler, lambda capability=capability: _status(capability))
    registry.freeze()
    return registry


@pytest.mark.parametrize("tool", sorted(REFUSED))
def test_c_a_refused_call_leaves_the_capability_row_and_the_job_row_joined_by_one_id_with_no_words(tmp_path, tool):
    from .test_job_tools_4a import PLAN, _client, _tool
    capability, action, kind = REFUSED[tool]
    rows, job_rows = [], []
    registry = _registry(rows, Service(), (capability, action))
    step = SimpleNamespace(operation_id="op-1", attempt=1, workload=SimpleNamespace(
        request=SimpleNamespace(workload_id="work-1")), receipt=SimpleNamespace(lease_id="lease-1", fencing_token=3))
    fabric = SimpleNamespace(task_execution_authority=object(), _application_services=registry)
    _, service = job_tool_hooks(fabric, (step, object()), "w1")  # AR's real hook: its own request id per call.
    server, copy = _plain_server(tmp_path, service)
    server._record = lambda kind, row: job_rows.append((kind, dict(row)))
    with server:
        client = _client(server)
        try:
            error, text = _tool(client, tool, {"query": "KSampler"} if tool == "image_nodes" else
                                {"plan": PLAN, "file": "images/hero.png"})
        finally:
            client.close()
    assert error and text == job_tool_server.AR_REFUSED
    (_, job_row), = [item for item in job_rows if item[0] == kind]
    assert job_row["code"] == "comfy.invalid_request" and job_row["outcome"] == "refused"
    joined = [row for row in rows if row.get("request_id") == job_row["service_request"]]
    rejected, = [row for row in joined if row.get("event_type") == "capability.invoke.rejected"]
    assert rejected["capability_id"] == capability and rejected["error_code"] == "comfy.invalid_request"
    assert rejected["exception"]["type"] == "ValueError" and rejected["exception"]["message_omitted"] is True
    frames = rejected["exception"]["frames"]
    assert any(frame["function"] == "handler" and frame["line"] > 0 for frame in frames)
    # Fix round 1 (2): no install path: AR's files from the package on, any other file by its base name only.
    assert {frame["file"] for frame in frames} == {"test_imgfix6_origin_words_and_rows.py"}
    assert all(frame["file"].startswith("agent_rocko/") or "/" not in frame["file"] for frame in frames)
    assert all("\\" not in frame["file"] and ":" not in frame["file"] for frame in frames)
    assert SECRET not in json.dumps(rows, default=str) and SECRET not in json.dumps(job_rows, default=str)
    assert not any(copy.iterdir()), "nothing was written"


# --- Fix round 1 (1): a refusal after the submit cancels the run --------------------------------------------------

@pytest.mark.parametrize("code", ["comfy.invalid_request", "comfy.plan_invalid", "comfy.workflow_invalid"])
def test_a_refusal_during_the_wait_cancels_the_run_and_keeps_nothing_pending(tmp_path, code):
    """After the submit the operation exists, whatever the code (a plain ValueError in the output collection is
    comfy.invalid_request): the image is cancelled, not only forgotten."""
    from .test_job_tools_4a import Refusal
    from .test_job_tools_4b import _call

    class _WaitRefused(Service):
        def __call__(self, principal, capability, payload, timeout):
            if capability == "comfy.workflows" and payload.get("action") == "wait":
                raise Refusal(code, SECRET)
            return super().__call__(principal, capability, payload, timeout)

    records = tmp_path / "records"
    records.mkdir()
    service = _WaitRefused()
    server, copy = _plain_server(tmp_path, service, pending=records / job_tool_server.IMAGE_PENDING)
    with server:
        error, _ = _call(server)
    assert error and service.submitted and service.cancelled == service.submitted, "the run was cancelled"
    assert not (records / job_tool_server.IMAGE_PENDING).exists() and not any(copy.iterdir())


def test_a_frame_s_file_is_named_from_the_package_on_and_any_other_file_by_its_base_name():
    import agent_rocko.application_services as module
    assert _frame_file(module.__file__) == "agent_rocko/application_services.py"
    assert _frame_file(r"E:\AgentRocko\src\agent_rocko\job_tool_server.py") == "agent_rocko/job_tool_server.py"
    assert _frame_file("/opt/agent_rocko/lib/agent_rocko/sub/x.py") == "agent_rocko/sub/x.py"
    assert _frame_file("/usr/lib/python3.14/json/decoder.py") == "decoder.py" and _frame_file("<string>") == "<string>"


def test_the_other_threads_frames_of_a_busy_store_carry_no_install_path_either(tmp_path):
    """The same rule for the other threads a busy-store diagnostic lists."""
    import sqlite3
    import threading
    database, waiting, started = tmp_path / "busy.sqlite3", threading.Event(), threading.Event()

    def other_thread():
        started.set()
        waiting.wait(30)
    thread = threading.Thread(target=other_thread, daemon=True)
    thread.start()
    started.wait(30)
    holder, contender = sqlite3.connect(database, timeout=0), sqlite3.connect(database, timeout=0)
    try:
        holder.execute("CREATE TABLE fixture(value TEXT)")
        holder.commit()
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError) as caught:
            contender.execute("INSERT INTO fixture VALUES('x')")
        peers = _exception_diagnostic(caught.value)["other_threads"]
    finally:
        waiting.set()
        contender.close()
        holder.rollback()
        holder.close()
        thread.join(30)
    files = [frame["file"] for peer in peers for frame in peer["frames"]]
    assert "threading.py" in files and any(file.endswith(".py") for file in files)
    assert all(file.startswith("agent_rocko/") or "/" not in file for file in files)
