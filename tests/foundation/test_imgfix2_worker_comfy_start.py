"""imgfix2 (road line 4, after vme-media-52): a worker's image tool starts ComfyUI when none is running (A), the
worker is told to make the picture with it (B), and the spin of that run is closed (C): the prompt says AR makes the
patch, a fix round may remove a file its own step added, and a fix round that changes nothing twice ends blocked.

The image call runs through a real child process (the real bridge on the real socket); ComfyUI's start is a stand-in
service (no model, no GPU load). The workflow's end is the real OrchestrationWorkflowController._finish. The start's
Full auto check is also run against the real TaskExecutionAuthorization (fix round 7)."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import job_tool_server as tools
from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, HarnessSettingsStore, defaults, person_only_values
from agent_rocko.job_tool_server import JobToolServer

from .test_cli_job_phase2 import _outcome, area  # noqa: F401  (area: the fixture)
from .test_job_tools_4a import PLAN, PNG, Refusal, Service, _client, _image, _tool
from .test_model_settings_path_guard import manager, save
from .test_orchestration_workflow_runtime import _clear
from .test_task_execution_authorization import PROMPT, USER, grant, task  # noqa: F401  (task: the fixture)
from .test_workflow_task_requirements import create_from_user

WORKFLOW = "wf-media-1"
OTHER = "wf-media-2"
GPU = {"uuid": "GPU-11111111-2222-3333-4444-555555555555", "name": "RTX 3060", "vram_free_mb": 11000,
       "budget_mb": 9952}


class StartService(Service):
    """Service from 4a plus comfy.manage start: no instance until a start; the start takes `delay` seconds, and
    `during` (when given) runs while it is under way."""

    def __init__(self, delay=0.0, start_error=None, during=None, **options):
        super().__init__(instances=[], **options)
        self.delay, self.start_error, self.during, self.started = delay, start_error, during, []

    def __call__(self, principal, capability, payload, timeout):
        if capability == "comfy.manage" and payload.get("action") == "start":
            with self.lock:
                self.principals.add(principal)
                self.calls.append((capability, "start"))
                self.started.append(payload)
            if self.during is not None:
                self.during()
            time.sleep(self.delay)
            if self.start_error is not None:
                raise self.start_error
            self.instances.append("comfy-a")
            return {"status": "ready", "instance": {"instance_id": "comfy-a"}, "gpu_taken": GPU}
        return super().__call__(principal, capability, payload, timeout)


class Registry:
    """AR's registry for the stops: answers each stop from `answers` in turn (then ok)."""

    def __init__(self, *answers):
        self.stopped, self.answers = [], list(answers)

    def definition(self, capability):
        return SimpleNamespace(required_scopes=())

    def invoke(self, capability, context, payload):
        assert capability == "comfy.manage" and payload["action"] == "stop"
        self.stopped.append((payload["instance_id"], context.principal.principal_id))
        code = self.answers.pop(0) if self.answers else None
        return SimpleNamespace(ok=code is None, error_code=code)


@pytest.fixture
def fabric(tmp_path, monkeypatch):
    rows = []
    monkeypatch.setattr(fab, "_tool_row", lambda kind, row: rows.append((kind, dict(row))))
    monkeypatch.setattr(fab, "_free_port", lambda listed: 18390)  # The pool probe binds 127.0.0.1 (no net here).
    state = tmp_path / "state"
    state.mkdir()
    return SimpleNamespace(state_root=str(state), rows=rows, _application_services=Registry())


def _authorize(asked, full_auto=True):
    def authorize(capability, action, operation, payload):
        asked.append((capability, action))
        return full_auto
    return authorize


def _server(tmp_path, service, starter, authorize, rows):
    copy, run = tmp_path / "copy", tmp_path / "run"
    copy.mkdir(exist_ok=True)
    run.mkdir(exist_ok=True)
    start, claim = starter if starter is not None else (None, None)
    return JobToolServer(run / "tools.sock", capsule_id="job-capsule-1", copy=copy, deadline=time.monotonic() + 120,
                         service=service, authorize=authorize, record=lambda kind, row: rows.append((kind, row)),
                         start_comfy=start, claim_comfy=claim)


def _record(fabric_, workflow=WORKFLOW):
    return fab._read_started(fab._comfy_started_path(fabric_, workflow))


def _owned(fabric_, workflow=WORKFLOW):
    return _record(fabric_, workflow)["instances"]


def _stops(fabric_):
    return [row for kind, row in fabric_.rows if kind == fab.COMFY_STOP_ROW]


