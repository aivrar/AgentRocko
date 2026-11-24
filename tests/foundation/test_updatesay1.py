"""updatesay1: a queued checked update names what it waits for (status() and one row per change), the same tokens as the
plain restart plus origin_turn_running; an idle ComfyUI holds nothing and is stopped by the update once admission is
closed, one with work in it holds. The real ApplicationSourceUpdates (the existing fixture) over a real
GlobalResourceBroker; the ComfyUI side is a directory stand-in whose stop releases the real lease."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import application_restart, application_source_update
from agent_rocko.application_source_update import HOLDERS
from agent_rocko.creative_resource_leases import creative_resource_request
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

from .test_application_source_update import updates  # noqa: F401  (the existing fixture)
from tests.packaging.test_application_source_update import installed  # noqa: F401

OWNER = "ar-instance-1"
ORIGIN = dict(kind='user_message', stream_id='source-stream', event_id='source-event', event_hash='a' * 64,
              capsule_id='rocko')


def _zero():
    return ResourceVector(0, 0, 0, 0, 0, {})


@pytest.fixture
def queued(updates, tmp_path):
    owner, context, host, _installation, _ = updates
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3",
                                  ResourceBudget(ResourceVector(4000, 8 * 1024**3, 8, 0, 0, {}), _zero(), _zero()))
    workflow = dict(active_count=0, pending_count=0, cleanup_workflows=[])
    fabric = owner.fabric
    fabric.resource_broker = broker
    fabric.operation_log = OperationDebugLog(tmp_path / "logs")
    fabric._active_chat_lock = threading.Lock()
    fabric.comfy_supervisors = None
    owner.workflow.snapshot = lambda: dict(workflow)
    assert owner.request(context, 'candidate-one', 'checkpoint-one')['state'] == 'queued'
    children = []
    yield SimpleNamespace(owner=owner, host=host, broker=broker, workflow=workflow, fabric=fabric,
                          registry=fabric._application_services, logs=tmp_path / "logs", children=children)
    for child in children:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def _admit(broker, kind, operation_id):
    request = creative_resource_request(capability_id="comfy.workflows", operation_id=operation_id, workload_kind=kind,
                                        owner_instance_id=OWNER, requested=ResourceVector(100, 1024**2, 1, 0, 0, {}),
                                        submitted_at_ns=time.time_ns())
    outcome = broker.admit(request, now_ns=time.time_ns())
    assert outcome.admitted and outcome.receipt is not None, outcome.reason
    return outcome.receipt


def _bind_child(q, receipt):
    child = subprocess.Popen(["sleep", "60"])
    q.children.append(child)
    token = observe_process_identity(child.pid, observed_at_ns=time.time_ns()).process_start_token
    q.broker.bind_process(receipt, pid=child.pid, process_start_token=token, now_ns=time.time_ns())
    return child, token


def _release(q, receipt, child=None, token=None):
    if child is not None:
        child.kill()
        child.wait(timeout=5)
        q.broker.confirm_process_stopped(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id=OWNER,
            operation_id=receipt.request.operation_id, pid=child.pid, process_start_token=token,
            now_ns=time.time_ns(), reason="test_stop")
    q.broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id=OWNER,
                     operation_id=receipt.request.operation_id, now_ns=time.time_ns(), reason="test_release")


def _rows(logs: Path) -> list[dict]:
    path = logs / "operations.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["event_type"] == "application.update.waiting"]


def _waiting(q):
    return [(row["outcome"], row["details"].get("waiting_for"), row["details"].get("workload_kind"))
            for row in _rows(q.logs)]


def _holder(q):
    waiting = q.owner.status().get('waiting_for')
    return None if waiting is None else (waiting['holder'], waiting['workload_kind'])


def _closed(registry) -> bool:
    return bool(getattr(registry, "_application_maintenance", False))


class Directory:
    """The two calls the update makes on ComfySupervisorDirectory; stop() releases the real lease."""

    def __init__(self, q, receipt, child, token):
        self.q, self.receipt, self.child, self.token = q, receipt, child, token
        self.idle = True
        self.stops = []
        self.fail = False
        self.asked = 0

    def idle_for_restart(self):
        self.asked += 1
        return {self.receipt.lease_id: "comfyui.studio"} if self.idle and self.receipt is not None else {}

    def stop(self, worker_id):
        self.stops.append((worker_id, _closed(self.q.registry)))
        if isinstance(self.fail, BaseException):
            raise self.fail
        if self.fail:
            raise RuntimeError("stop failed")
        _release(self.q, self.receipt, self.child, self.token)
        self.receipt = None
        return {"worker_id": worker_id, "stopped": True}


def test_the_tokens_are_the_restart_s_word_for_word_plus_the_origin_turn():
    assert HOLDERS == application_restart.HOLDERS + ("origin_turn_running",)


def test_each_check_names_its_holder_in_status_with_one_row_per_change(queued):
    q = queued
    q.fabric._active_chat_cancellations['other-chat'] = object()
    q.owner.scan_page()
    q.owner.scan_page()
    assert _holder(q) == ('chat_running', None)
    q.fabric._active_chat_cancellations.clear()
    for token, key, value in (("workflow_active", "active_count", 1), ("workflow_pending", "pending_count", 1),
                              ("workflow_cleanup", "cleanup_workflows", ["wf"])):
        q.workflow.update(active_count=0, pending_count=0, cleanup_workflows=[])
        q.workflow[key] = value
        q.owner.scan_page()
        assert _holder(q) == (token, None)
    q.workflow.update(active_count=0, pending_count=0, cleanup_workflows=[])
    receipt = _admit(q.broker, "tts", "op-tts")
    q.owner.scan_page()
    q.owner.scan_page()
    assert _holder(q) == ("resource_held", "tts") and not (q.host / 'pending.guard').exists()
    assert q.owner.status()['waiting_for']['resource_holds'] == 1, "the existing counts stay"
    _release(q, receipt)
    q.owner.scan_page()
    assert q.owner.status()['state'] == 'restarting' and 'waiting_for' not in q.owner.status()
    assert _waiting(q) == [("waiting", "chat_running", None), ("waiting", "workflow_active", None),
                           ("waiting", "workflow_pending", None), ("waiting", "workflow_cleanup", None),
                           ("waiting", "resource_held", "tts")], "one row per change, never one per scan"


def test_a_service_call_in_flight_is_named(queued):
    q = queued
    q.registry._active_invocations = 1
    q.owner.scan_page()
    assert _holder(q) == ("service_call", None) and not _closed(q.registry)
    q.registry._active_invocations = 0
    q.owner.scan_page()
    assert q.owner.status()['state'] == 'restarting'


def _with_origin(q, monkeypatch, events):
    row = q.owner._load()
    row['origin'] = ORIGIN
    q.owner._save(row)
    monkeypatch.setattr(q.owner, '_origin', lambda row: (SimpleNamespace(capsule_id='rocko'),
                                                          SimpleNamespace(stream_id='source-stream',
                                                                          correlation_id='turn-1')))
    real = q.fabric.event_store
    monkeypatch.setattr(q.fabric, 'event_store', SimpleNamespace(
        acquire_execution_lease=real.acquire_execution_lease,
        read_correlation=lambda stream, correlation: tuple(SimpleNamespace(event_type=name) for name in events)))


def test_the_turn_that_asked_is_origin_turn_running_and_another_turn_is_chat_running(queued, monkeypatch):
    q = queued
    events = []
    _with_origin(q, monkeypatch, events)
    q.fabric._active_chat_cancellations[('rocko', 'turn-1')] = object()
    q.owner.scan_page()
    assert _holder(q) == ("origin_turn_running", None)
    q.fabric._active_chat_cancellations[('other', 'turn-9')] = object()
    q.owner.scan_page()
    assert _holder(q) == ("chat_running", None)
    q.fabric._active_chat_cancellations.clear()
    q.owner.scan_page()
    assert _holder(q) == ("origin_turn_running", None), "not running, not ended either"
    events.append('model.execution.completed')
    q.owner.scan_page()
    assert q.owner.status()['state'] == 'restarting'


def test_an_idle_comfy_is_stopped_by_the_update_once_admission_is_closed(queued):
    q = queued
    receipt = _admit(q.broker, "omni", "op-comfy")
    child, token = _bind_child(q, receipt)
    directory = Directory(q, receipt, child, token)
    q.fabric.comfy_supervisors = directory
    q.owner.scan_page()
    assert directory.stops == [("comfyui.studio", True)], "stopped through the supervisor, admission closed"
    assert child.poll() is not None and q.owner.status()['state'] == 'restarting'
    assert [row["outcome"] for row in _rows(q.logs)] == ["comfy-stopped"]


def test_a_comfy_with_work_in_it_holds_and_is_named_by_its_lease_kind(queued):
    q = queued
    receipt = _admit(q.broker, "omni", "op-comfy")
    child, token = _bind_child(q, receipt)
    directory = Directory(q, receipt, child, token)
    directory.idle = False
    q.fabric.comfy_supervisors = directory
    q.owner.scan_page()
    assert _holder(q) == ("resource_held", "omni") and directory.stops == [] and child.poll() is None
    assert not (q.host / 'pending.guard').exists() and not _closed(q.registry)


def test_a_comfy_stop_that_fails_is_a_holder_written_once_and_tried_again(queued):
    q = queued
    receipt = _admit(q.broker, "omni", "op-comfy")
    child, token = _bind_child(q, receipt)
    directory = Directory(q, receipt, child, token)
    directory.fail = True
    q.fabric.comfy_supervisors = directory
    q.owner.scan_page()
    q.owner.scan_page()
    assert _holder(q) == ("comfy_stop_failed", None) and len(directory.stops) == 2
    assert not _closed(q.registry), "admission reopened"
    rows = _rows(q.logs)
    assert [(row["outcome"], row["details"]["waiting_for"], row["details"]["error_type"], row["level"])
            for row in rows] == [("waiting", "comfy_stop_failed", "RuntimeError", "WARNING")]
    directory.fail = False
    q.owner.scan_page()
    assert q.owner.status()['state'] == 'restarting'


def test_another_lease_with_its_process_beside_an_idle_comfy_holds_as_resource_held(queued):
    # Fix round 1 (4a): process_held alone (an active process with no active or cleanup_required lease) is not
    # something the broker leaves: release refuses a lease with an active process, an expired one with a process
    # goes cleanup_required. The branch stays as a guard; no test claims it.
    q = queued
    comfy = _admit(q.broker, "omni", "op-comfy")
    child, token = _bind_child(q, comfy)
    other = _admit(q.broker, "tts", "op-tts")
    _bind_child(q, other)
    directory = Directory(q, comfy, child, token)
    q.fabric.comfy_supervisors = directory
    q.owner.scan_page()
    assert _holder(q) == ("resource_held", "tts") and directory.stops == []


def test_comfy_is_not_asked_while_a_cheap_holder_holds_nor_with_no_lease_of_its_kind(queued):
    q = queued
    receipt = _admit(q.broker, "omni", "op-comfy")
    directory = Directory(q, receipt, None, None)
    q.fabric.comfy_supervisors = directory
    q.workflow["active_count"] = 1
    q.owner.scan_page()
    assert directory.asked == 0
    q.workflow["active_count"] = 0
    _release(q, receipt)
    tts = _admit(q.broker, "tts", "op-tts")
    q.owner.scan_page()
    assert directory.asked == 0 and _holder(q) == ("resource_held", "tts")
    _release(q, tts)


# --- Fix round 1 ------------------------------------------------------------------------------------------------------

class _Interrupted(BaseException):
    """Not an Exception: scan_page's catch does not hold it."""


