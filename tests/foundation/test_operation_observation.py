"""Operation status and output receipts share one verified journal observation."""
import sqlite3

import pytest

import agent_rocko.durable_operation_graph as graph_module
from agent_rocko.durable_operation_graph import DurableOperationGraphIntegrityError
from agent_rocko.harness_event_store import HarnessEventSpec
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_durable_operation_graph import _authority, _created
from .test_orchestration_workflow import _Scenario


def _receipt(authority, command_id, payload):
    return authority.event_store.append_command(
        command_id=command_id, command=payload, stream_id=authority.stream_id,
        stream_kind="operation", session=authority.session,
        operation_id=authority.operation_id, correlation_id=command_id,
        events=(HarnessEventSpec("orchestrator.workload.output_recorded", payload),),
    )


@pytest.mark.parametrize("mode", ["approved", "repair"])
def test_operation_and_output_page_do_not_replay_the_journal_twice(tmp_path, monkeypatch, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    scenario.create()
    result = scenario.run()
    assert result["status"] == "accepted"
    fabric = scenario.fabric
    operation_id = result["current_operation_id"]
    authority = fabric._operation_authority(operation_id)
    expected = {
        "operation": authority.snapshot().as_dict(),
        "outputs": fabric._operation_outputs(operation_id),
    }
    workload_id = next(iter(expected["outputs"]))
    with pytest.raises(PermissionError):
        fabric.operation_output(operation_id, workload_id, principal_id="operator")
    expected_output = fabric.operation_output(operation_id, workload_id, principal_id="capsule/rocko")
    page_read = fabric.event_store.read_stream_page
    stream_read = fabric.event_store.read_stream
    pages = []

    def page(stream_id, **kwargs):
        if stream_id == authority.stream_id:
            pages.append(kwargs["after_sequence"])
        return page_read(stream_id, **kwargs)

    def full(stream_id, **kwargs):
        assert stream_id != authority.stream_id, "An operation read must not replay receipts again"
        return stream_read(stream_id, **kwargs)

    monkeypatch.setattr(fabric.event_store, "read_stream_page", page)
    monkeypatch.setattr(fabric.event_store, "read_stream", full)
    assert fabric.operation(operation_id) == expected
    assert pages == [0]
    pages.clear()
    assert fabric.operation_output(operation_id, workload_id, principal_id="capsule/rocko") == expected_output
    assert pages == [0]


def test_snapshot_and_events_include_all_pages_even_after_a_cached_read(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    snapshot = _created(authority)
    for index in range(4):
        _receipt(authority, f"receipt-{index}", {"workload_id": f"item-{index}"})
    assert authority.snapshot() == snapshot
    expected = authority.event_store.read_stream(authority.stream_id)
    monkeypatch.setattr(graph_module, "DURABLE_OPERATION_EVENT_PAGE_SIZE", 2)
    state, events = authority.snapshot_with_events()
    assert state == snapshot
    assert events == expected
    assert authority.snapshot_with_stream_position() == (state, len(events), events[-1].event_hash)


def test_snapshot_and_events_do_not_mix_a_write_after_the_observed_head(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    before = _created(authority)
    writer = _authority(tmp_path)
    original = authority.event_store.read_stream_page
    written = []

    def read_then_write(*args, **kwargs):
        page = original(*args, **kwargs)
        if not written:
            written.append(writer.bind_checkpoint(
                "checkpoint-after-read", expected_operation_revision=before.revision,
                observed_at_ns=101, command_id="write-after-read",
            ).snapshot)
        return page

    monkeypatch.setattr(authority.event_store, "read_stream_page", read_then_write)
    snapshot, events = authority.snapshot_with_events()
    assert snapshot == before
    assert len(events) == 1
    after, current_events = authority.snapshot_with_events()
    assert after == written[0]
    assert len(current_events) == 2
    assert current_events[-1].payload["checkpoint_id"] == after.checkpoint_id


def test_collecting_receipts_revalidates_old_non_graph_event_bytes(tmp_path):
    authority = _authority(tmp_path)
    _created(authority)
    _receipt(authority, "receipt-one", {"workload_id": "inspect"})
    authority.snapshot()
    with sqlite3.connect(tmp_path / "events.sqlite3") as connection:
        connection.execute(
            "UPDATE harness_events SET payload_json=? WHERE stream_id=? AND sequence=2",
            (b'{"workload_id":"tampered"}', authority.stream_id),
        )
    with pytest.raises(DurableOperationGraphIntegrityError):
        authority.snapshot_with_events()


@pytest.mark.parametrize("bad_output", [{"workload_id": "wa"}, {"workload_id": True}])
def test_operation_still_rejects_ambiguous_output_receipts(tmp_path, bad_output):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    result = scenario.run()
    authority = scenario.fabric._operation_authority(result["current_operation_id"])
    _receipt(authority, "invalid-output-receipt", bad_output)
    with pytest.raises(RuntimeError, match="ambiguous"):
        scenario.fabric.operation(authority.operation_id)


def test_collecting_receipts_retains_the_reconstruction_bound(tmp_path, monkeypatch):
    authority = _authority(tmp_path)
    _created(authority)
    _receipt(authority, "receipt-one", {"workload_id": "inspect"})
    monkeypatch.setattr(graph_module, "MAX_DURABLE_OPERATION_STREAM_EVENTS", 1)
    with pytest.raises(DurableOperationGraphIntegrityError, match="reconstruction limit"):
        authority.snapshot_with_events()


@pytest.mark.parametrize("principal,content_allowed", [("capsule/rocko", True), ("ungranted-reader", False)])
def test_public_operation_previews_share_one_observation_and_keep_permissions(
    tmp_path, monkeypatch, principal, content_allowed,
):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    operation_id = scenario.run()["current_operation_id"]
    fabric = scenario.fabric
    before = fabric.operation(operation_id)
    expected_pages = {
        workload_id: fabric.operation_output(
            operation_id, workload_id, principal_id="capsule/rocko", limit=2000,
        ) for workload_id in before["outputs"]
    }
    authority = fabric._operation_authority(operation_id)
    original = fabric.event_store.read_stream_page
    full_read = fabric.event_store.read_stream
    artifact_read = fabric.artifact_store.read
    output_hashes = {row["artifact"]["sha256"] for row in before["outputs"].values()}
    pages = []

    def observed(stream_id, **kwargs):
        if stream_id == authority.stream_id:
            pages.append(kwargs["after_sequence"])
        return original(stream_id, **kwargs)

    def no_duplicate(stream_id, **kwargs):
        assert stream_id != authority.stream_id
        return full_read(stream_id, **kwargs)

    def scoped_artifact(artifact):
        if not content_allowed:
            assert artifact.sha256 not in output_hashes, "Metadata reader attempted output content"
        return artifact_read(artifact)

    monkeypatch.setattr(fabric.event_store, "read_stream_page", observed)
    monkeypatch.setattr(fabric.event_store, "read_stream", no_duplicate)
    monkeypatch.setattr(fabric.artifact_store, "read", scoped_artifact)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    result = registry.invoke("orchestrators.read", ApplicationServiceContext(
        "operation-preview-observation", ApplicationPrincipal.internal(principal, ("orchestrators:read",)),
    ), {"action": "operation", "operation_id": operation_id})
    assert result.ok
    value = thaw_json_value(result.result)
    assert value["operation"] == before["operation"]
    assert value["outputs"] == before["outputs"]
    assert pages == [0]
    if content_allowed:
        assert value["output_pages"] == expected_pages
        assert value["output_pages_omitted"] == 0
    else:
        assert "output_pages" not in value
        assert "output_pages_omitted" not in value
