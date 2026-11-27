"""Current handler ownership is independent of retained chat history.

Executors are local test doubles; no model server or deployed GUI is involved.
"""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.harness_bootstrap import HarnessBootstrap
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import (
    ModelExecutionCancelled,
    ModelExecutionResult,
    ModelRoute,
)
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import (
    build_orchestrator_application_service_bindings,
)
from agent_rocko.orchestrator_fabric import OrchestratorFabric


ROOT = Path(__file__).resolve().parents[2]


class _Executor:
    def __init__(self, provider_id, model, output, port):
        self.route = ModelRoute(provider_id, f"http://127.0.0.1:{port}/v1", model)
        self.output = output
        self.requests = []

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        return ModelExecutionResult(
            request_id=request.request_id,
            provider_id=self.route.provider_id,
            endpoint_origin=self.route.endpoint_origin,
            requested_model=self.route.model,
            observed_model=self.route.model,
            privacy=self.route.privacy,
            content=self.output,
            finish_reason="stop",
            usage=None,
            started_at_ns=1,
            completed_at_ns=2,
            latency_ms=1,
            time_to_first_token_ms=None,
            stream_event_count=0,
            response_sha256=hashlib.sha256(self.output.encode()).hexdigest(),
        )


class _GatedExecutor(_Executor):
    def __init__(self, outcome):
        super().__init__("worker.test", "worker-model", "bounded test answer", 18001)
        self.outcome = outcome
        self.entered = threading.Event()
        self.release = threading.Event()
        self.executions = 0

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.executions += 1
        self.entered.set()
        if not self.release.wait(15):
            raise RuntimeError("test executor gate timed out")
        if self.outcome == "cancelled":
            assert cancellation is not None and cancellation.is_set()
            raise ModelExecutionCancelled()
        if self.outcome == "failed":
            raise RuntimeError("test executor failure")
        return super().execute(
            request, cancellation=cancellation, on_stream_event=on_stream_event
        )


def _fabric(tmp_path, worker=None, *, enabled=True):
    worker = worker or _Executor("worker.test", "worker-model", "answer", 18001)
    state = tmp_path / "state"
    harness = None
    if enabled:
        runtime = ModelHarnessRuntime(
            HarnessEventStore(state / "harness" / "events.sqlite3"),
            worker,
            reviewer=_Executor("reviewer.test", "reviewer-model", "review", 18002),
            artifact_root=state / "harness" / "artifacts",
        )
        harness = HarnessBootstrap(runtime, ROOT)
    fabric = OrchestratorFabric(
        state_root=state,
        source_root=ROOT,
        build_id="test",
        instance_id="test",
        resource_broker=None,
        harness=harness,
        operation_log=OperationDebugLog(tmp_path / "logs"),
    )
    return fabric, worker


def _disk_bytes(root):
    # Exclusive Windows locks under state/harness/harness-execution-locks/*.lock
    # are compared by size/mtime_ns; every other regular file keeps payload bytes.
    snapshot = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.endswith("-shm"):  # SQLite's reader marks, not stored data. A read updates them.
            continue
        if (
            path.parent.relative_to(root).as_posix()
            == "state/harness/harness-execution-locks"
            and path.suffix == ".lock"
        ):
            info = path.stat()
            snapshot[relative] = (info.st_size, info.st_mtime_ns)
        else:
            snapshot[relative] = path.read_bytes()
    return snapshot


def _run_chat(fabric, result, errors):
    try:
        result.append(fabric.chat(
            capsule_id="rocko", request_id="gated-chat", prompt="A bounded test prompt."
        ))
    except Exception as error:
        errors.append(error)


