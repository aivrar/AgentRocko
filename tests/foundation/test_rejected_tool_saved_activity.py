"""Input rejections stay readable without inventing an invocation or an effect."""
import json

import pytest

from agent_rocko.execution_archive_sources import ExecutionArchiveIntegrityError, ExecutionSourceReader
from agent_rocko.harness_event_store import HarnessEventSpec
from agent_rocko.mediated_tool_execution import MediatedToolExecutionError
from tests.foundation.test_execution_archive_sources import _append
from tests.foundation.test_mediated_tool_execution import _environment, _executor, _fixture_registry
from tests.foundation.test_orchestrator_chat_activity import _disk_bytes
from tests.foundation.test_saved_chat_activity import _read


def _rejected(env):
    calls = []
    executor = _executor(env, _fixture_registry(lambda *_: calls.append(1)))
    invocation = env.invocation("rejected-input", tool_id="fixture.operation", arguments={"value": 11})
    with pytest.raises(MediatedToolExecutionError, match="tool input rejected"):
        executor.execute(invocation, env.binding)
    records = executor.events_for_invocation(invocation.invocation_id)
    assert len(records) == 1 and not calls
    return records[0]


def test_real_input_rejection_pages_recalls_and_reopens_without_effect(tmp_path):
    env = _environment(tmp_path, chat_request_id="saved-test")
    for index in range(17):
        env.event_store.append_command(
            command_id=f"unrelated-{index}", command={"index": index},
            stream_id=env.graph.stream_id, stream_kind="operation", session=env.graph.session,
            operation_id=env.graph.operation_id, correlation_id=f"unrelated-{index}",
            events=(HarnessEventSpec(event_id=f"unrelated-{index}", event_type="qa.unrelated",
                                     payload={"index": index}),),
        )
    terminal = _rejected(env)
    before = _disk_bytes(tmp_path)
    first = _read(env)
    assert first["has_more"] and first["entries"] == []
    saved = _read(env, after_sequence=first["next_sequence"])
    assert len(saved["entries"]) == 1
    entry = saved["entries"][0]
    assert entry["status"] == "failed" and entry["label"] == "Tool input rejected"
    assert entry["event_hash"] == terminal.event_hash
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    source = reader.resolve(terminal.stream_id, terminal.sequence)
    assert source.metadata["selector"] == "receipt"
    assert source.metadata["tool_id"] is None and source.metadata["role_id"] is None
    assert source.metadata["prepared_event_hash"] is None
    with pytest.raises(PermissionError):
        reader.recall(source, readable_capsule_ids=("sibling",))
    body = reader.recall(source, readable_capsule_ids=("capsule-tool-worker",))
    assert json.loads(body["content"]) == dict(terminal.payload)
    assert _read(env, after_sequence=first["next_sequence"]) == saved
    assert _disk_bytes(tmp_path) == before


@pytest.mark.parametrize("change", [
    {"workload_id": "other-workload"}, {"operation_id": "other-operation"},
    {"completed_at_ns": 1}, {"error_code": "handler_failed"},
    {"decision": "allow"}, {"prepared_event_hash": "0" * 64},
    {"approval_id": "unverified-approval"}, {"invocation_sha256": "bad"},
    {"failure_detail": "x" * 6001}, {"unexpected": True},
])
def test_singleton_receipt_must_match_exact_rejected_input_contract(tmp_path, change):
    origin = _environment(tmp_path / "origin")
    terminal = _rejected(origin)
    env = _environment(tmp_path / "forged", chat_request_id="saved-test")
    _append(env, "mediated_tool.failed", dict(terminal.payload) | change,
            correlation=terminal.correlation_id)
    with pytest.raises(ExecutionArchiveIntegrityError):
        _read(env)


def test_input_rejection_cannot_hide_extra_correlated_records(tmp_path):
    env = _environment(tmp_path, chat_request_id="saved-test")
    terminal = _rejected(env)
    _append(env, "qa.extra", {}, correlation=terminal.correlation_id)
    with pytest.raises(ExecutionArchiveIntegrityError):
        _read(env)
