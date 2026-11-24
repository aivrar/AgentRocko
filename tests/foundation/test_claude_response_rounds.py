"""Response IDs bound actual SDK responses; num_turns is separate accounting."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
from agent_rocko.native_cli_diagnostics import claude_failure_diagnostics, exit_diagnostics
from .test_claude_sdk_provider import Assistant, Tool, messages, worker


def rows_with_id():
    rows = messages()
    rows[1].message_id = "msg_first_response"
    return rows


@pytest.mark.parametrize("split_blocks", [False, True])
def test_one_response_accepts_accounting_turns_without_increasing_configured_limit(split_blocks):
    rows = rows_with_id()
    rows[-1].num_turns = 2
    if split_blocks:
        rows.insert(2, Assistant(**{**vars(rows[1]), "content": [SimpleNamespace(text="part two")]}))
    value, options = worker(rows)
    assert value["content"] == "Exact answer"
    assert options.max_turns == 1 and options.tools == []


@pytest.mark.parametrize("structured", [False, True])
def test_genuine_extra_response_is_rejected_even_when_accounting_count_is_small(structured):
    rows = rows_with_id()
    limit = 2 if structured else 1
    for index in range(limit):
        rows.insert(-1, Assistant(**{**vars(rows[1]), "message_id": f"msg_extra_{index}"}))
    options = {}
    if structured:
        options["response_schema"] = '{"type":"object"}'
        rows[0].data["tools"] = ["StructuredOutput"]
        rows[1].content = [Tool(name="StructuredOutput")]
        rows[-1].structured_output = {"response": {"type": "assistant", "content": "ok"}}
    with pytest.raises(SdkBoundaryError, match="response limit") as caught:
        worker(rows, **options)
    payload = failure_result(caught.value)
    assert payload["state"] == {"observed_response_count": limit + 1, "response_limit": limit}
    assert "msg_" not in json.dumps(payload)
    detail = claude_failure_diagnostics(payload)
    assert detail["state"] == payload["state"]
    assert detail["reason"] == payload["reason"]
    assert exit_diagnostics(json.dumps(payload).encode(), b"", 0)["summaries"][0]["sdk_state"] == payload["state"]


@pytest.mark.parametrize("identity", [None, "", 7, True, [], "x" * 257, " padded ", "id\nline"])
def test_missing_or_invalid_response_identity_fails_without_heuristic_fallback(identity):
    rows = rows_with_id()
    rows[1].message_id = identity
    with pytest.raises(SdkBoundaryError, match="response identity") as caught:
        worker(rows)
    payload = failure_result(caught.value)
    assert payload["state"] == {"observed_response_count": 0, "response_limit": 1}
    assert set(claude_failure_diagnostics(payload)["state"]) == {"observed_response_count", "response_limit"}


def test_structured_two_responses_share_the_existing_two_response_budget():
    rows = rows_with_id()
    rows[0].data["tools"] = ["StructuredOutput"]
    rows.insert(2, Assistant(**{**vars(rows[1]), "message_id": "msg_format_response",
                              "content": [Tool(name="StructuredOutput")]}))
    rows[-1].num_turns = 3
    rows[-1].stop_reason = "tool_use"
    rows[-1].structured_output = {"response": {"type": "assistant", "content": "ok"}}
    value, options = worker(rows, response_schema='{"type":"object"}')
    assert json.loads(value["content"]) == rows[-1].structured_output["response"]
    assert options.max_turns == 2 and options.allowed_tools == ["StructuredOutput"]


def test_response_count_diagnostics_drop_untrusted_values_and_identifiers():
    value = {"schema_version": 1, "error": "SdkBoundaryError",
             "reason": "SDK exceeded the assistant response limit",
             "state": {"observed_response_count": True, "response_limit": "private limit",
                       "message_id": "private response identity"}}
    assert claude_failure_diagnostics(value)["state"] == {}
    assert "private" not in json.dumps(claude_failure_diagnostics(value))