class _Broker:
    """The real broker; one call raises once admission is closed (fix round 1 (2))."""

    def __init__(self, q, failing):
        self.real, self.q, self.failing = q.broker, q, failing

    def __getattr__(self, name):
        value = getattr(self.real, name)
        if name == self.failing:
            def call(*args, **kwargs):
                if _closed(self.q.registry):
                    raise RuntimeError(name + " failed")
                return value(*args, **kwargs)
            return call
        return value


@pytest.mark.parametrize("where", ["snapshot", "process_bindings", "stop"])
def test_anything_raised_after_begin_reopens_admission_and_the_update_waits(queued, where):
    q = queued
    if where != "snapshot":
        receipt = _admit(q.broker, "omni", "op-comfy")
        child, token = _bind_child(q, receipt)
        directory = Directory(q, receipt, child, token)
        q.fabric.comfy_supervisors = directory
        if where == "stop":
            directory.fail = _Interrupted()
    if where != "stop":
        q.fabric.resource_broker = _Broker(q, where)
    if where == "stop":
        with pytest.raises(_Interrupted):
            q.owner.scan_page()
        assert directory.stops == [("comfyui.studio", True)], "it raised after begin"
    else:
        q.owner.scan_page()
        assert q.owner.failure.startswith("RuntimeError")
    assert not _closed(q.registry), "admission reopened"
    assert q.owner.status()['state'] == 'queued' and not (q.host / 'pending.guard').exists()


