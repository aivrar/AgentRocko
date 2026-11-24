"""restartsay1: a restart wish names what it waits for (the ask's answer, status() and one row per change), an idle
ComfyUI is stopped by the restart itself once admission is closed, one with work in it still holds and is named, and
the expired row carries the last holder. The real ApplicationRestart over a real GlobalResourceBroker's snapshot; the
ComfyUI side is the real supervisor's new idle check, and a directory stand-in whose stop releases a real lease."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import application_restart
from agent_rocko.application_restart import HOLDERS, ApplicationRestart
from agent_rocko.application_services import ApplicationServiceRegistry
from agent_rocko.comfy_private_supervisor import ComfyPrivateSupervisor, ComfySupervisorDirectory
from agent_rocko.creative_resource_leases import creative_resource_request
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

INSTANCE = "launch-1794730825330547700-4242"
OWNER = "ar-instance-1"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _zero():
    return ResourceVector(0, 0, 0, 0, 0, {})


@pytest.fixture
def owner(tmp_path):
    host = tmp_path / "application-source"
    host.mkdir()
    registry = ApplicationServiceRegistry()
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3",
                                  ResourceBudget(ResourceVector(4000, 8 * 1024**3, 8, 0, 0, {}), _zero(), _zero()))
    workflow_state = dict(active_count=0, pending_count=0, cleanup_workflows=[])
    fabric = SimpleNamespace(_application_services=registry, _active_chat_cancellations={},
                             _active_chat_lock=threading.Lock(), resource_broker=broker,
                             operation_log=OperationDebugLog(tmp_path / "logs"), comfy_supervisors=None)
    workflow = SimpleNamespace(controller=SimpleNamespace(fabric=fabric), snapshot=lambda: dict(workflow_state))
    clock = Clock()
    environ = {"AGENT_ROCKO_SOURCE_UPDATE_ROOT": str(host), "AR_DISTRO_INSTANCE_ID": INSTANCE}
    restart = ApplicationRestart(workflow, environ=environ, clock=clock)
    children = []
    yield SimpleNamespace(restart=restart, host=host, registry=registry, broker=broker, workflow=workflow_state,
                          fabric=fabric, logs=tmp_path / "logs", clock=clock, children=children)
    for child in children:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def _admit(broker, kind, operation_id, *, capability="comfy.workflows"):
    request = creative_resource_request(capability_id=capability, operation_id=operation_id, workload_kind=kind,
                                        owner_instance_id=OWNER, requested=ResourceVector(100, 1024**2, 1, 0, 0, {}),
                                        submitted_at_ns=time.time_ns())
    outcome = broker.admit(request, now_ns=time.time_ns())
    assert outcome.admitted and outcome.receipt is not None, outcome.reason
    return outcome.receipt


def _bind_child(owner, receipt):
    child = subprocess.Popen(["sleep", "60"])
    owner.children.append(child)
    token = observe_process_identity(child.pid, observed_at_ns=time.time_ns()).process_start_token
    owner.broker.bind_process(receipt, pid=child.pid, process_start_token=token, now_ns=time.time_ns())
    return child, token


def _release(owner, receipt, child=None, token=None):
    if child is not None:
        child.kill()
        child.wait(timeout=5)
        owner.broker.confirm_process_stopped(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id=OWNER,
            operation_id=receipt.request.operation_id, pid=child.pid, process_start_token=token,
            now_ns=time.time_ns(), reason="test_stop")
    owner.broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id=OWNER,
                         operation_id=receipt.request.operation_id, now_ns=time.time_ns(), reason="test_release")


def _rows(logs: Path) -> list[dict]:
    path = logs / "operations.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["event_type"] == "application.restart.request"]


def _closed(registry) -> bool:
    return bool(getattr(registry, "_application_maintenance", False))


class Directory:
    """The two calls ApplicationRestart makes on ComfySupervisorDirectory; stop() releases the real lease."""

    def __init__(self, owner, receipt, child, token):
        self.owner, self.receipt, self.child, self.token = owner, receipt, child, token
        self.idle = True
        self.stops = []
        self.fail = False
        self.after_check = None
        self.asked = 0  # Fix round 1: how often ComfyUI was asked (an HTTP call per instance in the real one).

    def idle_for_restart(self):
        self.asked += 1
        found = {self.receipt.lease_id: "comfyui.studio"} if self.idle and self.receipt is not None else {}
        if self.after_check is not None:
            self.after_check()
        return found

    def stop(self, worker_id):
        self.stops.append((worker_id, _closed(self.owner.registry)))
        if self.fail:
            raise RuntimeError("stop failed")
        _release(self.owner, self.receipt, self.child, self.token)
        self.receipt = None
        return {"worker_id": worker_id, "stopped": True}


def test_the_ask_status_and_one_row_per_change_name_what_the_wish_waits_for(owner):
    owner.fabric._active_chat_cancellations[("capsule", "request")] = object()
    answer = owner.restart.request()
    assert answer == {"state": "waiting-for-idle", "last": "waiting", "waiting_for": "chat_running",
                      "workload_kind": None}, "the ask's own answer names the holder"
    assert owner.restart.scan_page() is False
    assert owner.restart.scan_page() is False
    owner.fabric._active_chat_cancellations.clear()
    owner.workflow["pending_count"] = 1
    assert owner.restart.scan_page() is False
    assert owner.restart.status()["waiting_for"] == "workflow_pending"
    owner.workflow["pending_count"] = 0
    owner.workflow["cleanup_workflows"] = ["workflow-1"]
    assert owner.restart.scan_page() is False
    owner.workflow["cleanup_workflows"] = []
    assert owner.restart.scan_page() is True
    assert owner.restart.status() == {"state": "requested", "last": "written", "waiting_for": None,
                                      "workload_kind": None}
    rows = _rows(owner.logs)
    assert [(row["outcome"], row["details"].get("waiting_for")) for row in rows] == [
        ("wanted", None), ("waiting", "chat_running"), ("waiting", "workflow_pending"),
        ("waiting", "workflow_cleanup"), ("written", None)], "one row each time the holder changes, none on repeats"
    for row in rows:
        assert set(row["details"]) <= {"word", "error_type", "waiting_for", "workload_kind"}
        assert row["details"].get("waiting_for") in (None, *HOLDERS)


def test_a_held_lease_is_named_with_its_broker_workload_kind_and_nothing_else(owner):
    receipt = _admit(owner.broker, "tts", "tts-operation-1", capability="tts.synthesize")
    assert owner.restart.request()["waiting_for"] is None, "the ask reads no broker and asks no ComfyUI"
    assert owner.restart.scan_page() is False and not _closed(owner.registry)
    assert owner.restart.status()["waiting_for"] == "resource_held"
    assert owner.restart.status()["workload_kind"] == "tts"
    waiting = [row for row in _rows(owner.logs) if row["outcome"] == "waiting"]
    assert [row["details"] for row in waiting] == [
        {"word": "restart", "error_type": None, "waiting_for": "resource_held", "workload_kind": "tts"}]
    assert "tts-operation-1" not in json.dumps(waiting), "no ids of the work, no names, no paths"
    _release(owner, receipt)
    assert owner.restart.scan_page() is True


def test_a_service_call_in_flight_and_a_checked_update_are_named(owner):
    owner.restart.request()
    owner.registry._active_invocations = 1
    assert owner.restart.scan_page() is False
    assert owner.restart.status()["waiting_for"] == "service_call"
    owner.registry._active_invocations = 0
    (owner.host / "pending.guard").write_bytes(b"x")
    assert owner.restart.scan_page() is False
    assert owner.restart.status()["waiting_for"] == "update_in_progress"


def test_an_idle_comfy_is_stopped_by_the_restart_once_admission_is_closed(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    directory = owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    answer = owner.restart.request()
    assert answer["waiting_for"] is None, "an idle ComfyUI holds nothing"
    assert owner.restart.scan_page() is True
    assert directory.stops == [("comfyui.studio", True)], "stopped once, through its stop, after admission closed"
    assert child.poll() is not None
    assert (owner.host / "restart.request").exists() and _closed(owner.registry)
    snapshot = owner.broker.snapshot()
    assert snapshot["active_count"] == 0 and snapshot["active_process_count"] == 0
    assert [(row["outcome"], row["details"].get("comfy_stopped")) for row in _rows(owner.logs)] == [
        ("wanted", None), ("comfy-stopped", 1), ("written", None)]


def test_a_comfy_with_work_in_it_holds_and_is_named_by_its_lease_kind(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    directory = owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    directory.idle = False  # Something queued or running in it.
    owner.restart.request()
    assert owner.restart.scan_page() is False
    assert owner.restart.status()["waiting_for"] == "resource_held"
    assert owner.restart.status()["workload_kind"] == "omni"
    assert directory.stops == [] and child.poll() is None and not _closed(owner.registry)


def test_a_comfy_found_busy_after_admission_closes_is_not_stopped_and_admission_reopens(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    directory = owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    owner.restart.request()
    real = owner.registry.begin_application_maintenance

    def begin_then_busy():
        closed = real()
        directory.idle = False  # A job reached its queue just before the boundary closed.
        return closed

    owner.registry.begin_application_maintenance = begin_then_busy
    assert owner.restart.scan_page() is False
    assert directory.stops == [] and child.poll() is None
    assert not _closed(owner.registry) and not (owner.host / "restart.request").exists()
    assert owner.restart.status()["waiting_for"] == "resource_held"


def test_a_comfy_stop_that_fails_is_a_holder_written_once_and_tried_again(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    directory = owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    directory.fail = True
    owner.restart.request()
    for _ in range(3):
        assert owner.restart.scan_page() is False
        assert not _closed(owner.registry) and not (owner.host / "restart.request").exists()
    assert len(directory.stops) == 3, "tried again on each scan"
    assert owner.restart.status()["waiting_for"] == "comfy_stop_failed" and owner.restart.status()["state"] == (
        "waiting-for-idle")
    rows = _rows(owner.logs)
    assert [(row["outcome"], row["level"], row["details"].get("waiting_for"), row["details"]["error_type"])
            for row in rows] == [("wanted", "INFO", None, None),
                                 ("waiting", "WARNING", "comfy_stop_failed", "RuntimeError")], "one row, not one a scan"
    directory.fail = False
    assert owner.restart.scan_page() is True
    assert [row["outcome"] for row in _rows(owner.logs)][-2:] == ["comfy-stopped", "written"]


def test_a_process_of_another_lease_still_holds_beside_an_idle_comfy(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    other = _admit(owner.broker, "tts", "tts-operation-1", capability="tts.synthesize")
    other_child, other_token = _bind_child(owner, other)
    owner.restart.request()
    assert owner.restart.scan_page() is False
    assert owner.restart.status()["waiting_for"] == "resource_held"
    assert owner.restart.status()["workload_kind"] == "tts"
    _release(owner, other, other_child, other_token)
    assert owner.restart.scan_page() is True


def test_the_expired_row_carries_the_last_holder(owner):
    owner.workflow["active_count"] = 1
    owner.restart.request()
    owner.clock.now += application_restart.WANT_SECONDS + 1
    assert owner.restart.scan_page() is False
    expired = [row for row in _rows(owner.logs) if row["outcome"] == "expired"]
    assert [row["details"] for row in expired] == [
        {"word": "restart", "error_type": None, "waiting_for": "workflow_active", "workload_kind": None}]
    assert owner.restart.status() == {"state": "idle", "last": "expired", "waiting_for": None, "workload_kind": None}


class _Lifecycle:
    def __init__(self, state):
        self.state = state

    def get(self, worker_id):
        return None if self.state is None else SimpleNamespace(state=self.state, generation=1)


def _supervisor(state="ready", receipt=True):
    supervisor = object.__new__(ComfyPrivateSupervisor)
    supervisor.worker_id = "comfyui.studio"
    supervisor.lifecycle = _Lifecycle(state)
    supervisor._resource_receipt = SimpleNamespace(lease_id="lease-1") if receipt else None
    supervisor._snapshot = None
    supervisor.configuration = SimpleNamespace(port=8188)
    return supervisor


@pytest.mark.parametrize("case, expected", [
    ("idle", "lease-1"), ("running", None), ("pending", None), ("busy", None), ("starting", None),
    ("absent", None), ("no_lease", None), ("unreadable", None)])
def test_the_supervisor_says_idle_only_when_ready_with_an_empty_queue(monkeypatch, case, expected):
    queue = {"queue_running": [], "queue_pending": []}
    if case == "running":
        queue["queue_running"] = [[1, "prompt-1"]]
    if case == "pending":
        queue["queue_pending"] = [[2, "prompt-2"]]

    def read_queue(client):
        if case == "unreadable":
            raise OSError("refused")
        return queue

    monkeypatch.setattr("agent_rocko.comfy_private_supervisor.ComfyPrivateApiClient.queue", read_queue)
    state = {"busy": "busy", "starting": "starting", "absent": None}.get(case, "ready")
    assert _supervisor(state, receipt=case != "no_lease").idle_for_restart() == expected


def test_the_directory_lists_idle_instances_and_none_while_one_starts(monkeypatch):
    monkeypatch.setattr("agent_rocko.comfy_private_supervisor.ComfyPrivateApiClient.queue",
                        lambda client: {"queue_running": [], "queue_pending": []})
    directory = object.__new__(ComfySupervisorDirectory)
    import threading
    directory._lock = threading.RLock()
    directory._starting = 0
    directory._supervisors = {"comfyui.studio": _supervisor(), "comfyui.busy": _supervisor("busy")}
    assert directory.idle_for_restart() == {"lease-1": "comfyui.studio"}
    directory._starting = 1
    assert directory.idle_for_restart() == {}


def test_comfy_is_never_asked_at_ask_time_nor_while_a_cheap_holder_holds(owner):
    receipt = _admit(owner.broker, "omni", "comfy-instance-1")
    child, token = _bind_child(owner, receipt)
    directory = owner.fabric.comfy_supervisors = Directory(owner, receipt, child, token)
    owner.fabric._active_chat_cancellations[("other", "request")] = object()
    assert owner.restart.request()["waiting_for"] == "chat_running"
    for _ in range(3):
        assert owner.restart.scan_page() is False
    owner.fabric._active_chat_cancellations.clear()
    owner.workflow["active_count"] = 1
    for _ in range(3):
        assert owner.restart.scan_page() is False
    assert directory.asked == 0, "no HTTP call while a chat or a workflow holds"
    owner.workflow["active_count"] = 0
    assert owner.restart.scan_page() is True
    assert directory.asked == 2, "asked once before admission closes and once after"


def test_comfy_is_not_asked_when_no_lease_of_its_kind_is_left(owner):
    owner.fabric.comfy_supervisors = directory = Directory(owner, None, None, None)
    receipt = _admit(owner.broker, "tts", "tts-operation-1", capability="tts.synthesize")
    owner.restart.request()
    assert owner.restart.scan_page() is False and owner.restart.status()["workload_kind"] == "tts"
    _release(owner, receipt)
    assert owner.restart.scan_page() is True
    assert directory.asked == 0, "nothing of ComfyUI's kind held: never asked"


def test_the_asking_turn_is_this_turn_and_any_other_running_turn_is_chat_running(owner):
    owner.fabric._active_chat_cancellations[("rocko", "ask-1")] = object()
    assert owner.restart.request(asked_by="rocko")["waiting_for"] == "this_turn"
    owner.fabric._active_chat_cancellations[("helper", "task-1")] = object()
    assert owner.restart.scan_page() is False and owner.restart.status()["waiting_for"] == "chat_running"
    del owner.fabric._active_chat_cancellations[("helper", "task-1")]
    owner.workflow["active_count"] = 1
    assert owner.restart.scan_page() is False and owner.restart.status()["waiting_for"] == "workflow_active", (
        "a real other holder is named before this turn")
    owner.workflow["active_count"] = 0
    assert owner.restart.scan_page() is False and owner.restart.status()["waiting_for"] == "this_turn"
    owner.fabric._active_chat_cancellations.clear()  # The asking turn ends.
    assert owner.restart.scan_page() is True
    assert [row["details"].get("waiting_for") for row in _rows(owner.logs) if row["outcome"] == "waiting"] == [
        "this_turn", "chat_running", "workflow_active", "this_turn"]


def test_an_ask_from_the_page_names_a_running_turn_as_chat_running(owner):
    owner.fabric._active_chat_cancellations[("rocko", "ask-1")] = object()
    assert owner.restart.request()["waiting_for"] == "chat_running"
    assert owner.restart.request(asked_by="")["waiting_for"] == "chat_running"


def test_the_service_passes_the_asking_capsule_and_nothing_for_a_person(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, \
        build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestrator_fabric import _fabric
    fabric = _fabric(tmp_path)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    asked = []
    fabric.application_restart = SimpleNamespace(request=lambda check=False, asked_by=None: asked.append(asked_by) or {})
    for principal in ("capsule/rocko", "user"):
        context = ApplicationServiceContext("restart", ApplicationPrincipal.internal(principal, ("self-build:manage",)))
        assert services.invoke("self_build.application_update", context, {"action": "restart"}).status == 200
    assert asked == ["rocko", None]


FAKE_COMFY = r'''import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser(add_help=False)
parser.add_argument("--listen", default="127.0.0.1")
parser.add_argument("--port", type=int, required=True)
args, _unknown = parser.parse_known_args()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return
    def do_GET(self):
        value = {"/system_stats": {"devices": [{"name": "cpu-fixture", "vram_total": 0}]},
                 "/object_info": {"SaveImage": {"input": {}}}, "/models": [],
                 "/queue": {"queue_running": [], "queue_pending": []}}.get(self.path)
        if value is None:
            self.send_response(404)
            self.end_headers()
            return
        content = json.dumps(value).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

ThreadingHTTPServer((args.listen, args.port), Handler).serve_forever()
'''


def test_the_real_directory_stop_ends_the_process_and_releases_the_lease_before_it_returns(owner, tmp_path):
    """The real ComfyPrivateSupervisor over a fake ComfyUI process (its own /queue says empty), held in a real
    ComfySupervisorDirectory, asked and stopped by the restart through the directory's own idle_for_restart and stop."""
    from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration
    from .test_comfy_private_supervisor import _authorities, _managed_port
    comfy = tmp_path / "comfy"
    source = comfy / "comfy-source"
    source.mkdir(parents=True)
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(comfy)
    gib = 1024**3
    broker = GlobalResourceBroker(comfy / "resources.sqlite3", ResourceBudget(
        ResourceVector(4000, 8 * gib, 16, gib, gib, {}), ResourceVector(100, gib // 4, 1, 0, 0, {}),
        ResourceVector(100, gib // 4, 1, 0, 0, {})))
    owner.fabric.resource_broker = broker
    supervisor = ComfyPrivateSupervisor(
        ComfyLaunchConfiguration(instance_id="fixture", port=_managed_port(), gpu_uuids=(), vram_budget_mb_by_gpu={},
                                 cpu_memory_mb=1024, vram_mode="cpu", preview_method="none"),
        source_root=source, data_root=comfy / "state", cache_root=comfy / "cache", log_root=comfy / "logs",
        containment=containment, lifecycle=lifecycle, resource_broker=broker, python_executable=sys.executable,
        startup_timeout_seconds=10, require_linux=False)
    directory = ComfySupervisorDirectory(source_root=source, state_root=comfy / "directory", cache_root=comfy / "dcache",
                                         log_root=comfy / "dlogs", containment=containment, lifecycle=lifecycle,
                                         python_executable=sys.executable, resource_broker=broker, require_linux=False)
    supervisor.start()
    try:
        process = supervisor._process
        assert broker.snapshot()["active_count"] == 1 and broker.snapshot()["active_process_count"] == 1
        directory._supervisors[supervisor.worker_id] = supervisor  # As its own start() keeps it.
        owner.fabric.comfy_supervisors = directory
        assert owner.restart.request()["waiting_for"] is None
        assert owner.restart.scan_page() is True, "the final check after the stop found nothing held"
        # stop() returned only after the process was reaped, its binding confirmed stopped and the lease released.
        assert process.poll() is not None and containment.active() == ()
        snapshot = broker.snapshot()
        assert snapshot["active_count"] == 0 and snapshot["active_process_count"] == 0
        assert [row["outcome"] for row in _rows(owner.logs)] == ["wanted", "comfy-stopped", "written"]
    finally:
        supervisor.stop()