@pytest.mark.parametrize("outcome", ["completed", "cancelled", "failed"])
def test_owned_activity_through_actual_handler_cleanup(tmp_path, outcome):
    worker = _GatedExecutor(outcome)
    fabric, _ = _fabric(tmp_path, worker)
    result, errors = [], []
    thread = threading.Thread(target=_run_chat, args=(fabric, result, errors))
    thread.start()
    try:
        assert worker.entered.wait(10), "chat did not reach the fake executor"
        activity = fabric.chat_activity(capsule_id="rocko")
        assert set(activity) == {
            "schema_version", "capsule_id", "session_id", "active_requests",
            "stream_sequence",
        }
        assert type(activity["stream_sequence"]) is int
        assert activity["stream_sequence"] >= 0
        assert activity["schema_version"] == 1
        assert activity["capsule_id"] == "rocko"
        assert activity["session_id"] == fabric._chat_capsule("rocko").session.session_id
        assert activity["active_requests"] == [{"request_id": "gated-chat", "status": "working"}]
        activity["active_requests"][0]["status"] = "detached"
        assert fabric.chat_activity(capsule_id="rocko")["active_requests"][0]["status"] == "working"
        if outcome == "cancelled":
            cancelled = fabric.cancel_chat(capsule_id="rocko", request_id="gated-chat")
            assert cancelled["accepted"] is True
            assert fabric.chat_activity(capsule_id="rocko")["active_requests"] == [
                {"request_id": "gated-chat", "status": "stopping"}
            ]
        # The executor is gated, so activity reads cannot race completion.
        before = _disk_bytes(tmp_path)
        for _ in range(3):
            fabric.chat_activity(capsule_id="rocko")
        assert _disk_bytes(tmp_path) == before
        assert worker.executions == 1
    finally:
        worker.release.set()
        thread.join(15)
        assert not thread.is_alive(), "chat thread did not finish"
    if outcome == "completed":
        assert len(result) == 1
        assert errors == []
    elif outcome == "cancelled":
        assert result == []
        assert len(errors) == 1 and isinstance(errors[0], ModelExecutionCancelled)
    else:
        assert result == []
        assert len(errors) == 1 and str(errors[0]) == "test executor failure"
    assert fabric.chat_activity(capsule_id="rocko")["active_requests"] == []


def test_pre_enqueue_exception_releases_real_registration(tmp_path, monkeypatch):
    fabric, worker = _fabric(tmp_path)
    observed = []

    def fail_prepare(*, capsule, request_id, prompt):
        observed.append(fabric.chat_activity(capsule_id=capsule.capsule_id))
        raise ValueError("test pre-enqueue failure")

    monkeypatch.setattr(fabric, "_prepare_chat_mailbox", fail_prepare)
    with pytest.raises(ValueError, match="test pre-enqueue failure"):
        fabric.chat(capsule_id="rocko", request_id="before-enqueue", prompt="Test prompt.")
    assert observed[0]["active_requests"] == [
        {"request_id": "before-enqueue", "status": "working"}
    ]
    assert fabric.chat_activity(capsule_id="rocko")["active_requests"] == []
    assert worker.requests == []


def test_empty_activity_without_harness_is_read_only(tmp_path):
    fabric, worker = _fabric(tmp_path, enabled=False)
    expected = fabric.chat_activity(capsule_id="rocko")
    assert expected["active_requests"] == []
    before = _disk_bytes(tmp_path)
    for _ in range(3):
        assert fabric.chat_activity(capsule_id="rocko") == expected
    assert _disk_bytes(tmp_path) == before
    assert worker.requests == []


def test_snapshot_filter_sort_detachment_and_overflow(tmp_path):
    """Synthetic ownership rows test snapshot bounds, not execution evidence."""
    fabric, worker = _fabric(tmp_path)
    stopping = threading.Event()
    stopping.set()
    with fabric._active_chat_lock:
        assert not fabric._active_chat_cancellations
        fabric._active_chat_cancellations.update({
            ("rocko", "z-request"): threading.Event(),
            ("rocko", "a-request"): stopping,
            ("another-capsule", "hidden-request"): threading.Event(),
        })
    try:
        first = fabric.chat_activity(capsule_id="rocko")
        assert first["active_requests"] == [
            {"request_id": "a-request", "status": "stopping"},
            {"request_id": "z-request", "status": "working"},
        ]
        first["active_requests"].clear()
        assert len(fabric.chat_activity(capsule_id="rocko")["active_requests"]) == 2
        with fabric._active_chat_lock:
            for index in range(62):
                fabric._active_chat_cancellations[("rocko", f"request-{index:03}")] = threading.Event()
        assert len(fabric.chat_activity(capsule_id="rocko")["active_requests"]) == 64
        with fabric._active_chat_lock:
            fabric._active_chat_cancellations[("rocko", "overflow")] = threading.Event()
        with pytest.raises(ValueError, match="exceeds 64"):
            fabric.chat_activity(capsule_id="rocko")
    finally:
        with fabric._active_chat_lock:
            fabric._active_chat_cancellations.clear()
    assert worker.requests == []


