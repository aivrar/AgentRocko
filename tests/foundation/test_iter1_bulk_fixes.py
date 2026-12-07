"""Focused regressions for Iteration 1 bulk self-diagnosis fixes."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.canvas_preview import CanvasPreviewRuntime, _Preview
from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.comfy_api import ComfyApiRequestError, ComfyPrivateApiClient
from agent_rocko.comfy_application_services import _translate as translate_comfy_error
from agent_rocko.model_http_control import HTTPExecutionStopped
from agent_rocko.vme_speech_runtime import VmeSpeechBatchRuntime
from .test_comfy_api import WORKFLOW, _server
from .test_comfy_workflow_runtime import _runtime


def test_comfy_translate_maps_http_execution_stopped_without_internal_failure():
    timeout_err = translate_comfy_error(HTTPExecutionStopped("timeout"))
    assert timeout_err.code == "comfy.deadline_exceeded"
    assert timeout_err.status == 408
    cancel_err = translate_comfy_error(HTTPExecutionStopped("cancelled"))
    assert cancel_err.code == "comfy.cancelled"
    assert cancel_err.status == 409


def test_comfy_wait_retries_transient_disconnect_during_checkpoint_load(tmp_path, monkeypatch):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="wait-transient",
            owner_id="operator-one",
            idempotency_key="wait-transient-req",
        )
        state.job = {"job": {"status": "completed", "prompt_id": "prompt-runtime"}}
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}
            },
        }
        original = ComfyPrivateApiClient.observe_execution
        calls = {"n": 0}

        def flaky(client, prompt_id, *, timeout_seconds, cancellation=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ComfyApiRequestError("Comfy instance is unreachable during observation")
            return original(client, prompt_id, timeout_seconds=timeout_seconds, cancellation=cancellation)

        monkeypatch.setattr(ComfyPrivateApiClient, "observe_execution", flaky)
        result = runtime.wait("wait-transient", timeout_seconds=5, poll_interval_seconds=0.5)
        assert calls["n"] == 2
        assert result["reason"] == "terminal"
        assert result["observation"]["state"] == "completed"


def test_comfy_wait_still_raises_on_http_status_error(tmp_path, monkeypatch):
    with _server() as (_state, port):
        runtime, _ = _runtime(tmp_path, port)
        runtime.submit(
            WORKFLOW,
            operation_id="wait-http-500",
            owner_id="operator-one",
            idempotency_key="wait-http-500-req",
        )

        def broken(client, prompt_id, *, timeout_seconds, cancellation=None):
            raise ComfyApiRequestError("Comfy status request failed", status=500)

        monkeypatch.setattr(ComfyPrivateApiClient, "observe_execution", broken)
        with pytest.raises(ComfyApiRequestError):
            runtime.wait("wait-http-500", timeout_seconds=2, poll_interval_seconds=0.5)


def test_canvas_preview_close_is_idempotent_and_skips_shutdown_for_unstarted_thread():
    shutdown_calls = []
    close_calls = []

    class FakeServer:
        def shutdown(self):
            shutdown_calls.append(1)

        def server_close(self):
            close_calls.append(1)

    thread = threading.Thread(target=lambda: None, daemon=True)  # never started
    preview = _Preview(
        canvas_id="c1",
        artifact_id="a1",
        preview_id="p1",
        context=SimpleNamespace(),
        server=FakeServer(),
        thread=thread,
        origin="test",
        expires=time.monotonic() + 60,
    )
    runtime = CanvasPreviewRuntime(canvas=SimpleNamespace(), browser=SimpleNamespace())
    runtime._sessions[preview.preview_id] = preview
    runtime._close(preview)
    assert preview.stage == "closed"
    assert shutdown_calls == []
    assert close_calls == [1]
    assert preview.preview_id not in runtime._sessions
    # Second close must be a no-op (no double server_close or shutdown).
    runtime._close(preview)
    assert shutdown_calls == []
    assert close_calls == [1]


def test_vme_speech_admission_rejects_while_previous_thread_still_alive():
    rt = VmeSpeechBatchRuntime(
        authority=SimpleNamespace(),
        store=SimpleNamespace(),
    )
    gate = threading.Event()
    alive = threading.Event()

    def hold():
        alive.set()
        gate.wait(5)

    worker = threading.Thread(target=hold, daemon=True)
    worker.start()
    assert alive.wait(2)
    try:
        with rt._lock:
            rt._active = None
            rt._thread = worker
        with pytest.raises(ApplicationServiceError) as exc_info:
            rt._admission()
        assert exc_info.value.code == "vme.speech_busy"
        assert exc_info.value.status == 409
    finally:
        gate.set()
        worker.join(timeout=2)
    # Once the old thread has exited, admission succeeds cleanly.
    rt._admission()


def test_capsule_memory_connect_uses_15s_busy_timeout_and_avoids_redundant_journal_mode_write(tmp_path):
    store = CapsuleMemoryStore(tmp_path / "memory.sqlite3")
    with store._connect() as conn:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 15000
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "persist"
    # Second connection sees persist already set and works cleanly under a shared reader lock.
    blocker = sqlite3.connect(tmp_path / "memory.sqlite3")
    try:
        blocker.execute("BEGIN DEFERRED")
        blocker.execute("SELECT 1 FROM sqlite_master").fetchone()
        with store._connect() as conn2:
            assert conn2.execute("PRAGMA busy_timeout").fetchone()[0] == 15000
    finally:
        blocker.rollback()
        blocker.close()
