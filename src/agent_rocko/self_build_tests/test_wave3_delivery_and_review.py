from types import SimpleNamespace as Obj
from unittest.mock import Mock

from agent_rocko import cli_job_fabric as jobs
from agent_rocko import harness_event_store as store
from agent_rocko.workflow_completion_delivery import WorkflowCompletionDelivery, WorkflowScanStopped


def _service():
    runtime = Obj(store=Mock(), controller=Mock(), _failure=Mock())
    service = WorkflowCompletionDelivery(runtime)
    runtime.store.enumerate_streams.return_value = [
        Obj(stream_id=name, sequence=1, head_hash=name) for name in ("bad", "good")]
    runtime.store.read_stream.return_value = [Obj(payload={"root_id": "root"})]
    service.journal = Mock()
    service.journal.root.return_value = {"workflows": ["gone", "large", "broken", "ok"]}
    runtime.controller._journal.return_value._project.return_value = {"config": {}, "rounds": [1]}
    return service


def test_scan_isolates_damage_and_recovers():
    service = _service()
    service.runtime.store.read_stream.side_effect = [
        store.HarnessEventStoreError("bad root"), [Obj(payload={"root_id": "root"})]]
    service.journal.delivery.side_effect = [
        store.HarnessBranchPurgedError(), store.HarnessEventStoreError("stream exceeds the requested replay bound"),
        store.HarnessEventStoreIntegrityError(), None]
    service._scan_page()
    assert list(service._pending) == ["ok"]
    assert service._damaged_records == {
        ("root", "bad"): "HarnessEventStoreError", ("workflow", "gone"): "HarnessBranchPurgedError",
        ("workflow", "large"): "HarnessEventStoreError", ("workflow", "broken"): "HarnessEventStoreIntegrityError"}
    service.runtime.store.read_stream.side_effect = None
    service.journal.delivery.side_effect = None
    service.journal.delivery.return_value = None
    service._scan_page()
    assert not service._damaged_records
    assert set(service._pending) == {"gone", "large", "broken", "ok"}


def test_root_directory_skips_branch_guards():
    service = _service()
    directory = service.runtime.store
    directory._all_stores.side_effect = store.HarnessEventStoreError("branch database is in use")
    directory._enumerate_streams_here.return_value = ()
    directory.enumerate_streams = store.HarnessEventStore.enumerate_streams.__get__(directory)
    assert service._scan_page() is False
    directory._all_stores.assert_not_called()
    assert directory._enumerate_streams_here.call_args.kwargs["required_event_type"] == (
        "workflow.continuation.workflow_reserved")
    for message in ("branch database is in use", "branch database is being disposed of"):
        service = _service()
        service._stop = Mock()
        service._stop.wait.return_value = False
        assert service._retry_dispatch(store.HarnessEventStoreError(message), "scan")
        assert service._health_state == "retrying"
    assert not service._retry_dispatch(store.HarnessEventStoreIntegrityError(message), "scan")
    assert service._health_reason == "integrity_failure"


def test_scan_cancellation_is_not_damage():
    for record in ("root", "delivery"):
        service = _service()
        getattr(service.journal, record).side_effect = store.HarnessStreamReadCancelled()
        try:
            service._scan_page()
        except WorkflowScanStopped:
            assert not service._damaged_records
        else:
            raise AssertionError("scan ignored cancellation")


def test_review_crosses_only_host_tests():
    specs = {
        "review": {"depends_on": ["host_tests"]},
        "host_tests": {"test_command": {}, "depends_on": ["b", "nested", "report"]},
        "nested": {"test_command": {}, "routing_phase": jobs.EDIT_PHASE,
                   "depends_on": ["host_tests", "a", "b"]},
        "report": {"routing_phase": "report", "depends_on": ["hidden"]},
        **{key: {"routing_phase": jobs.EDIT_PHASE, "capsule_id": key} for key in ("a", "b", "hidden")},
    }
    edits = jobs.review_edit_dependencies("review", specs)
    assert edits == ["b", "a"]
    authority = Mock()
    authority.assignment_context.return_value = {"options": {"experiment_id": "shared"}}
    assert jobs.shared_edit_experiment_id(authority, edits, specs, {}) == "shared"
    authority.assignment_context.side_effect = [{"options": {"experiment_id": key}} for key in edits]
    assert jobs.shared_edit_experiment_id(authority, edits, specs, {}) is None
    specs["review"]["depends_on"] = ["report"]
    assert jobs.review_edit_dependencies("review", specs) == []
    specs["review"]["depends_on"] = ["a", "host_tests"]
    assert jobs.review_edit_dependencies("review", specs) == ["a", "b"]


def test_host_test_review_keeps_direct_evidence():
    from unittest.mock import patch
    from agent_rocko.orchestration_review import parse_workflow_review
    ids = ["host_tests"]
    hashes = ["b" * 64]
    fabric = Mock()
    fabric.artifact_store.read.return_value = b"2 passed"
    with patch("agent_rocko.harness_artifacts.ImmutableHarnessArtifact"):
        files = jobs.saved_outputs(fabric, {ids[0]: {"artifact": {"sha256": hashes[0]}}})
    assert files == {"ar-test-host_tests.txt": b"2 passed"}
    plan = "a" * 64
    content = jobs.fill_review('{"verdict":"approved","summary":"Objective satisfied."}',
                               plan_sha256=plan, evidence_sha256=hashes, worker_ids=ids)
    assert parse_workflow_review(content, hashes, plan_sha256=plan, worker_ids=ids)["verdict"] == "approved"
