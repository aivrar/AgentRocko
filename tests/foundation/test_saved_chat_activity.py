"""Saved activity must survive restart without dispatch or expanded authority."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.execution_archive_sources import ExecutionArchiveIntegrityError
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStoreIntegrityError
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.saved_chat_activity import _reply_refused, read_saved_chat_activity, saved_chat_summary
from tests.foundation.test_execution_archive_sources import _run
from tests.foundation.test_mediated_tool_execution import _environment, _executor, _fixture_registry
from tests.foundation.test_orchestrator_chat_activity import _disk_bytes, _fabric


def _read(env, **overrides):
    args = dict(events=env.event_store, artifacts=env.artifact_store,
                stream_id=env.graph.stream_id, operation_id="operation-tool-1",
                workload_id="tool-workload-1", graph_id="graph-mediated-tool-1",
                capsule_id="capsule-tool-worker", request_id="saved-test")
    return read_saved_chat_activity(**(args | overrides))


def test_reopened_completed_turn_is_read_only_and_permission_checked(tmp_path):
    fabric, worker = _fabric(tmp_path)
    fabric.chat(capsule_id="rocko", request_id="saved-test", prompt="Hello")
    assert len(worker.requests) == 1
    reopened, idle = _fabric(tmp_path)
    before = _disk_bytes(tmp_path)
    saved = reopened.saved_chat_activity(capsule_id="rocko", request_id="saved-test")
    assert saved["status"] == "completed" and saved["entries"] == []
    assert json.loads(saved["summary"])["result"]["observed_model"] == "worker-model"
    assert reopened.saved_chat_activity(capsule_id="rocko", request_id="saved-test") == saved
    assert _disk_bytes(tmp_path) == before and idle.requests == []
    services = build_application_service_registry(build_orchestrator_application_service_bindings(reopened))
    def invoke(principal, **extra):
        return services.invoke("orchestrators.read", ApplicationServiceContext(
            "saved-read", ApplicationPrincipal.internal(principal, ("orchestrators:read",))),
            {"action": "saved_chat_activity", "capsule_id": "rocko", "request_id": "saved-test", **extra})
    assert invoke("user").as_dict()["result"] == saved
    assert invoke("operator-one").status == 403
    for fields in ({"request_id": "missing"}, {"after_sequence": -1}, {"after_sequence": True},
                   {"after_sequence": 1}):
        assert not invoke("user", **fields).ok
    # A stray limit is ignored by design (`_fields`), not refused: the read is the same.
    assert invoke("user", limit=50).as_dict()["result"] == saved
    assert idle.requests == []


def test_final_model_metrics_keep_numeric_timing_and_generic_secret_redaction():
    result = {"observed_model": "fixture", "time_to_first_token_ms": 12.5,
              "latency_ms": 100.0, "usage": {"prompt_tokens": 20, "completion_tokens": 3, "total_tokens": 23},
              "api_token": "hidden", "nested": {"time_to_first_token_ms": "private-token-value"}}
    turn = {"status": "completed", "result": result, "pause": None, "failure": None}
    text = saved_chat_summary(turn)
    saved = json.loads(text)
    assert saved["metrics_scope"] == "final_model_response"
    assert saved["result"]["first_output_ms"] == 12.5
    assert saved["result"]["usage"] == result["usage"]
    assert "hidden" not in text and "private-token-value" not in text
    assert result["time_to_first_token_ms"] == 12.5  # no mutation of canonical metadata
    for invalid in (True, "secret", -1, float("nan"), float("inf"), {"token": "secret"}):
        with pytest.raises(ValueError):
            saved_chat_summary({**turn, "result": {**result, "time_to_first_token_ms": invalid}})
    assert json.loads(saved_chat_summary({**turn, "result": {**result, "time_to_first_token_ms": None}}))["result"]["first_output_ms"] is None


@pytest.mark.parametrize("failure", [False, True])
def test_tool_facts_verified_redacted_and_not_reexecuted(tmp_path, failure):
    env = _environment(tmp_path, chat_request_id="saved-test")
    calls, prepared, terminal = _run(env, failure=failure, value="Bearer secret-activity-sentinel")
    before = _disk_bytes(tmp_path)
    result = _read(env)
    assert len(calls) == 1 and _disk_bytes(tmp_path) == before
    rows = {row["sequence"]: row for row in result["entries"]}
    assert rows[prepared.sequence]["status"] == "accepted"
    assert rows[terminal.sequence]["status"] == ("failed" if failure else "completed")
    assert "secret-activity-sentinel" not in json.dumps(result)
    assert rows[terminal.sequence]["event_hash"] == terminal.event_hash
    for mismatch in ({"capsule_id": "sibling"}, {"request_id": "different"},
                     {"graph_id": "wrong"}, {"workload_id": "other"}, {"operation_id": "other"}):
        with pytest.raises(ExecutionArchiveIntegrityError):
            _read(env, **mismatch)
    assert len(calls) == 1


def test_paging_advances_through_uninteresting_records_without_inventing_success(tmp_path):
    env = _environment(tmp_path, chat_request_id="saved-test")
    for i in range(33):
        env.event_store.append_command(
            command_id=f"saved-stage-{i}", command={"stage": i}, stream_id=env.graph.stream_id,
            stream_kind="operation", session=env.graph.session, operation_id=env.graph.operation_id,
            correlation_id="model/saved-test", events=(HarnessEventSpec(
            event_id=f"saved-stage-{i}", event_type="qa.unrelated" if i != 32 else "mediated_model_turn.model_prepared",
            occurred_at_ns=env.now_ns + i + 100,
            payload={"request_id": "prepared-only"},
        ),))
    cursor, seen, reads = 0, [], 0
    before = _disk_bytes(tmp_path)
    while True:
        result = _read(env, after_sequence=cursor)
        reads += 1
        assert result["next_sequence"] - cursor <= 16
        seen.extend(result["entries"])
        if not result["has_more"]:
            break
        assert result["next_sequence"] > cursor
        cursor = result["next_sequence"]
        assert reads < 10
    assert reads == 3
    assert len(seen) == 1 and seen[0]["status"] == "accepted"
    assert _disk_bytes(tmp_path) == before


def test_corrupted_tool_receipt_fails_closed(tmp_path):
    env = _environment(tmp_path, chat_request_id="saved-test")
    _, prepared, _ = _run(env)
    # A broken canonical binding is an error, never a partial green display.
    db = env.event_store._connect()
    try:
        db.execute("UPDATE harness_events SET event_hash=? WHERE stream_id=? AND sequence=?",
                   ("0" * 64, prepared.stream_id, prepared.sequence))
        db.commit()
    finally:
        db.close()
    with pytest.raises(HarnessEventStoreIntegrityError):
        _read(env)


def test_crashed_preparation_stays_preparation_during_repeated_reads(tmp_path):
    env = _environment(tmp_path, chat_request_id="saved-test")
    class ProcessCrash(BaseException):
        pass
    calls = []
    def interrupted(_context, _arguments):
        calls.append(1)
        raise ProcessCrash
    invocation = env.invocation("interrupted-call", tool_id="fixture.operation", arguments={"value": 4})
    with pytest.raises(ProcessCrash):
        _executor(env, _fixture_registry(interrupted)).execute(invocation, env.binding)
    before = _disk_bytes(tmp_path)
    for _ in range(2):
        result = _read(env)
        assert len(result["entries"]) == 1
        assert result["entries"][0]["status"] == "accepted"
        assert result["entries"][0]["event_type"] == "mediated_tool.prepared"
    assert calls == [1] and _disk_bytes(tmp_path) == before


def test_a_reply_refused_as_too_large_is_labelled_so_while_its_receipt_stays_succeeded(tmp_path):
    """L3: the call completed and its receipt says succeeded; its reply never reached the model, and the row says so."""
    env = _environment(tmp_path, chat_request_id="saved-test")
    refused = {"ok": False, "status": 413, "error": {"code": "tool.response_too_large",
                                                     "message": "The application-service response exceeded the model "
                                                                "tool result limit. Use a narrower query."}}
    executor = _executor(env, _fixture_registry(lambda _context, _arguments: refused))
    executor.execute(env.invocation("refused-call", tool_id="fixture.operation", arguments={"value": 1}), env.binding)
    executor = _executor(env, _fixture_registry(lambda _context, _arguments: {"ok": True, "status": 200}))
    executor.execute(env.invocation("plain-call", tool_id="fixture.operation", arguments={"value": 2}), env.binding)
    rows = [row for row in _read(env)["entries"] if row["event_type"] == "mediated_tool.succeeded"]
    assert [(row["status"], row["label"]) for row in rows] == [
        ("completed", "Tool reply too large, not delivered: fixture.operation"),
        ("completed", "Tool succeeded: fixture.operation")]


@pytest.mark.parametrize("result", [[], "too large", 413, None, {"ok": False, "error": "tool.response_too_large"},
                                    {"ok": True, "error": {"code": "tool.response_too_large"}}])
def test_a_saved_result_of_any_other_shape_keeps_the_plain_label(tmp_path, result):
    env = _environment(tmp_path, chat_request_id="saved-test")
    record = SimpleNamespace(artifact=env.artifact_store.put_bytes(
        json.dumps(result).encode(), media_type="application/vnd.agent-rocko.mediated-tool-result+json"))
    assert _reply_refused(env.artifact_store, record) is False