# A: the image tool starts ComfyUI ------------------------------------------------------------------------------------

def test_a_real_child_finds_no_comfyui_ar_starts_it_and_the_image_is_made_and_saved(tmp_path, fabric):
    asked, rows, service = [], [], StartService(delay=0.2)
    authorize = _authorize(asked)
    starter = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service)
    with _server(tmp_path, service, starter, authorize, rows) as server:
        client = _client(server)
        try:
            error, nodes = _tool(client, "image_nodes", {"query": "KSampler"})
            error2, words = _image(client)
        finally:
            client.close()
    assert not error and json.loads(nodes)["nodes"][0]["class_type"] == "KSampler"
    assert not error2 and words.startswith("Saved a PNG image"), words
    assert (tmp_path / "copy" / "images" / "hero.png").read_bytes() == PNG
    # One start, by the job's capsule, checked by Full auto before it was asked, naming no card; then the submit.
    assert asked == [("comfy.manage", "start"), ("comfy.workflows", "submit")]
    assert service.calls.count(("comfy.manage", "start")) == 1 and service.principals == {"capsule/job-capsule-1"}
    start, = service.started
    assert start["dry_run"] is False and set(start["configuration"]) == {"instance_id", "port"}
    assert start["configuration"]["instance_id"].startswith(fab.JOB_COMFY_PREFIX)
    # The instance is the workflow's: in its record before the start was asked, named by the job's capsule.
    owned, = _owned(fabric)
    assert owned["instance_id"] == start["configuration"]["instance_id"]
    assert owned["started_by"] == "capsule/job-capsule-1"
    started, = [row for kind, row in fabric.rows if kind == fab.COMFY_START_ROW]
    assert started["outcome"] == "ready" and started["started_by"] == "worker"
    assert started["gpu_name"] == "RTX 3060" and started["budget_mb"] == 9952  # Which card and its budget.
    assert "port" not in started  # Fix round (7): no address in a row a model reads.
    assert [row.get("comfy_start") for kind, row in rows] == ["started", None]  # The nodes call started it.


def test_the_image_keeps_its_full_time_after_a_start(tmp_path, fabric, monkeypatch):
    asked, rows, service = [], [], StartService(delay=6.0)
    monkeypatch.setattr(tools, "CALL_LIMIT_SECONDS", 4.0)  # Shorter than the start: the image clock starts after it.
    authorize = _authorize(asked)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            error, words = _image(client)
        finally:
            client.close()
    assert not error, words
    assert rows[-1][1]["comfy_start"] == "started" and rows[-1][1]["start_seconds"] >= 6.0


def test_two_jobs_racing_the_start_make_one_start_and_the_second_waits_for_it(fabric):
    service = StartService(delay=1.0)
    asked = []
    authorize = _authorize(asked)
    results, stop = {}, threading.Event()

    def job(name):
        start, _ = fab.comfy_starter(fabric, "capsule-" + name, WORKFLOW, authorize, service)
        find = lambda: next(iter(service.instances), None)
        results[name] = start(30.0, find, stop)

    threads = [threading.Thread(target=job, args=(name,)) for name in ("one", "two")]
    for thread in threads:
        thread.start()
        time.sleep(0.2)
    for thread in threads:
        thread.join(30)
    assert sorted(results.values()) == [("comfy-a", "started"), ("comfy-a", "waited")]
    assert len(service.started) == 1 and asked == [("comfy.manage", "start")]


def test_after_the_lock_a_bound_already_spent_asks_nothing_more(fabric):
    # Fix round (4): the bound is looked at once the lock is taken, before find() and before the list call.
    service, looked = StartService(), []
    start, _ = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, _authorize([]), service)
    assert start(0.0, lambda: looked.append(1), threading.Event()) == (None, "time_up")
    assert looked == [] and service.calls == []


def test_with_the_setting_off_the_tool_answers_as_before_and_starts_nothing(tmp_path, fabric):
    store = HarnessSettingsStore(Path(fabric.state_root))
    store.save({**defaults(), fab.COMFY_START_SETTING: False}, expected_revision=0, command_id="off", actor_id="t")
    asked, rows, service = [], [], StartService()
    authorize = _authorize(asked)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            image = _image(client)
        finally:
            client.close()
    assert image == (True, tools.NOT_RUNNING)
    assert service.started == [] and asked == [] and _owned(fabric) == []


