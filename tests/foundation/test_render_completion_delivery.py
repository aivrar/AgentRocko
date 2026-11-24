"""Direct-chat render delivery is durable evidence, never another model run."""
import json
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.context_checkpoint import build_verified_context_checkpoint
from agent_rocko.context_semantic_memory import quote_source
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.harness_context import MEDIA_RESULT_PREFIX, project_harness_context
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.render_completion_delivery import MEDIA_EVENT, RenderCompletionDelivery
from agent_rocko.vme_application_services import build_vme_render_application_service_binding
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_vme_render_runtime import _text_render_runtime, _wait_idle
from .test_workflow_completion_delivery import _execution_context
from .test_orchestration_workflow_runtime import _clear, _until


def _wait_terminal(runtime, operation_id):
    result = _until(lambda: (row if (row := runtime.operation(operation_id, "capsule/rocko"))[
        "state"] in {"completed", "failed", "cancelled"} else None))
    _wait_idle(runtime, operation_id)
    return result


def _setup(tmp_path, monkeypatch, during=None):
    worker = _ToolExecutor((("Render accepted; it may finish shortly.", ()),))
    fabric, broker, _ = _mediated_chat_fabric(tmp_path / "chat", worker)
    workflow = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    render, _, saved = _text_render_runtime(tmp_path / "render", owner_instance_id="render-notice-test")
    delivery = RenderCompletionDelivery(workflow, render)
    binding = build_vme_render_application_service_binding(render, fabric=fabric, completion_delivery=delivery)
    scenario = SimpleNamespace(fabric=fabric, broker=broker, workflow=workflow, render=render,
                               delivery=delivery, binding=binding, saved=saved, worker=worker)
    original = worker.execute

    def execute(request, **kwargs):
        scenario.context = _execution_context(scenario, SimpleNamespace(request_id="render-request"))
        scenario.origin = delivery.origin(scenario.context)
        if during:
            during(scenario)
        return original(request, **kwargs)

    monkeypatch.setattr(worker, "execute", execute)
    fabric.chat(capsule_id="rocko", request_id="render-request", prompt="Make a short welcome video.")
    scenario.stream = session_stream_id(fabric._chat_capsule("rocko").session)
    return scenario


def _submit(s, operation_id="notice-render", *, enrolled=True):
    s.render.render({"kind": "named", "name": "Title"}, expected_revision=s.saved["revision"],
        expected_change_token=None, operation_id=operation_id, owner_id="capsule/rocko",
        idempotency_key=operation_id, chat_delivery_origin=s.origin if enrolled else None)
    result = _wait_terminal(s.render, operation_id)
    _wait_idle(s.render, operation_id)
    assert result["state"] == "completed", result
    return s.render.operations.store.load("vme-render:" + operation_id)


def _notes(s):
    return [e for e in s.fabric.event_store.read_correlation(s.stream, "render-request")
            if e.event_type == MEDIA_EVENT]


def _clean(s):
    assert s.render.shutdown()["clean"]
    _clear(s.broker)


def test_origin_requires_exact_live_execution_and_never_enrolls_manual_calls(tmp_path, monkeypatch):
    def during(s):
        for change in ({"mediated_fencing_token": s.context.mediated_fencing_token + 1},
                       {"mediated_lease_id": "another-lease"},
                       {"mediated_workload_id": "another-workload"}):
            with pytest.raises(PermissionError):
                s.delivery.origin(replace(s.context, **change))
        assert s.delivery.origin(ApplicationServiceContext("manual", ApplicationPrincipal.internal(
            "user", ("vme:render",)))) is None

    s = _setup(tmp_path, monkeypatch, during)
    try:
        source = s.fabric.event_store.read_event(s.stream, s.origin["event_id"])
        assert source.event_hash == s.origin["event_hash"] and source.correlation_id == "render-request"
        with pytest.raises(PermissionError):
            s.delivery.origin(s.context)  # The original live turn has finished.
    finally:
        _clean(s)


