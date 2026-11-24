"""A refused native SDK call leaves useful evidence without its private name."""
import hashlib
import json
import sys

import pytest

from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.claude_sdk_worker import SdkBoundaryError, failure_result
from agent_rocko.model_provider import ModelProviderError
from .test_claude_sdk_provider import Tool, messages, worker
from .test_native_cli_provider import _captured


@pytest.mark.parametrize("names", [
    ["Bash"],
    ["application.orchestrators.create_workflow", "private-secret-tool-name"],
    [f"private-tool-{index}" for index in range(12)],
])
def test_rejected_native_calls_retain_bounded_name_fingerprints_only(tmp_path, names):
    rows = messages()
    rows[0].data["tools"] = ["StructuredOutput"]
    rows[1].content = [Tool(name="StructuredOutput")] + [Tool(name=name) for name in names]
    with pytest.raises(SdkBoundaryError, match="native tool outside AR") as caught:
        worker(rows, response_schema='{"type":"object"}')
    payload = failure_result(caught.value)
    expected = {
        "unexpected_tool_count": len(names),
        "unexpected_tool_names_sha256": [hashlib.sha256(name.encode()).hexdigest() for name in names[:8]],
        "unexpected_tool_names_truncated": len(names) > 8,
    }
    assert payload["state"] == expected
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as parent:
        adapter._parse(_captured(json.dumps(payload).encode()))
    assert parent.value.code == "invalid_tool_protocol"
    assert json.loads(str(parent.value).split("; ", 1)[1]) == expected
    assert all(name not in json.dumps(payload) + str(parent.value) for name in names)


@pytest.mark.parametrize("count", [-1, True, "private-count", 1_000_001])
def test_parent_rejects_untrusted_diagnostic_shapes_without_leaking_names(tmp_path, count):
    good_hash = "a" * 64
    payload = {
        "schema_version": 1, "error": "SdkBoundaryError", "reason": "SDK attempted a native tool outside AR",
        "state": {"unexpected_tool_count": count,
                  "unexpected_tool_names_sha256": [good_hash, "private-secret", "A" * 64, {}, True] + [good_hash] * 12,
                  "unexpected_tool_names_truncated": "private-flag"},
    }
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    with pytest.raises(ModelProviderError) as parent:
        adapter._parse(_captured(json.dumps(payload).encode()))
    assert "private" not in str(parent.value)
    facts = json.loads(str(parent.value).split("; ", 1)[1])
    assert facts == {"unexpected_tool_names_sha256": [good_hash] * 4}