def test_without_full_auto_the_start_is_not_asked_and_nothing_is_recorded(tmp_path, fabric):
    asked, rows, service = [], [], StartService()
    authorize = _authorize(asked, full_auto=False)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            image = _image(client)
        finally:
            client.close()
    assert image == (True, tools.NEEDS_FULL_AUTO)
    assert asked == [("comfy.manage", "start")] and service.started == [] and _owned(fabric) == []


def test_a_start_that_fails_is_said_plainly_and_stays_in_the_record_for_the_workflows_end(tmp_path, fabric):
    asked, rows, service = [], [], StartService(start_error=Refusal("comfy.no_gpu_free", "No GPU has room"))
    authorize = _authorize(asked)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            image = _image(client)
        finally:
            client.close()
    assert image == (True, tools.NO_GPU_FREE)
    assert len(_owned(fabric)) == 1  # Written before the start: the workflow's end stops it if it came up anyway.
    failed, = [row for kind, row in fabric.rows if kind == fab.COMFY_START_ROW]
    assert failed["outcome"] == "failed" and failed["code"] == "no_gpu_free"


def test_no_workflow_no_start_offered():
    assert fab.comfy_starter(SimpleNamespace(state_root="/nowhere"), "c", None, None, None) is None


def test_the_jobs_authorize_hook_checks_the_start_as_a_real_comfy_manage_invocation(monkeypatch):
    from agent_rocko import mediated_tool_builtin
    made = []
    monkeypatch.setattr(mediated_tool_builtin, "mediated_tool_invocation_for_binding",
                        lambda **kwargs: made.append(kwargs) or kwargs)
    context = SimpleNamespace(operation_id="op-1", attempt=1, workload=SimpleNamespace(
        request=SimpleNamespace(workload_id="edit")), receipt=SimpleNamespace(lease_id="lease-1", fencing_token=3))
    fabric_ = SimpleNamespace(task_execution_authority=SimpleNamespace(authorize=lambda invocation: invocation),
                              _application_services=object())
    authorize, _ = fab.job_tool_hooks(fabric_, (context, object()), "job-capsule-1")
    good = {"action": "start", "configuration": {"instance_id": "job-comfy-1", "port": 18390}, "dry_run": False}
    operation = "job-comfy-start-" + "a" * 32
    assert authorize("comfy.manage", "start", operation, good) is True
    assert made[-1]["tool_id"] == "application.comfy.manage" and made[-1]["invocation_id"] == operation
    assert json.loads(made[-1]["arguments"]["payload_json"]) == good  # The check is given all of it.
    count = len(made)
    for bad_operation, bad in [("job-image-" + "a" * 32, good), (operation, {**good, "dry_run": True}),
                               (operation, {**good, "extra": 1}), (operation, {**good, "action": "stop"})]:
        assert authorize("comfy.manage", "start", bad_operation, bad) is False
    assert authorize("comfy.manage", "stop", operation, good) is False
    assert len(made) == count  # None of those reached the check.


@pytest.mark.parametrize("revoked", [False, True])
def test_the_start_passes_the_real_full_auto_check_and_a_revoked_grant_refuses_it(task, monkeypatch, revoked):
    # Fix round (7): the real TaskExecutionAuthorization decides, with a real Full auto grant from the user's request
    # and a real running step's lease and fence. Only the routing binding is a stand-in (the invocation is built as
    # the scenario's own tests build one, with its invocation_sha256).
    from agent_rocko import mediated_tool_builtin
    scenario, runtime, authority = task
    grant(task)
    create_from_user(scenario, runtime, PROMPT)

    def invocation(**values):
        kept = {key: value for key, value in values.items() if key not in ("binding", "tool_version", "created_at_ns")}
        digest = hashlib.sha256((values["operation_id"] + values["workload_id"]
                                 + values["arguments"]["payload_json"]).encode()).hexdigest()
        return SimpleNamespace(**kept, invocation_sha256=digest)
    monkeypatch.setattr(mediated_tool_builtin, "mediated_tool_invocation_for_binding", invocation)
    original, answers = scenario.worker.reply, []

    def worker(document):
        if document["assignment"]["workload_id"] == "wa" and not answers:
            operation_id = scenario.controller.read(scenario.workflow_id)["current_operation_id"]
            snapshot = scenario.fabric._operation_authority(operation_id).snapshot()
            step = next(w for w in snapshot.workloads if w.workload_id == "wa")
            context = SimpleNamespace(operation_id=operation_id, attempt=step.attempt, workload=SimpleNamespace(
                request=SimpleNamespace(workload_id=step.workload_id)), receipt=SimpleNamespace(
                lease_id=step.lease_id, fencing_token=step.fencing_token))
            authorize, _ = fab.job_tool_hooks(SimpleNamespace(task_execution_authority=authority,
                                                              _application_services=object()),
                                              (context, object()), "w1")
            if revoked:
                authority.revoke(USER, capsule_id="rocko", request_id="requirements-user")
            payload = {"action": "start", "configuration": {"instance_id": "job-comfy-" + "1" * 16, "port": 18390},
                       "dry_run": False}
            answers.append(authorize("comfy.manage", "start", "job-comfy-start-" + "c" * 32, payload))
        return original(document)

    scenario.worker.reply = worker
    scenario.run()
    _clear(scenario.broker)
    assert answers == [not revoked]  # Revoked: False, which the tool answers as needs_full_auto.