def test_submit_binding_defers_notice_until_chat_and_native_owners_release(tmp_path, monkeypatch):
    def during(s):
        s.binding.handler(s.context, {"action": "submit", "project": {"kind": "named", "name": "Title"},
            "expected_revision": s.saved["revision"], "operation_id": "notice-render",
            "idempotency_key": "notice-render"})
        _wait_terminal(s.render, "notice-render")
        _wait_idle(s.render, "notice-render")
        s.delivery.scan_page()
        assert not any(e.event_type == MEDIA_EVENT for e in s.fabric.event_store.read_correlation(
            s.origin["stream_id"], s.origin["request_id"]))

    s = _setup(tmp_path, monkeypatch, during)
    try:
        with s.fabric.event_store.acquire_execution_lease(s.stream):
            s.delivery.scan_page()
        assert _notes(s) == []
        s.delivery.scan_page()
        assert len(_notes(s)) == 1
        result = s.fabric.transcript(capsule_id="rocko")["turns"][0]
        assert result["status"] == "completed"
        assert result["assistant"]["content"] == "Render accepted; it may finish shortly.\n\nHost record for this turn: no workflow was started and no file changed."
        assert result["media_results"][0]["sequence"] > result["assistant"]["sequence"]
        assert len(s.worker.requests) == 1
    finally:
        _clean(s)


