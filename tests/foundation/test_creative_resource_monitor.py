from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.creative_resource_monitor import CreativeResourceLifecycleMonitor
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.process_identity import observe_process_identity
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.tts_private_api import TtsPrivateApiError

from .test_comfy_api import PNG, WORKFLOW, _server
from .test_comfy_workflow_resources import _Instances
from .test_creative_resource_leases import _admit


def _vector(cpu: int) -> ResourceVector:
    return ResourceVector(cpu, 0, 0, 0, 0, {})


def _authority(tmp_path: Path):
    broker = GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(_vector(4_000), _vector(100), _vector(100)),
    )
    return (
        broker,
        CreativeResourceLeaseAuthority(
            tmp_path / "creative.sqlite3",
            broker,
            owner_instance_id="ar-instance",
        ),
    )


class _TtsRuntime:
    endpoint = "http://127.0.0.1:18181"

    def status(self):
        return SimpleNamespace(ready=True)

    def proxy_headers(self):
        return {"X-TTS-API-Token": "fixture"}


class _TtsStatusClient:
    def __init__(self, response=None, error=None) -> None:
        self.response = response
        self.error = error
        self.paths: list[str] = []

    def request_json(self, method, path, *, payload=None, maximum):
        assert method == "GET"
        assert payload is None
        assert maximum == 1024 * 1024
        self.paths.append(path)
        if self.error is not None:
            raise self.error
        return dict(self.response)


def test_tts_monitor_imports_exact_worker_history_and_releases_terminal_job(
    tmp_path: Path,
):
    broker, authority = _authority(tmp_path)
    now = max(time.time_ns(), 1)
    admitted = _admit(authority, "tts-monitor-operation", "tts.synthesize", now)
    authority.attach_external_job(
        admitted.operation_id, "private-job-1", now_ns=now + 1
    )
    identity = observe_process_identity(os.getpid(), observed_at_ns=now + 2)
    assert identity.process_start_token is not None
    client = _TtsStatusClient(
        {
            "status": "completed",
            "resource_worker_bindings": [
                {
                    "worker_id": "kokoro-1",
                    "pid": os.getpid(),
                    "process_start_token": identity.process_start_token,
                    "first_assigned_at_ns": now + 3,
                    "last_assigned_at_ns": now + 3,
                    "released_at_ns": now + 4,
                    "assignment_count": 1,
                    "status": "released",
                }
            ],
        }
    )
    monitor = CreativeResourceLifecycleMonitor(
        authority,
        tts_runtime=_TtsRuntime(),
        tts_client_factory=lambda _runtime: client,
    )

    result = monitor.reconcile_once()["tts"]

    assert result["released"] == 1
    assert client.paths == ["/api/jobs/private-job-1/resource-lifecycle"]
    assert authority.worker_binding_count(admitted.operation_id) == 1
    assert authority.get(admitted.operation_id).status == "released"
    assert broker.process_bindings(active_only=True) == ()


def test_tts_monitor_retains_missing_or_ambiguous_private_truth(tmp_path: Path):
    _broker, authority = _authority(tmp_path)
    now = max(time.time_ns(), 1)
    admitted = _admit(authority, "tts-monitor-retained", "tts.synthesize", now)
    authority.attach_external_job(
        admitted.operation_id, "private-job-missing", now_ns=now + 1
    )
    client = _TtsStatusClient(
        error=TtsPrivateApiError("missing", status=404, ambiguous=False)
    )
    monitor = CreativeResourceLifecycleMonitor(
        authority,
        tts_runtime=_TtsRuntime(),
        tts_client_factory=lambda _runtime: client,
    )

    result = monitor.reconcile_once()["tts"]

    assert result["retained"] == 1
    assert authority.get(admitted.operation_id).status == "active"


def test_comfy_monitor_releases_terminal_h2_without_importing_outputs(tmp_path: Path):
    _broker, authority = _authority(tmp_path)
    operations = DurableJobDocumentStore(tmp_path / "comfy.sqlite3")
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    with _server() as (state, port):
        runtime = ComfyWorkflowRuntime(
            operations,
            artifacts,
            _Instances(port),
            resource_authority=authority,
            resource_vector=_vector(200),
        )
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-monitor-operation",
            owner_id="operator-one",
            idempotency_key="comfy-monitor-request",
        )
        state.running = []
        state.history["prompt-runtime"] = {
            "status": {"completed": True},
            "outputs": {
                "2": {
                    "images": [
                        {"filename": "result.png", "subfolder": "", "type": "output"}
                    ]
                }
            },
        }
        state.view_content = PNG
        monitor = CreativeResourceLifecycleMonitor(
            authority,
            comfy_runtime=runtime,
        )

        result = monitor.reconcile_once()["comfy"]

        # The monitor owns only activity-lifecycle reconciliation.  It neither
        # imports outputs nor advances the product-operation document.
        before_import = runtime.operation("comfy-monitor-operation")
        assert before_import.state == "active"
        assert before_import.jobs[0].state == "running"
        assert authority.get("comfy-monitor-operation").status == "released"

        completed = runtime.refresh("comfy-monitor-operation")

    assert result["reconciled"] == 1
    assert completed.state == "completed"
    assert authority.get("comfy-monitor-operation").status == "released"


def test_monitor_has_one_thread_and_zero_survivors_after_bounded_stop(tmp_path: Path):
    _broker, authority = _authority(tmp_path)
    monitor = CreativeResourceLifecycleMonitor(
        authority,
        interval_seconds=0.1,
    )

    assert monitor.start()["thread_count"] == 1
    assert monitor.start()["started"] is False
    receipt = monitor.stop()

    assert receipt == {"stopped": True, "was_running": True, "survivors": []}
    assert not any(
        thread.name == "agent-rocko-creative-resource-monitor"
        for thread in threading.enumerate()
    )