# The workflow's end stops what this path started, on every way out ---------------------------------------------------

def _finish(fabric_, status, reason):
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    finished = []
    snapshot = {"workflow_id": WORKFLOW, "revision": 3, "config": {"policy": {}}}
    journal = SimpleNamespace(snapshot=lambda: snapshot,
                              finish=lambda s, r, command_id: finished.append((s, r)))
    owner = SimpleNamespace(fabric=fabric_, _marks_left=lambda config, kept=False: [],
                            _save_job_report=lambda *args, **kwargs: None, _extend_root=lambda *args: None,
                            read=lambda workflow_id: workflow_id)
    OrchestrationWorkflowController._finish(owner, journal, status, reason)
    return finished


@pytest.mark.parametrize("status,reason", [("accepted", "reviews_accepted_untested"),
                                           ("blocked", "no_progress:no_change:edit"),
                                           ("cancelled", "user_cancelled")])  # The Stop's way out.
def test_the_workflows_end_stops_only_the_comfyui_its_workers_started(fabric, status, reason):
    registry = fabric._application_services
    fab._write_started(fab._comfy_started_path(fabric, WORKFLOW), {"workflow_id": WORKFLOW, "instances": [
        {"instance_id": "job-comfy-0123456789abcdef", "started_by": "capsule/w"},
        {"instance_id": "rocko-own", "started_by": "capsule/rocko"}]})  # Not this path's: never stopped.
    assert _finish(fabric, status, reason) == [(status, reason)]
    assert registry.stopped == [("job-comfy-0123456789abcdef", "host/workflow-end")]
    assert _record(fabric)["ended"] == status and _owned(fabric) == []  # Marked ended: its jobs start nothing more.
    stop, = _stops(fabric)
    assert stop == {"outcome": "stopped", "started_by": "worker", "stopped_by": "workflow_end:" + status}


def test_a_start_that_finishes_after_the_workflow_ended_is_stopped_by_the_starter_itself(fabric):
    # Fix round (1): Stop ends the workflow while the start runs; the supervisor does not know the id yet, so the end
    # takes it as gone. The starter, reading its record after the start, stops what it started.
    registry = fabric._application_services = Registry("comfy.instance_unknown")
    service = StartService(during=lambda: fab.stop_workflow_comfy(fabric, WORKFLOW, "cancelled"))
    start, _ = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, _authorize([]), service)
    assert start(30.0, lambda: None, threading.Event()) == (None, "stopped")
    started_id = service.started[0]["configuration"]["instance_id"]
    assert registry.stopped == [(started_id, "host/workflow-end"), (started_id, "host/workflow-end")]
    assert [row["stopped_by"] for row in _stops(fabric)] == ["workflow_end:cancelled", "start_after_end"]
    assert _owned(fabric) == [] and _record(fabric)["ended"] == "cancelled"


def test_a_row_lost_during_the_start_of_a_live_workflow_is_named_again_and_used(fabric):
    # Fix round 1 (the auditor's hole): the record lost its row while the start ran, but the workflow did not end.
    record = fab._comfy_started_path(fabric, WORKFLOW)
    service = StartService(during=lambda: record.unlink())  # The record is lost; nothing ended.
    start, _ = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, _authorize([]), service)
    assert start(30.0, lambda: None, threading.Event()) == ("comfy-a", "started")
    started_id = service.started[0]["configuration"]["instance_id"]
    assert [row["instance_id"] for row in _owned(fabric)] == [started_id]  # Named again: its end will stop it.
    assert "ended" not in _record(fabric) and fabric._application_services.stopped == [] and _stops(fabric) == []
    assert [row["outcome"] for kind, row in fabric.rows if kind == fab.COMFY_START_ROW] == ["ready"]