def test_append_before_receipt_crash_recovers_once_after_restart(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        row = _submit(s)
        save = s.render.operations.store.save
        failed = False

        def fail_once(*args, **kwargs):
            nonlocal failed
            if kwargs["command_id"].startswith("render-notice-recorded-") and not failed:
                failed = True
                raise OSError("fixture process loss after canonical append")
            return save(*args, **kwargs)

        monkeypatch.setattr(s.render.operations.store, "save", fail_once)
        s.delivery.scan_page()
        assert len(_notes(s)) == 1
        restarted = RenderCompletionDelivery(s.workflow, s.render)
        restarted.scan_page()
        restarted.scan_page()
        current = s.render.operations.store.load(row.document_id)
        assert current.document["chat_delivery_receipt"]["event_hash"] == _notes(s)[0].event_hash
        assert len(_notes(s)) == len(s.worker.requests) == 1
        assert current.document["result"] == row.document["result"]
        assert s.fabric.transcript(capsule_id="rocko", after_sequence=_notes(s)[0].sequence - 1)[
            "turns"][0]["media_results"][0]["content"] == _notes(s)[0].payload["content"]
    finally:
        _clean(s)


def test_identical_video_content_uses_each_renders_own_receipt(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        first, second = (_submit(s, operation_id=f"notice-{i}") for i in (1, 2))
        assert first.document["result"]["output_artifact"] == second.document["result"]["output_artifact"]
        s.delivery.scan_page()
        values = [json.loads(e.payload["content"]) for e in _notes(s)]
        assert {v["operation_id"] for v in values} == {"notice-1", "notice-2"}
        assert len({v["output_artifact_id"] for v in values}) == 1
        assert len({v["receipt_artifact_id"] for v in values}) == 2
    finally:
        _clean(s)


def test_old_exact_retry_does_not_acquire_new_origin(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        before = _submit(s, enrolled=False)
        _submit(s)
        after = s.render.operations.store.load(before.document_id)
        assert after.document == before.document
        s.delivery.track("notice-render")
        s.delivery.scan_page()
        assert not _notes(s) and not s.delivery._pending
    finally:
        _clean(s)


def test_delivered_history_does_not_block_restart_after_media_cleanup(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        _submit(s)
        s.delivery.scan_page()
        assert len(_notes(s)) == 1
        monkeypatch.setattr(s.render.artifacts, "get", lambda _id: None)
        restarted = RenderCompletionDelivery(s.workflow, s.render)
        restarted.scan_page()
        assert not restarted.failures and not restarted._pending
        assert len(_notes(s)) == 1
    finally:
        _clean(s)


def test_restart_pages_past_many_bad_records_and_does_not_rescan_old_history(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        good = _submit(s)
        for index in range(132):
            operation_id = f"aa-bad-{index:03}"
            document = thaw_json_value(good.document)
            document.update(operation_id=operation_id, state="failed", result=None)
            document["chat_delivery_origin"]["event_hash"] = "a" * 64
            s.render.operations.store.create("vme-render:" + operation_id, document,
                document_schema=good.document_schema, document_schema_version=good.document_schema_version,
                command_id="fixture-bad-" + str(index))
        enumerate_current = s.render.operations.store.enumerate_current_checked
        pages = []

        def bounded_page(**kwargs):
            pages.append(kwargs)
            return enumerate_current(**kwargs)

        monkeypatch.setattr(s.render.operations.store, "enumerate_current_checked", bounded_page)
        for _ in range(40):
            if not s.delivery.scan_page():
                break
        assert len(_notes(s)) == 1 and not s.delivery._pending
        assert all(page["limit"] == 8 for page in pages)
        count = len(pages)
        s.delivery.scan_page()
        assert len(pages) == count, "Completed bootstrap must not re-read the whole job history"
        assert len(s.delivery.failures) <= 16
    finally:
        _clean(s)


def test_a_record_failing_its_integrity_check_is_skipped_and_the_good_notice_delivered(tmp_path, monkeypatch):
    import sqlite3
    import agent_rocko.render_completion_delivery as delivery_module

    noted = []
    monkeypatch.setattr(delivery_module, "note_failure",
                        lambda event, words, **fields: noted.append((event, fields.get("correlation"))))
    s = _setup(tmp_path, monkeypatch)
    try:
        damaged, _ = (_submit(s, operation_id=name) for name in ("a-damaged", "b-good"))
        with sqlite3.connect(s.render.operations.store.database_path) as connection:
            connection.execute("UPDATE job_documents SET current_sha256=? WHERE document_id=?",
                               ("0" * 64, damaged.document_id))
        connection.close()
        for _ in range(4):
            s.delivery.scan_page()
        assert [json.loads(e.payload["content"])["operation_id"] for e in _notes(s)] == ["b-good"]
        assert "a-damaged" not in s.delivery._pending
        assert noted == [("job_document.saved_record_damaged", {"document_id": damaged.document_id})]
    finally:
        _clean(s)


@pytest.mark.parametrize("damage", ["origin", "receipt", "output"])
def test_one_damaged_job_cannot_deliver_false_success_or_block_good_job(tmp_path, monkeypatch, damage):
    s = _setup(tmp_path, monkeypatch)
    try:
        bad, _ = (_submit(s, operation_id=name) for name in ("bad", "good"))
        document = thaw_json_value(bad.document)
        if damage == "origin":
            document["chat_delivery_origin"]["event_hash"] = "a" * 64
        elif damage == "receipt":
            document["result"]["processing_receipt_artifact_id"] = "sha256:" + "a" * 64
        else:
            document["result"]["output_artifact"]["producer"] = "other"
        s.render.operations.store.save(bad.document_id, document, expected_revision=bad.revision,
                                       command_id="fixture-damaged-job")
        s.delivery.scan_page()
        assert [json.loads(e.payload["content"])["operation_id"] for e in _notes(s)] == ["good"]
        assert s.delivery.failures
    finally:
        _clean(s)


@pytest.mark.parametrize("state", ["failed", "cancelled", "indeterminate"])
def test_non_success_notice_never_offers_an_output_or_claims_review(tmp_path, monkeypatch, state):
    s = _setup(tmp_path, monkeypatch)
    try:
        row = _submit(s)
        document = dict(row.document, state=state, result=None, failure_code="fixture.failed")
        s.render.operations.store.save(row.document_id, document, expected_revision=row.revision,
                                       command_id="fixture-terminal-" + state)
        s.delivery.scan_page()
        value = json.loads(_notes(s)[0].payload["content"])
        assert value["state"] == state
        assert value["output_artifact_id"] is value["receipt_artifact_id"] is None
        assert value["instruction_authority"] is False
        assert value["review_status"] == "not_verified_by_this_notice"
    finally:
        _clean(s)


def test_notice_survives_context_checkpoint_without_becoming_a_user_quote(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    try:
        _submit(s)
        s.delivery.scan_page()
        note = _notes(s)[0]
        projection = project_harness_context((note,), max_bytes=8192)
        assert projection.messages[0].content == MEDIA_RESULT_PREFIX + note.payload["content"]
        checkpoint = build_verified_context_checkpoint((note,), checkpoint_id="render-checkpoint",
            capsule_id="rocko", operation_id=None, parent_checkpoint_id=None,
            created_at_ns=note.occurred_at_ns + 1, trigger="high_watermark", summary="",
            max_projected_bytes=8192)
        assert checkpoint.messages[0].content == projection.messages[0].content
        assert quote_source(note) is None
    finally:
        _clean(s)


def test_existing_delivery_loop_runs_observer_and_stops_with_no_extra_thread(tmp_path, monkeypatch):
    s = _setup(tmp_path, monkeypatch)
    entered = threading.Event()
    scan = s.delivery.scan_page

    def observed():
        result = scan()
        entered.set()
        return result

    monkeypatch.setattr(s.delivery, "scan_page", observed)
    s.workflow.delivery.bind_render_completion(s.delivery)
    try:
        _submit(s)
        s.workflow.delivery.start()
        assert entered.wait(3)
        assert s.workflow.delivery.snapshot()["thread_count"] == 1
        assert len(_notes(s)) == 1
    finally:
        assert s.workflow.delivery.stop()["thread_count"] == 0
        _clean(s)
