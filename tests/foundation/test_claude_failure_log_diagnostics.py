"""Background failures retain the same safe SDK facts as foreground errors."""
import json
import sys

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.native_cli_diagnostics import exit_diagnostics
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _captured, _request


def test_sdk_terminal_facts_are_logged_without_untrusted_prose(tmp_path, monkeypatch):
    payload = {"schema_version": 1, "error": "SdkBoundaryError",
               "reason": "SDK did not complete one successful model turn",
               "state": {"terminal_present": True, "is_error": True, "num_turns": 2,
                         "has_denials": False, "has_deferred_tool": False,
                         "observed_model_count": 1, "subtype": "error_max_turns",
                         "stop_reason": "private-stop", "private": "private-secret",
                         "unexpected_tool_names_sha256": ["b" * 64, "private-name"]},
               "result": "private-result"}
    log = OperationDebugLog(tmp_path / "logs")
    adapter = ClaudeSdkModelAdapter(executable=sys.executable, workspace_root=tmp_path,
                                   scratch_root=tmp_path, operation_log=log)
    monkeypatch.setattr(native, "_run_bounded_process", lambda *a, **k: _captured(json.dumps(payload).encode()))
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    record = next(json.loads(line) for line in log.path.read_text().splitlines()
                  if json.loads(line)["event_type"] == "native_cli.response_error")
    summary = record["details"]["summaries"][0]
    assert summary["sdk_reason"] == payload["reason"]
    facts = summary["sdk_state"]
    assert facts["num_turns"] == 2 and facts["subtype"] == "error_max_turns"
    assert facts["unexpected_tool_names_sha256"] == ["b" * 64]
    assert record["details"]["provider_reported_only"] is True
    assert caught.value.code == "provider_failed" and caught.value.status_code is None
    assert "private-" not in log.path.read_text() + str(caught.value)


@pytest.mark.parametrize("shape", [
    {"schema_version": 1, "error": None, "reason": "SDK attempted a native tool outside AR"},
    {"schema_version": 2, "error": "SdkBoundaryError", "reason": "SDK attempted a native tool outside AR"},
    {"schema_version": 1, "type": "assistant", "error": "SdkBoundaryError", "reason": "SDK attempted a native tool outside AR"},
])
def test_nonfailure_or_unrelated_envelopes_cannot_claim_sdk_failure(shape):
    summaries = exit_diagnostics(json.dumps(shape).encode(), b"", 0)["summaries"]
    assert all("sdk_reason" not in summary and "sdk_state" not in summary
               for summary in summaries)
    # An unknown error envelope may retain only an anonymous shape/fingerprint.
    assert "SDK attempted" not in json.dumps(summaries)