def test_a_stop_that_comes_after_the_check_and_before_the_start_starts_nothing(fabric):
    # Fix round (1): the stop and the bound are looked at once more right before the start is asked.
    stop, service = threading.Event(), StartService()

    def authorize(capability, action, operation, payload):
        stop.set()  # The job is stopped while its start is being checked.
        return True
    start, _ = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, authorize, service)
    assert start(30.0, lambda: None, stop) == (None, "stopped")
    assert service.started == [] and _owned(fabric) == []


def test_a_job_that_finds_another_workflows_instance_under_the_lock_names_it_too(fabric):
    instance = "job-comfy-" + "c" * 16
    start, _ = fab.comfy_starter(fabric, "job-capsule-2", OTHER, _authorize([]), StartService())
    assert start(30.0, lambda: instance, threading.Event()) == (instance, "found")
    assert [row["instance_id"] for row in _owned(fabric, OTHER)] == [instance]


def test_a_job_of_a_workflow_that_already_ended_starts_nothing(fabric):
    fab.stop_workflow_comfy(fabric, WORKFLOW, "cancelled")  # Ended before its job asked for a start.
    asked, service = [], StartService()
    start, _ = fab.comfy_starter(fabric, "job-capsule-1", WORKFLOW, _authorize(asked), service)
    assert start(30.0, lambda: None, threading.Event()) == (None, "stopped")
    assert asked == [] and service.calls == []  # No Full auto effect used, nothing asked.


def test_a_failed_stop_stays_in_the_ended_record_and_a_later_workflows_end_retries_it(fabric):
    # Fix round (2): _finish runs once per workflow; the retry is every later end and every later start.
    fabric._application_services = Registry("comfy.lifecycle_failed")
    fab._write_started(fab._comfy_started_path(fabric, WORKFLOW), {"workflow_id": WORKFLOW, "instances": [
        {"instance_id": "job-comfy-0123456789abcdef"}]})
    assert fab.stop_workflow_comfy(fabric, WORKFLOW, "blocked") == 0
    assert len(_owned(fabric)) == 1 and _record(fabric)["ended"] == "blocked"
    assert fab.stop_workflow_comfy(fabric, OTHER, "accepted") == 0  # Another workflow's end: the sweep stops it.
    assert _owned(fabric) == [] and [row["outcome"] for row in _stops(fabric)] == ["failed", "stopped"]
    assert _stops(fabric)[-1]["stopped_by"] == "retry:blocked"


def test_a_failed_stop_is_retried_at_a_later_start(fabric):
    fabric._application_services = Registry("comfy.lifecycle_failed")
    fab._write_started(fab._comfy_started_path(fabric, WORKFLOW), {"workflow_id": WORKFLOW, "instances": [
        {"instance_id": "job-comfy-0123456789abcdef"}]})
    fab.stop_workflow_comfy(fabric, WORKFLOW, "blocked")
    service = StartService()
    start, _ = fab.comfy_starter(fabric, "job-capsule-2", OTHER, _authorize([]), service)
    assert start(30.0, lambda: "comfy-a", threading.Event()) == ("comfy-a", "found")
    assert _owned(fabric) == [] and _stops(fabric)[-1] == {"outcome": "stopped", "started_by": "worker",
                                                           "stopped_by": "retry:blocked"}


def test_an_instance_another_live_workflow_uses_is_kept_until_the_last_one_ends(tmp_path, fabric):
    # Fix round (3): workflow B's job finds A's instance running and uses it: B's record names it too. A's end
    # leaves it (kept_in_use); B's end stops it.
    instance = "job-comfy-" + "a" * 16
    fab._write_started(fab._comfy_started_path(fabric, WORKFLOW), {"workflow_id": WORKFLOW, "instances": [
        {"instance_id": instance, "started_by": "capsule/a"}]})
    class Named(StartService):  # 4a's stand-in answers for "comfy-a" only: this one lists A's id instead.
        def __call__(self, principal, capability, payload, timeout):
            if payload.get("instance_id") == instance:
                payload = {**payload, "instance_id": "comfy-a"}
            return super().__call__(principal, capability, payload, timeout)
    asked, rows, service = [], [], Named()
    service.instances.append(instance)
    authorize = _authorize(asked)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", OTHER, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            error, words = _tool(client, "image_nodes", {"query": "KSampler"})  # Same instance step as the image.
        finally:
            client.close()
    assert not error, words
    assert [row["instance_id"] for row in _owned(fabric, OTHER)] == [instance]
    registry = fabric._application_services
    fab.stop_workflow_comfy(fabric, WORKFLOW, "accepted")
    assert registry.stopped == [] and _stops(fabric)[-1]["outcome"] == "kept_in_use"
    fab.stop_workflow_comfy(fabric, OTHER, "accepted")
    assert registry.stopped == [(instance, "host/workflow-end")] and _stops(fabric)[-1]["outcome"] == "stopped"