def test_a_holder_appearing_after_begin_reopens_admission_and_is_named(queued, monkeypatch):
    q = queued
    real = q.registry.begin_application_maintenance

    def begin():
        taken = real()
        q.fabric._active_chat_cancellations[('other', 'turn-9')] = object()  # A turn admitted just before the close.
        return taken
    monkeypatch.setattr(q.registry, 'begin_application_maintenance', begin)
    q.owner.scan_page()
    assert _holder(q) == ("chat_running", None) and not _closed(q.registry)
    assert not (q.host / 'pending.guard').exists()


def test_a_lease_needing_cleanup_holds_with_its_kind(queued):
    q = queued
    receipt = _admit(q.broker, "tts", "op-tts")
    _bind_child(q, receipt)
    q.broker.recover_expired(now_ns=receipt.expires_at_ns + 1)
    q.owner.scan_page()
    assert _holder(q) == ("resource_cleanup", "tts") and not _closed(q.registry)


def test_an_activity_on_an_idle_comfy_holds_as_activity_held(queued):
    q = queued
    receipt = _admit(q.broker, "omni", "op-comfy")
    q.broker.bind_activity(receipt, activity_kind="provider_request", activity_id="comfy-activity",
                           now_ns=time.time_ns())
    directory = Directory(q, receipt, None, None)
    q.fabric.comfy_supervisors = directory
    q.owner.scan_page()
    assert _holder(q) == ("activity_held", None) and directory.stops == [] and not _closed(q.registry)


