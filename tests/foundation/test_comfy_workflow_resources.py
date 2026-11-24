from pathlib import Path

import pytest

from agent_rocko.comfy_api import ComfyPrivateInstance
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector

from .test_comfy_api import PNG, WORKFLOW, _server


class _Instances:
    def __init__(self, port: int) -> None:
        self.instance = ComfyPrivateInstance(
            "comfyui.fixture", "comfyui.fixture", "127.0.0.1", port, 7, True
        )

    def instances(self):
        return (self.instance,)

    def resolve(self, instance_id=None):
        if instance_id not in {None, self.instance.instance_id}:
            raise KeyError(instance_id)
        return self.instance


def _vector(cpu: int) -> ResourceVector:
    return ResourceVector(cpu, 0, 0, 0, 0, {})


def test_comfy_workflow_has_distinct_h2_activity_lease_and_releases_on_completion(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(_vector(4_000), _vector(100), _vector(100)),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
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
        submitted = runtime.submit(
            WORKFLOW,
            operation_id="comfy-resource-operation",
            owner_id="operator-one",
            idempotency_key="comfy-resource-request",
        )
        record = authority.get("comfy-resource-operation")
        assert record is not None
        assert record.external_job_id == "prompt-runtime"
        assert record.status == "active"
        assert len(broker.activity_bindings(active_only=True)) == 1
        # The process-level Comfy lease remains a separate supervisor concern.
        assert broker.process_bindings(active_only=True) == ()
        assert submitted.jobs[0].resource_request["workflow_activity"]["status"] == "active"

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
        state.running = []
        state.view_content = PNG
        completed = runtime.refresh("comfy-resource-operation")

    assert completed.jobs[0].state == "completed"
    assert authority.get("comfy-resource-operation").status == "released"
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.lease_view(record.receipt.lease_id).status == "released"

    # Restart reconciliation is bounded and idempotent over durable operation truth.
    restarted = ComfyWorkflowRuntime(
        operations,
        artifacts,
        _Instances(port),
        resource_authority=authority,
        resource_vector=_vector(200),
    )
    assert restarted.reconcile_resource_leases()["released"] == 1


def test_completed_refresh_retries_and_persists_pending_resource_cleanup(tmp_path: Path):
    broker = GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(_vector(4_000), _vector(100), _vector(100)),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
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
            operation_id="comfy-pending-cleanup",
            owner_id="operator-one",
            idempotency_key="comfy-pending-cleanup-request",
        )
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
        state.running = []
        state.view_content = PNG
        real_release = authority.release
        failed_once = False

        def fail_first_release(*args, **kwargs):
            nonlocal failed_once
            if not failed_once:
                failed_once = True
                raise OSError("simulated resource release failure")
            return real_release(*args, **kwargs)

        authority.release = fail_first_release
        with pytest.raises(OSError, match="resource release failure"):
            runtime.refresh("comfy-pending-cleanup")

        pending = operations.load("comfy-pending-cleanup")
        assert pending.document["state"] == "completed"
        assert pending.document["cleanup_truth"] == "unknown"
        assert pending.document["final_receipt"]["workflow_resource_lease"] == (
            "release_pending"
        )
        assert len(artifacts.enumerate_manifests()) == 1
        assert authority.get("comfy-pending-cleanup").status == "active"

        completed = runtime.refresh("comfy-pending-cleanup")

    assert completed.state == "completed"
    assert completed.jobs[0].cleanup_truth == "known"
    assert completed.final_receipt["workflow_resource_lease"] == "released"
    assert operations.load("comfy-pending-cleanup").document["cleanup_truth"] == "known"
    assert authority.get("comfy-pending-cleanup").status == "released"


def test_comfy_resource_reconciliation_releases_stopped_worker_generation(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(
        tmp_path / "global.sqlite3",
        ResourceBudget(_vector(4_000), _vector(100), _vector(100)),
    )
    authority = CreativeResourceLeaseAuthority(
        tmp_path / "creative.sqlite3",
        broker,
        owner_instance_id="ar-instance",
    )
    with _server() as (_state, port):
        instances = _Instances(port)
        runtime = ComfyWorkflowRuntime(
            DurableJobDocumentStore(tmp_path / "comfy.sqlite3"),
            ProductArtifactStore(tmp_path / "artifacts"),
            instances,
            resource_authority=authority,
            resource_vector=_vector(200),
        )
        runtime.submit(
            WORKFLOW,
            operation_id="comfy-generation-ended",
            owner_id="operator-one",
            idempotency_key="comfy-generation-ended-request",
        )
        prior = instances.instance
        instances.instance = ComfyPrivateInstance(
            prior.instance_id,
            prior.worker_id,
            prior.host,
            prior.port,
            prior.generation + 1,
            prior.dedicated,
        )

        result = runtime.reconcile_resource_operation("comfy-generation-ended")

    assert result["outcome"] == "released"
    assert result["terminal_truth"] == "owning_process_generation_stopped"
    assert authority.get("comfy-generation-ended").status == "released"
    assert broker.activity_bindings(active_only=True) == ()
    # Resource reconciliation does not usurp the product operation authority.
    snapshot = runtime.operation("comfy-generation-ended")
    assert snapshot.state == "active"
    assert snapshot.jobs[0].state == "running"