def test_a_job_whose_workflow_ended_may_not_use_a_running_instance(tmp_path, fabric):
    fab.stop_workflow_comfy(fabric, OTHER, "cancelled")
    asked, rows, service = [], [], StartService()
    service.instances.append("job-comfy-" + "b" * 16)
    authorize = _authorize(asked)
    with _server(tmp_path, service, fab.comfy_starter(fabric, "job-capsule-1", OTHER, authorize, service),
                 authorize, rows) as server:
        client = _client(server)
        try:
            image = _image(client)
        finally:
            client.close()
    assert image == (True, tools.STOPPED) and asked == []


# The setting is an ordinary one: the person and a model's request may change it --------------------------------------

def test_a_models_request_sets_the_setting_and_it_is_no_person_only_setting(tmp_path):
    assert fab.COMFY_START_SETTING not in PERSON_ONLY_SETTINGS
    assert fab.COMFY_START_SETTING not in person_only_values({**defaults(), fab.COMFY_START_SETTING: False})
    m = manager(tmp_path)
    before = m.harness_settings.snapshot()
    off = save(m, {**defaults(), fab.COMFY_START_SETTING: False}, before["revision"], "model-off", model=True)
    assert off["saved"]["settings"][fab.COMFY_START_SETTING] is False
    assert fab.worker_comfy_starts(SimpleNamespace(state_root=str(tmp_path))) is False  # Read at the call.
    on = save(m, {**defaults(), fab.COMFY_START_SETTING: True}, off["saved"]["revision"], "model-on", model=True)
    assert on["saved"]["settings"][fab.COMFY_START_SETTING] is True
    with pytest.raises(Exception):
        save(m, {**defaults(), fab.COMFY_START_SETTING: "yes"}, on["saved"]["revision"], "bad", model=True)


def test_the_setting_is_on_by_default(tmp_path):
    assert fab.worker_comfy_starts(SimpleNamespace(state_root=str(tmp_path))) is True


# B and C1: what the worker is told -----------------------------------------------------------------------------------

def test_the_worker_is_told_to_make_the_picture_with_the_tool_and_that_ar_makes_the_patch():
    words = fab._worker_prompt("Make a page with a hero picture.", editable=["index.html"], deletable=(),
                               open_task=True, test=None, base="b", last=None, files={}, images=True)
    assert fab.IMAGE_TOOLS_LINE in words and "not by hand and not with code" in fab.IMAGE_TOOLS_LINE
    assert "AR starts ComfyUI" in fab.IMAGE_TOOLS_LINE
    assert fab.PATCH_IS_AR_LINE in words and "do not write a patch or diff file" in fab.PATCH_IS_AR_LINE
    plain = fab._worker_prompt("x", editable=["a.py"], deletable=(), open_task=False, test=None, base="b",
                               last=None, files={})
    assert fab.PATCH_IS_AR_LINE in plain and fab.IMAGE_TOOLS_LINE not in plain
    assert "not by hand and not with code" in tools._IMAGE["description"]
    assert "AR starts it first" in tools._IMAGE["description"]


# C2: a fix round may remove a file its own step added, while it is as the step left it ------------------------------

def _capture_removal(tmp_path, monkeypatch, own_added, project_sha="sha-nested.patch"):
    from agent_rocko import workspace_file_edits
    copy, records = tmp_path / "copy", tmp_path / "records"
    copy.mkdir()
    records.mkdir()
    (records / "diff.names").write_bytes(b"D\0nested.patch\0")
    writes = []
    monkeypatch.setattr(workspace_file_edits, "read_file", lambda authority, fabric, experiment_id, path, **_: {
        "exists": True, "sha256": project_sha, "content": "diff --git a/x b/x\n"})
    monkeypatch.setattr(workspace_file_edits, "write_file", lambda authority, fabric, experiment_id, path, *,
                        principal_id, expected_sha256, content: writes.append((path, content)) or {"sha256": None})
    task_ = {"options": {"experiment_id": "e", "editable_paths": ["index.html"], "deletable_paths": []}}
    got = fab.capture(SimpleNamespace(workspace_experiments=None), experiment_id="e", principal_id="capsule/w",
                      copy=copy, records=records, workspace_task=task_, own_added=own_added)
    return got, writes


