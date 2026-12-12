"""Bounded private observations never submit jobs or import their output bytes."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict
from .test_comfy_api import WORKFLOW, _server
from .test_comfy_workflow_runtime import _runtime


def start(runtime):
    return runtime.submit(WORKFLOW, operation_id="wait-owned", owner_id="operator-one", idempotency_key="wait-request")


def invoke(runtime, **kwargs):
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext("wait-test", ApplicationPrincipal.internal("operator-one", ("comfy:invoke",)), **kwargs)
    return registry, context


def test_wait_observes_completion_without_import_then_explicit_refresh_collects(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        saved = start(runtime)
        state.job = {"job": {"status": "completed", "prompt_id": "prompt-runtime"}}
        state.history["prompt-runtime"] = {"status": {"completed": True}, "outputs": {
            "2": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}}}
        original = ComfyPrivateApiClient.stream_output
        monkeypatch.setattr(ComfyPrivateApiClient, "stream_output", lambda *a, **k: pytest.fail("Wait must not import outputs"))
        registry, context = invoke(runtime)
        response = registry.invoke("comfy.workflows", context, {"action": "wait", "operation_id": "wait-owned"})
        assert response.ok, response.error_message
        result = response.result
        assert result["reason"] == "terminal" and result["refresh_required"] is True
        assert result["observation"]["state"] == "completed" and result["polls"] == 1
        assert result["operation"]["state"] == "active"
        assert result["operation"]["source_revision"] == saved.source_revision
        assert not result["operation"]["jobs"][0]["output_artifact_ids"]
        assert state.prompt_count == 1
        monkeypatch.setattr(ComfyPrivateApiClient, "stream_output", original)
        assert runtime.refresh("wait-owned").state == "completed"
    # Durable terminal replay works with the private server closed.
    result = runtime.wait("wait-owned")
    assert result["polls"] == 0 and result["refresh_required"] is False
    assert result["operation"]["jobs"][0]["output_artifact_ids"]


def test_wait_timeout_and_missing_prompt_are_honest_without_durable_writes(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        saved = start(runtime)
        state.job = {}  # Old job API shape: consult exact history/queue.
        result = runtime.wait("wait-owned", timeout_seconds=1, poll_interval_seconds=1)
        assert result["reason"] == "timeout" and result["polls"] == 1
        assert result["observation"]["state"] == "active"
        assert result["operation"]["source_revision"] == saved.source_revision
        state.running = []
        result = runtime.wait("wait-owned")
        assert result["reason"] == "indeterminate" and not result["refresh_required"]
        assert result["polls"] == 1 and state.prompt_count == 1


def test_failure_evidence_overrides_completion_flag_in_wait_and_refresh(tmp_path):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
        state.job = {}
        state.history["prompt-runtime"] = {"status": {"completed": True, "status_str": "error"}, "outputs": {}}
        result = runtime.wait("wait-owned")
        assert result["reason"] == "terminal" and result["observation"]["state"] == "failed"
        assert result["refresh_required"] is True
        assert runtime.refresh("wait-owned").state == "failed"


@contextmanager
def stalled_server():
    entered, release = threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            entered.set()
            release.wait(5)
            try:
                self.send_response(200)
                self.send_header("Content-Length", "20")
                self.end_headers()
                self.wfile.write(b'{"status":"running"}')
            except OSError:
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, entered
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("stop", ["cancel", "deadline", "timeout"])
def test_wait_stops_stalled_http_without_background_request_workers(tmp_path, stop):
    with _server() as (_state, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
    with stalled_server() as (port, entered):
        runtime.instances.instance = replace(runtime.instances.instance, port=port)
        cancel = threading.Event()
        kwargs = {"cancel_event": cancel}
        if stop == "deadline":
            kwargs["deadline_monotonic_ns"] = time.monotonic_ns() + 300_000_000
        registry, context = invoke(runtime, **kwargs)
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(registry.invoke, "comfy.workflows", context,
                {"action": "wait", "operation_id": "wait-owned", "timeout_seconds": 1 if stop == "timeout" else 20})
            assert entered.wait(1), "Test must reach blocked private HTTP before stopping"
            if stop == "cancel":
                cancel.set()
            result = future.result(timeout=2)
        if stop == "timeout":
            assert result.ok and result.result["reason"] == "timeout"
        else:
            assert result.error_code == ("comfy.cancelled" if stop == "cancel" else "comfy.deadline_exceeded")
        assert runtime.operation("wait-owned").state == "active"


def test_wait_rejects_process_replacement_and_preserves_concurrent_cancellation(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        start(runtime)
        state.job = {"status": "completed"}
        original = ComfyPrivateApiClient.observe_execution

        def replaced(client, *args, **kwargs):
            value = original(client, *args, **kwargs)
            runtime.instances.instance = replace(runtime.instances.instance, generation=8)
            return value

        monkeypatch.setattr(ComfyPrivateApiClient, "observe_execution", replaced)
        with pytest.raises(ComfyWorkflowConflict, match="generation changed"):
            runtime.wait("wait-owned")
        runtime.instances.instance = replace(runtime.instances.instance, generation=7)

        def cancelled(client, *args, **kwargs):
            value = original(client, *args, **kwargs)
            state.exact_cancel_status = 200
            state.running = []
            runtime.cancel("wait-owned")
            return value

        monkeypatch.setattr(ComfyPrivateApiClient, "observe_execution", cancelled)
        result = runtime.wait("wait-owned")
        assert result["operation"]["state"] == result["observation"]["state"] == "cancelled"
        assert result["polls"] == 1 and result["refresh_required"] is False
        assert state.prompt_count == 1


def test_wait_validates_identity_and_bounds_before_private_http(tmp_path, monkeypatch):
    runtime, _ = _runtime(tmp_path, 1)
    monkeypatch.setattr(runtime, "_client", lambda *a: pytest.fail("No private HTTP for invalid requests"))
    registry, context = invoke(runtime)
    for extra in ({"timeout_seconds": 601}, {"timeout_seconds": 0}, {"poll_interval_seconds": 0}, {"poll_interval_seconds": 11}):
        result = registry.invoke("comfy.workflows", context, {"action": "wait", "operation_id": "wait-owned", **extra})
        assert result.status == 400
    assert registry.invoke("comfy.workflows", context, {"action": "wait", "operation_id": "missing"}).status == 404