def test_a_cancelled_asking_turn_cancels_the_update(queued, monkeypatch):
    q = queued
    _with_origin(q, monkeypatch, ['model.execution.cancelled'])
    q.owner.scan_page()
    assert q.owner._load()['state'] == 'cancelled' and not _closed(q.registry)
    assert not (q.host / 'pending.guard').exists()


def test_the_real_directory_stop_ends_comfy_and_the_update_restarts(queued, tmp_path):
    """The real ComfyPrivateSupervisor over a fake ComfyUI process (its own /queue says empty), in a real
    ComfySupervisorDirectory, asked and stopped by the update through the directory's own idle_for_restart and stop."""
    from agent_rocko.comfy_private_supervisor import (ComfyLaunchConfiguration, ComfyPrivateSupervisor,
                                                      ComfySupervisorDirectory)
    from .test_comfy_private_supervisor import _authorities, _managed_port
    from .test_restartsay1 import FAKE_COMFY
    q = queued
    comfy = tmp_path / "comfy"
    source = comfy / "comfy-source"
    source.mkdir(parents=True)
    (source / "main.py").write_text(FAKE_COMFY, encoding="utf-8")
    containment, lifecycle = _authorities(comfy)
    gib = 1024**3
    broker = GlobalResourceBroker(comfy / "resources.sqlite3", ResourceBudget(
        ResourceVector(4000, 8 * gib, 16, gib, gib, {}), ResourceVector(100, gib // 4, 1, 0, 0, {}),
        ResourceVector(100, gib // 4, 1, 0, 0, {})))
    q.fabric.resource_broker = broker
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
        q.fabric.comfy_supervisors = directory
        q.owner.scan_page()
        assert q.owner.status()['state'] == 'restarting' and (q.host / 'pending.guard').exists()
        assert process.poll() is not None and containment.active() == ()
        snapshot = broker.snapshot()
        assert snapshot["active_count"] == 0 and snapshot["active_process_count"] == 0
        assert [row["outcome"] for row in _rows(q.logs)] == ["comfy-stopped"]
    finally:
        supervisor.stop()