def test_a_fix_round_removes_a_file_its_own_earlier_round_added_though_not_deletable(tmp_path, monkeypatch):
    got, writes = _capture_removal(tmp_path, monkeypatch, {"nested.patch": "sha-nested.patch"})
    assert writes == [("nested.patch", None)] and [row["path"] for row in got["included"]] == ["nested.patch"]


def test_without_that_the_removal_is_left_out_as_before(tmp_path, monkeypatch):
    got, writes = _capture_removal(tmp_path, monkeypatch, {})
    assert writes == [] and [row["path"] for row in got["outside"]] == ["nested.patch"]


def test_a_file_changed_since_the_step_added_it_is_not_removed(tmp_path, monkeypatch):
    # Fix round (5): someone else's change since the step's last capture: the file stays, with a plain reason.
    got, writes = _capture_removal(tmp_path, monkeypatch, {"nested.patch": "sha-nested.patch"}, project_sha="other")
    outside, = got["outside"]
    assert writes == [] and outside["path"] == "nested.patch" and "changed after this step added it" in outside["reason"]


def test_a_file_whose_capture_record_holds_no_hash_is_not_removed(tmp_path, monkeypatch):
    got, writes = _capture_removal(tmp_path, monkeypatch, {"nested.patch": None})
    outside, = got["outside"]
    assert writes == [] and "holds no hash" in outside["reason"]


def test_own_added_reads_the_steps_earlier_rounds_of_this_workflow_only_with_the_last_hash(tmp_path):
    records = tmp_path / "r1"
    records.mkdir()
    (records / fab.CAPTURE_RECORD).write_text(json.dumps({"included": [
        {"path": "nested.patch", "change": "added"}, {"path": "index.html", "change": "modified"}],
        "written": [{"path": "nested.patch", "sha256": "s1"}, {"path": "index.html", "sha256": "s2"}]}))
    current = {"workflow": WORKFLOW}
    state = {"runs": [{"workflow": WORKFLOW, "records": str(records)},
                      {"workflow": "another", "captured": {"included": [{"path": "theirs.png", "change": "added"}],
                                                           "written": [{"path": "nested.patch", "sha256": "x"}]}},
                      {"workflow": WORKFLOW, "captured": {"included": [{"path": "hero.png", "change": "added"}],
                                                          "written": [{"path": "nested.patch", "sha256": "s3"}]}},
                      current]}
    assert fab._own_added(state, current, WORKFLOW) == {"nested.patch": "s3", "hero.png": None}
    assert fab._own_added(state, current, None) == {}


# C3: a fix round that changes nothing ----------------------------------------------------------------------------------

REVIEW = {"workload_id": "edit", "kind": "repairable", "detail": "The page has no hero picture."}
TEST = {"workload_id": "edit", "kind": "repairable", "detail": "Host test check ended failed, return code 1. x"}


def _seam(area_, monkeypatch, outcomes, prompts):
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.adapter, cli.row = SimpleNamespace(root=area_ / "state"), SimpleNamespace(provider_name="codex"), {
        "id": "codex"}
    cli.run_job = lambda job, *, cancellation=None: job(cli.adapter, cancellation)

    def run_cli_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, tmp_files):
        prompts.append(prompt)
        return outcomes.pop(0)(Path(copy), Path(job_root))

    monkeypatch.setattr(cli_job_runner, "run_cli_job", run_cli_job)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (area_ / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)
    monkeypatch.setattr(fab, "_job_settings", lambda cli: cli_job_runner.JobSettings())
    monkeypatch.setattr(fab, "capture", lambda *args, **kwargs: {"included": [], "outside": []})
    monkeypatch.setattr(fab, "_result", lambda *args, **kwargs: "the step's result")
    options = {"experiment_id": "exp-1", "editable_paths": ["app.py"]}
    fabric_ = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
        assignment_context=lambda capsule_id, original: {"state": "active", "options": options}))
    context = {"original_request": {"origin": "stand-in"}, "workflow_id": WORKFLOW, "blocking_findings": []}
    run = lambda: fab.run_worker(fabric_, executor=cli, capsule_id="w1", spec={"workload_id": "edit"},
                                 request=SimpleNamespace(request_id="r"), prompt="Do it.",
                                 workspace_task={"options": options}, workflow_context=context)
    return run, context


def _changed(copy, root):
    outcome = _outcome(root, ok=True, patch=b"diff --git a/app.py b/app.py\n")
    (Path(outcome.records) / "diff.names").write_bytes(b"M\0app.py\0")
    return outcome


