"""Archived receipt overhead must not displace a deliverable exact recall page."""
import hashlib
import json

import pytest

from agent_rocko.mediated_context_rollover import (
    ContextRolloverCapacityError, create_projection, encoded, read_artifact,
    reference_row, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment


def _message(call, result, *, status="succeeded"):
    return ModelMessage("tool", encoded({
        "schema_version": "1.0.0", "status": status, "result": result,
        "receipt": {"invocation_sha256": "1" * 64, "terminal_event_hash": "2" * 64,
                    "result_artifact_id": "sha256:" + "3" * 64, "error_code": None},
    }).decode(), tool_call_id=call.call_id)


def test_compact_references_fit_without_losing_receipts_or_latest_page(tmp_path):
    store = _environment(tmp_path).artifact_store
    messages = [ModelMessage("system", "Exact task and constraints " + "x" * 7000)]
    legacy_minimum = list(messages)
    for number in range(1, 5):
        call = ModelToolCall(f"call-{number}", "fixture_read", {"part": number})
        assistant = ModelMessage("assistant", "", (call,))
        result = _message(call, {"text": f"Source {number}: " + "x" * 10000})
        messages.extend([assistant, result])
        raw = encoded(result.as_dict())
        digest = hashlib.sha256(raw).hexdigest()
        ref = reference_row(result.as_dict(), {"artifact_id": "sha256:" + digest,
                            "sha256": digest, "size_bytes": len(raw)}, version=3, result_number=number)
        legacy_minimum.extend([assistant, ModelMessage("tool", ref["content"], tool_call_id=call.call_id)])
    reader = ModelToolCall("recall", "context_read_tool_result", {"result": 2, "offset": 0, "limit": 2048})
    latest = [ModelMessage("assistant", "", (reader,)),
              _message(reader, {"result": 2, "text": 'exact "text" ' * 170, "next_offset": 2048})]
    messages.extend(latest)
    legacy_minimum.extend(latest)
    budget = len(encoded([m.as_dict() for m in legacy_minimum])) - 440
    with pytest.raises(ContextRolloverCapacityError, match="latest exact reader"):
        create_projection(store, messages, 1, budget, version=3)
    projection = create_projection(store, messages, 1, budget, version=4)
    projected = validate_projection(store, projection, messages=messages, base_count=1, version=4)
    assert len(encoded([m.as_dict() for m in projected])) <= budget
    assert projected[0] == messages[0] and projected[-2:] == latest
    archived = validate_projection(store, projection, version=4)
    assert set(archived) == {1, 2, 3, 4}
    for number, (ref, exact) in archived.items():
        original = messages[number * 2]
        assert json.loads(read_artifact(store, ref, version=4)) == exact == original.as_dict()
        before, after = json.loads(original.content), json.loads(projected[number * 2].content)
        assert after["receipt"] == before["receipt"] and after["status"] == before["status"]
        assert after["result"] is None
        assert after["archived_result"] == {"result": number, "size_bytes": ref["size_bytes"]}


def test_compaction_keeps_failure_details_and_rejects_version_substitution(tmp_path):
    store = _environment(tmp_path).artifact_store
    call = ModelToolCall("failed", "fixture_read", {})
    failed = _message(call, {"text": "x" * 10000}, status="failed")
    payload = json.loads(failed.content)
    payload["error"] = "Invalid source path; do not repeat completed effects."
    failed = ModelMessage("tool", encoded(payload).decode(), tool_call_id=call.call_id)
    messages = [ModelMessage("system", "Keep exact failures."), ModelMessage("assistant", "", (call,)), failed]
    projection = create_projection(store, messages, 1, 2500, version=4)
    projected = validate_projection(store, projection, messages=messages, base_count=1, version=4)
    assert json.loads(projected[-1].content)["error"] == payload["error"]
    with pytest.raises(ValueError, match="version differs"):
        validate_projection(store, projection, version=3)
