"""Exact public Codex diagnostic text is evidence, never retry authority."""
import json
import sys

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.native_cli_diagnostics import exit_diagnostics
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_cli_provider import _captured, _request


REPORTED = "workspace routing discovery unauthorized (401)"
HINT = "workspace routing returned 401; check portable account/workspace access"


@pytest.mark.parametrize("record", [
    {"type": "error", "message": REPORTED},
    {"type": "turn.failed", "error": {"message": REPORTED}},
])
def test_exact_public_failure_gets_only_bounded_provider_reported_metadata(record):
    details = exit_diagnostics(json.dumps(record).encode(), b"", 0)
    assert details["provider_reported_only"] is True
    assert details["summaries"] == [{"stream": "stdout", "reason": "workspace_routing_unauthorized", "http_status": 401}]
    assert REPORTED not in json.dumps(details)


@pytest.mark.parametrize("record", [
    {"type": "assistant", "error": {"message": REPORTED}},
    {"type": "item.completed", "message": REPORTED},
    {"type": "turn.completed", "error": {"message": REPORTED}},
    {"error": {"message": REPORTED}},
    {"type": "error", "message": "Reconnecting... 1/5 (" + REPORTED + ")"},
    {"type": "turn.failed", "error": {"message": REPORTED + " private-canary"}},
    {"type": "turn.failed", "error": {"message": REPORTED.upper()}},
    {"type": "turn.failed", "error": {"message": [REPORTED]}},
])
def test_similar_or_nonerror_text_cannot_supply_the_reason(record):
    details = exit_diagnostics(json.dumps(record).encode(), b"", 0)
    # A shape-only summary (field names, lengths, a digest) may remain; it never carries a reason or the text.
    assert all("reason" not in summary and set(summary) <= {"stream", "unclassified_error_shape"}
               for summary in details["summaries"])
    assert "private-canary" not in json.dumps(details)


@pytest.mark.parametrize("with_log", [False, True])
def test_clear_hint_preserves_failure_code_status_and_single_execution(tmp_path, monkeypatch, with_log):
    log = OperationDebugLog(tmp_path / "logs") if with_log else None
    adapter = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path,
                                        scratch_root=tmp_path, operation_log=log)
    calls = []
    raw = json.dumps({"type": "turn.failed", "error": {"message": REPORTED}}).encode()
    def run(*args, **kwargs):
        calls.append(1)
        return _captured(raw)
    monkeypatch.setattr(native, "_run_bounded_process", run)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    assert calls == [1]
    assert caught.value.code == "provider_failed"
    assert caught.value.status_code is None  # Provider wording is not a verified HTTP response.
    assert HINT in str(caught.value)
    assert "expired" not in str(caught.value)
    if log:
        # The fingerprint and call-watch rows come first; the failure's own row carries the summaries.
        records = [row for row in map(json.loads, log.path.read_text().splitlines())
                   if row["event_type"] == "native_cli.response_error"]
        assert len(records) == 1
        assert records[0]["details"]["summaries"][0]["reason"] == "workspace_routing_unauthorized"


def test_reconnect_error_can_still_finish_successfully(tmp_path, monkeypatch):
    adapter = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    rows = [{"type": "error", "message": REPORTED},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Recovered."}},
            {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}]
    def run(command, **kwargs):
        for row in rows:
            kwargs["on_stdout_line"](json.dumps(row).encode())
        return _captured(b"\n".join(json.dumps(row).encode() for row in rows))
    monkeypatch.setattr(native, "_run_bounded_process", run)
    assert adapter.execute(_request()).content == "Recovered."