_EMPTY = lambda copy, root: _outcome(root, ok=True)


def test_a_fix_round_that_changes_nothing_twice_ends_the_step_blocked_without_another_review(area, monkeypatch):
    from agent_rocko.model_failure_steps import next_step
    prompts = []
    run, context = _seam(area, monkeypatch, [_changed, _EMPTY, _EMPTY], prompts)
    assert run() == "the step's result"  # Round 1 changed app.py.
    context["blocking_findings"] = [REVIEW, {**REVIEW, "workload_id": "another-step"}]
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()  # Round 2, given the review's finding: empty, one more run told so, empty again.
    assert stopped.value.code == fab.NO_CHANGE and next_step(fab.NO_CHANGE) is None
    told = fab.nothing_changed_line(("review",))
    assert len(prompts) == 3 and told not in prompts[1] and told in prompts[2]
    assert "the review findings" in told and "the failed test" not in told
    from agent_rocko.provider_failure_receipts import PROVIDER_FAILURE_CODES
    assert fab.NO_CHANGE in PROVIDER_FAILURE_CODES  # So the step's reason is executor_error:worker_no_change.


def test_the_extra_runs_words_fit_a_failed_test(area, monkeypatch):
    prompts = []
    run, context = _seam(area, monkeypatch, [_changed, _EMPTY, _changed], prompts)
    run()
    context["blocking_findings"] = [TEST]
    assert run() == "the step's result" and len(prompts) == 3  # The extra run changed something: on to review.
    assert fab.nothing_changed_line(("test",)) in prompts[2] and "the failed test" in prompts[2]
    clash = {**REVIEW, "detail": fab.CLASH_HEAD + "Files ..."}
    assert fab._findings_given({"blocking_findings": [clash, TEST]}, "edit") == ["clash", "test"]


def test_an_empty_run_given_no_open_findings_is_no_fix_round_and_is_returned_as_before(area, monkeypatch):
    # Fix round (6): an earlier finished run is no proof of a fix round; only a run given open findings counts.
    prompts = []
    run, context = _seam(area, monkeypatch, [_changed, _EMPTY], prompts)
    run()
    context["blocking_findings"] = [{**REVIEW, "workload_id": "another-step"}]  # Findings for another step only.
    assert run() == "the step's result" and len(prompts) == 2


def test_a_first_round_that_changes_nothing_is_returned_as_before(area, monkeypatch):
    prompts = []
    run, _ = _seam(area, monkeypatch, [_EMPTY], prompts)
    assert run() == "the step's result" and len(prompts) == 1


def test_the_workflow_blocks_a_no_change_step_as_no_progress_and_recovery_does_not_retry_it():
    from agent_rocko import orchestration_workflow as ow
    owner = SimpleNamespace(_receipt_matches=lambda *args: True)
    saved = {"operation": {"workloads": [{"workload_id": "edit", "state": "failed",
                                          "failure_reason": "executor_error:worker_no_change"}]}, "outputs": {}}
    entry = {"workloads": [{"workload_id": "edit", "role": "worker"}]}
    with pytest.raises(ow._Blocked, match="^no_progress:no_change:edit$"):
        ow.OrchestrationWorkflowController._assess(owner, [], entry, saved, {})
    from agent_rocko.cli_job_fabric import _REASON_WORDS
    assert "changed nothing twice" in _REASON_WORDS[fab.NO_CHANGE]


def test_no_change_reads_as_its_own_cause_and_is_never_tried_on_another_route():
    from agent_rocko.model_failure_steps import next_step
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    from agent_rocko.workflow_failure_recovery import NotRecoverable, WorkflowFailureRecovery
    assert next_step(fab.NO_CHANGE) is None
    cause = RecursiveOperationSupervisor._failure_cause(
        SimpleNamespace(_emit=None), fab.OwnToolsError(fab.NO_CHANGE, "x"), run_id="r", workload_id="w")
    assert cause == fab.NO_CHANGE
    spec = {"workload_id": "edit", "role": "worker"}
    with pytest.raises(NotRecoverable, match="worker_no_change_blocks"):
        WorkflowFailureRecovery.plan(SimpleNamespace(), {"policy": {"failure_recovery": {}}},
                                     {"context": {"original_workloads": [spec]}, "workloads": [spec]},
                                     {"operation": {"workloads": [{"workload_id": "edit", "state": "failed",
                                                                   "failure_reason": "executor_error:worker_no_change"}]}},
                                     [])
