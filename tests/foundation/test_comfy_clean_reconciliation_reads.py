"""Already-released history stays cheap without skipping generation cleanup."""
from unittest.mock import Mock

import pytest

from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime, PrivateWorkerComfyInstanceProvider
from agent_rocko.creative_resource_leases import CreativeResourceLeaseAuthority, CreativeResourceLeaseError
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.resource_contracts import ResourceBudget
from .test_comfy_workflow_resources import _vector, _Instances
from .test_comfy_api import PNG, WORKFLOW, _server


@pytest.mark.parametrize("case", ["clean", "unknown-cleanup", "missing-prompt", "wrong-prompt"])
def test_reconciliation_keeps_exact_cleanup_and_skips_only_redundant_reads(tmp_path, monkeypatch, case):
    broker = GlobalResourceBroker(tmp_path / "global.sqlite3", ResourceBudget(_vector(4000), _vector(100), _vector(100)))
    authority = CreativeResourceLeaseAuthority(tmp_path / "resources.sqlite3", broker, owner_instance_id="ar-instance")
    store = DurableJobDocumentStore(tmp_path / "operations.sqlite3")
    with _server() as (upstream, port):
        runtime = ComfyWorkflowRuntime(store, ProductArtifactStore(tmp_path / "artifacts"), _Instances(port),
                                       resource_authority=authority, resource_vector=_vector(200))
        runtime.submit(WORKFLOW, operation_id="finished", owner_id="owner", idempotency_key="request")
        upstream.running.clear()
        upstream.pending.clear()
        upstream.history["prompt-runtime"] = {"status": {"completed": True}, "outputs": {
            "2": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}}}
        upstream.view_content = PNG
        runtime.refresh("finished")
    # Owned fixture edits model crash residue, never app state.
    if case in {"missing-prompt", "wrong-prompt"}:
        connection = authority._connect()
        try:
            connection.execute("UPDATE creative_resource_operations SET external_job_id=? WHERE operation_id=?",
                               (None if case == "missing-prompt" else "another-prompt", "finished"))
        finally:
            connection.close()
    if case == "unknown-cleanup":
        snapshot = store.load("finished")
        document = dict(snapshot.document)
        document["cleanup_truth"] = "unknown"
        from agent_rocko.comfy_workflow_runtime import _save_exact_comfy_document
        _save_exact_comfy_document(store, "finished", document, expected_revision=snapshot.revision,
                                   command_id="simulate-cleanup-residue", changed_at_ns=snapshot.updated_at_ns + 1)
    # Exact provider type with its in-memory hold release spied; no real workers.
    provider = object.__new__(PrivateWorkerComfyInstanceProvider)
    provider.release_operation_generation = Mock()
    runtime.instances = provider
    cleanup = Mock(wraps=runtime._cleanup_input_ownership)
    monkeypatch.setattr(runtime, "_cleanup_input_ownership", cleanup)
    read = Mock(wraps=authority._load)
    monkeypatch.setattr(authority, "_load", read)
    if case == "wrong-prompt":
        with pytest.raises(CreativeResourceLeaseError, match="another external job"):
            runtime.reconcile_resource_leases()
        provider.release_operation_generation.assert_not_called()
        return
    result = runtime.reconcile_resource_leases()
    assert result["released"] == 1
    provider.release_operation_generation.assert_called_once_with("finished")
    if case == "clean":
        assert read.call_count == 1
        cleanup.assert_not_called()
        read.reset_mock()
        runtime.reconcile_resource_leases()
        assert read.call_count == 1
    if case == "unknown-cleanup":
        cleanup.assert_called_once()
        assert store.load("finished").document["cleanup_truth"] == "known"
    if case == "missing-prompt":
        assert authority.get("finished").external_job_id == "prompt-runtime"