def test_unknown_capsule_and_content_permission(tmp_path):
    fabric, _ = _fabric(tmp_path)
    with pytest.raises((KeyError, ValueError)):
        fabric.chat_activity(capsule_id="missing-chat-capsule")
    with pytest.raises(PermissionError):
        fabric.require_capsule_permission(
            principal_id="operator-one", capsule_id="rocko", permission="read_content"
        )
    fabric.require_capsule_permission(
        principal_id="user", capsule_id="rocko", permission="read_content"
    )


def test_new_instance_does_not_advertise_another_instances_handler(tmp_path):
    """An unresolved durable turn alone does not establish local ownership."""
    worker = _GatedExecutor("completed")
    fabric, _ = _fabric(tmp_path, worker)
    result, errors = [], []
    thread = threading.Thread(target=_run_chat, args=(fabric, result, errors))
    thread.start()
    try:
        assert worker.entered.wait(10)
        assert fabric.chat_activity(capsule_id="rocko")["active_requests"]
        reopened, reopened_worker = _fabric(tmp_path)
        assert reopened.chat_activity(capsule_id="rocko")["active_requests"] == []
        assert reopened_worker.requests == []
        # The original handler has not completed despite the other empty snapshot.
        assert thread.is_alive()
        assert result == []
        assert fabric.chat_activity(capsule_id="rocko")["active_requests"]
    finally:
        worker.release.set()
        thread.join(15)
        assert not thread.is_alive(), "chat thread did not finish"
    assert errors == []
    assert len(result) == 1


def test_short_completed_chat_changes_sequence_between_idle_polls(tmp_path):
    fabric, worker = _fabric(tmp_path)
    before = fabric.chat_activity(capsule_id="rocko")
    assert before["active_requests"] == []
    assert type(before["stream_sequence"]) is int
    assert before["stream_sequence"] >= 0
    assert worker.requests == []

    # The entire real handler runs between polls using the fake executor.
    fabric.chat(
        capsule_id="rocko", request_id="short-chat", prompt="A short test answer."
    )
    assert len(worker.requests) == 1
    after = fabric.chat_activity(capsule_id="rocko")
    assert after["active_requests"] == []
    assert type(after["stream_sequence"]) is int
    assert after["stream_sequence"] > before["stream_sequence"]
    assert after["session_id"] == before["session_id"]

    # A sequence change prompts canonical reads; it does not assert success.
    transcript = fabric.transcript(capsule_id="rocko", limit=50)
    disk_before = _disk_bytes(tmp_path)
    for _ in range(3):
        assert fabric.chat_activity(capsule_id="rocko") == after
    assert _disk_bytes(tmp_path) == disk_before
    assert fabric.transcript(capsule_id="rocko", limit=50) == transcript
    assert len(worker.requests) == 1


def test_chat_activity_application_service_reads_and_rejections(tmp_path):
    fabric, worker = _fabric(tmp_path)
    services = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric)
    )

    def invoke(request_id, payload, *, principal="user"):
        return services.invoke(
            "orchestrators.read",
            ApplicationServiceContext(
                request_id,
                ApplicationPrincipal.internal(principal, ("orchestrators:read",)),
            ),
            payload,
        )

    payload = {"action": "chat_activity", "capsule_id": "rocko"}
    expected = fabric.chat_activity(capsule_id="rocko")
    allowed = invoke("activity-user", payload)
    assert allowed.ok
    assert allowed.as_dict()["result"] == expected
    assert set(allowed.as_dict()["result"]) == {
        "schema_version", "capsule_id", "session_id", "active_requests",
        "stream_sequence",
    }

    denied = invoke("activity-denied", payload, principal="operator-one")
    assert denied.status == 403
    assert not denied.ok
    malformed = invoke("activity-extra-field", {**payload, "unexpected": 1})
    assert malformed.status == 400
    assert not malformed.ok

    capabilities = invoke("activity-capabilities", {"action": "capabilities"})
    assert capabilities.ok
    assert "chat_activity" in capabilities.as_dict()["result"]["actions"]
    assert "chat_work_activity" in capabilities.as_dict()["result"]["actions"]
    extended = invoke("activity-with-team", {**payload, "action": "chat_work_activity"})
    assert extended.ok
    assert extended.as_dict()["result"] == {
        **expected, "schema_version": 2,
        "first_chat_available": False,
        "delegated_work": {"state": "unconfirmed", "workflows": []},
    }
    assert invoke("team-denied", {**payload, "action": "chat_work_activity"},
                  principal="operator-one").status == 403
    assert invoke("team-extra", {**payload, "action": "chat_work_activity", "unexpected": 1}).status == 400
    assert worker.requests == []
