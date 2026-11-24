from __future__ import annotations

import hashlib
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

import agent_rocko.native_cli_provider as native_cli_provider
from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.native_cli_diagnostics import exit_diagnostics
from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter
from agent_rocko.operation_debug_log import OperationDebugLog

from .test_harness_bootstrap import _configure, model_harness_from_environment
from .test_native_cli_provider import _captured, _request


ADAPTERS = (CodexCliModelAdapter, GrokCliModelAdapter)
CANARY = "H14-private-canary-7f239a"


@pytest.mark.parametrize('record', [
    {'error': CANARY},
    {'error': {'message': CANARY, 'private': CANARY}},
    {'type': 'error', 'error': CANARY},
    {'type': 'turn.failed', 'error': CANARY},
])
def test_unclassified_error_envelopes_preserve_only_a_message_fingerprint(record):
    details = exit_diagnostics(json.dumps(record).encode(), b'', 1)
    shape = details['summaries'][0]['unclassified_error_shape']
    assert shape['message_chars'] == len(CANARY)
    assert shape['message_sha256'] == hashlib.sha256(CANARY.encode()).hexdigest()
    assert CANARY not in json.dumps(details)
    assert 'private' not in shape.get('error_fields', [])
    assert 'code' not in details['summaries'][0]
    assert 'http_status' not in details['summaries'][0]


@pytest.mark.parametrize('record', [
    {'message': CANARY}, {'error': None}, {'error': 42},
    {'type': 'item.completed', 'error': CANARY},
    {'type': 'turn.completed', 'error': {'message': CANARY}},
])
def test_nonerror_records_do_not_gain_unclassified_error_summaries(record):
    details = exit_diagnostics(json.dumps(record).encode(), b'', 0)
    assert details['summaries'] == []
    assert CANARY not in json.dumps(details)


@pytest.mark.parametrize("error", [None, "private-text", {"code":"private-code", "message":CANARY}])
def test_unknown_error_structure_is_content_free_and_not_a_retry_decision(error):
    record = {"type":"error", "message":CANARY, "privateKeyCanary":"private-value"}
    if error is not None:
        record["error"] = error
    details = exit_diagnostics(json.dumps(record).encode(), b"", 1)
    shape = details["summaries"][0]["unclassified_error_shape"]
    assert shape["fields"] == ["type", "message", *(("error",) if error is not None else ())]
    assert shape["error_kind"] == ("absent" if error is None else "object" if isinstance(error,dict) else "string")
    assert shape["message_chars"] == len(CANARY)
    if isinstance(error, dict):
        assert shape["error_fields"] == ["message", "code"]
    encoded = json.dumps(details)
    assert all(value not in encoded for value in (CANARY,"private-text","private-code","privateKeyCanary","private-value"))
    assert details["provider_reported_only"] is True
    assert details["streams"]["stdout"]["unrecognized"] is True
    assert len(json.dumps(details,separators=(",", ":")).encode()) <= 4096


def test_protocol_sequence_retains_error_then_completion_without_reclassifying():
    records = [
        {'type':'thread.started', 'thread_id':CANARY},
        {'type':'turn.started'},
        {'type':'error', 'message':CANARY},
        {'type':'item.completed', 'item':{'text':CANARY}},
        {'type':'turn.completed', 'finish_reason':'stop'},
    ]
    raw = b'\n'.join(json.dumps(row).encode() for row in records)
    details = exit_diagnostics(raw, b'', 0)
    assert details['protocol_events'] == [
        {'stream':'stdout', 'type':row['type'],
         **({'finish_reason':'stop'} if row['type'] == 'turn.completed' else {})}
        for row in records
    ]
    assert details['summaries'] == [{"stream": "stdout", "unclassified_error_shape": {
        "fields": ["type", "message"], "error_kind": "absent", "message_chars": len(CANARY),
        "message_sha256": hashlib.sha256(CANARY.encode()).hexdigest()}}]
    assert details['streams']['stdout']['unrecognized'] is True
    assert details['protocol_events_truncated'] is False
    assert CANARY not in json.dumps(details)


@pytest.mark.parametrize('value', [CANARY, {'type':'turn.failed'}, ['error'], None, 1, True])
def test_unknown_or_nonstring_protocol_fields_are_never_copied(value):
    raw = json.dumps(dict.fromkeys(
        ('type', 'finish_reason', 'stop_reason', 'stopReason', 'status'), value)).encode()
    details = exit_diagnostics(raw, b'', 0)
    assert details['protocol_events'] == []
    assert details['extraction_failed'] is False
    assert CANARY not in json.dumps(details)


def test_grok_protocol_labels_are_recorded_without_private_text():
    raw = json.dumps({'stopReason':'failed', 'response':CANARY, 'error':CANARY}).encode()
    details = exit_diagnostics(raw, b'', 0)
    assert details['protocol_events'] == [{'stream':'stdout', 'stopReason':'failed'}]
    assert details['summaries'] == [{'stream': 'stdout', 'unclassified_error_shape': {
        'fields': ['error'], 'error_kind': 'string', 'message_chars': len(CANARY),
        'message_sha256': hashlib.sha256(CANARY.encode()).hexdigest()}}]
    assert CANARY not in json.dumps(details)


def test_protocol_events_share_parse_budget_and_respect_total_log_size():
    record = {'type':'turn.failed', 'finish_reason':'error', 'stop_reason':'failed',
              'stopReason':'cancelled', 'status':'canceled',
              'error':{'code':'internal_server_error', 'status':500, 'message':CANARY}}
    raw = (json.dumps(record).encode() + b'\n') * 40
    details = exit_diagnostics(raw, raw, 0)
    assert details['protocol_events_truncated'] is True
    assert len(details['protocol_events']) <= 12
    assert sum(row['parse_attempts'] for row in details['streams'].values()) == 32
    assert len(json.dumps(details, separators=(',', ':')).encode()) <= 4096
    assert CANARY not in json.dumps(details)


@pytest.mark.parametrize('adapter_type,document,code', [
    # Source234: the structured code types a reported failure as it already typed an exit error.
    (CodexCliModelAdapter, {'type':'turn.failed', 'error':{'code':'insufficient_quota',
        'status_code':429, 'message':CANARY}}, 'provider_account_unavailable'),
    (GrokCliModelAdapter, {'stopReason':'error', 'error':{'code':'insufficient_quota',
        'status_code':429, 'message':CANARY}}, 'provider_account_unavailable'),
    (CodexCliModelAdapter, {'type':'turn.completed', 'finish_reason':'error',
        'private':CANARY}, 'provider_failed'),
    (GrokCliModelAdapter, {'private':CANARY}, 'invalid_response'),
])
def test_successful_process_exit_with_failed_response_has_queryable_metadata(
    monkeypatch, tmp_path, adapter_type, document, code,
):
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = _adapter(adapter_type, tmp_path, log).bind_caller('semantic-child')
    raw = json.dumps(document).encode() + b'\n'
    executions = []
    def run(*args, **kwargs):
        executions.append(1)
        return _captured(raw)
    monkeypatch.setattr(native_cli_provider, '_run_bounded_process', run)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(_request())
    error = caught.value
    assert error.code == code and error.process_returncode == 0 and error.status_code is None
    assert executions == [1]  # Reported labels cannot authorize another model call.
    records = _read(OperationDebugLog(tmp_path / 'logs'), {'request_id':'native-request-1'})
    assert len(records) == 1
    record = records[0]
    assert record['event_type'] == 'native_cli.response_error'
    assert record['details']['returncode'] == 0
    assert record['correlation']['caller_id'] == 'semantic-child'
    assert record['details']['streams']['stdout']['sha256'] == hashlib.sha256(raw).hexdigest()
    expected = [{'stream':'stdout', 'code':'insufficient_quota', 'http_status':429}] if 'error' in document else []
    assert record['details']['summaries'] == expected
    assert f"diagnostic log {record['event_id']}" in str(error)
    assert 'lookup logs.read correlation request_id=native-request-1' in str(error)
    assert CANARY not in log.path.read_text() + str(error) + json.dumps(records)


@pytest.mark.parametrize('failure_stage', ['emit', 'extraction'])
def test_failed_response_keeps_original_error_when_diagnostics_fail(monkeypatch, tmp_path, failure_stage):
    log = OperationDebugLog(tmp_path / 'logs')
    adapter = _adapter(CodexCliModelAdapter, tmp_path, log)
    raw = b'{"type":"turn.failed","error":{"code":"overloaded_error","status":503}}\n'
    monkeypatch.setattr(native_cli_provider, '_run_bounded_process', lambda *a, **k:_captured(raw))
    target, attribute = (log, 'emit') if failure_stage == 'emit' else (native_cli_provider, 'exit_diagnostics')
    with patch.object(target, attribute, side_effect=RuntimeError(CANARY)):
        with pytest.raises(ModelProviderError) as caught:
            adapter.execute(_request())
    assert caught.value.code == 'provider_failed' and caught.value.process_returncode == 0
    assert CANARY not in str(caught.value)
    assert 'diagnostic log' not in str(caught.value)
    assert _read(log, {'request_id':'native-request-1'}) == []


def _adapter(adapter_type, tmp_path, operation_log=None):
    return adapter_type(
        executable=sys.executable,
        workspace_root=tmp_path,
        scratch_root=tmp_path,
        operation_log=operation_log,
    )


def _read(operation_log, correlation):
    registry = build_application_service_registry(
        (build_log_application_service_binding(operation_log),)
    )
    context = ApplicationServiceContext(
        "h14-log-read",
        ApplicationPrincipal.internal("logs-reader", ("logs:read",)),
    )
    result = registry.invoke(
        "logs.read", context, {"limit": 100, "correlation": correlation}
    )
    assert result.ok, result
    payload = result.as_dict()["result"]
    assert payload["redaction"] == "sanitized_before_durable_write"
    records = payload["records"]
    assert payload["record_count"] == len(records)
    fingerprints = [row for row in records if row['event_type'] == 'native_cli.request_fingerprint']
    for row in fingerprints:
        assert row['level'] == 'INFO'
        assert set(row['details']) == {'body_bytes','leading_instruction_bytes',
            'leading_instruction_sha256','model','provider','response_schema_sha256',
            'native_call_id','response_schema_present','response_schema_bytes',
            'tools_present','tool_count','flags','prefix_sha256'}
        assert CANARY not in json.dumps(row)
    # Request fingerprints are deliberately emitted before failure diagnostics.
    # Keep every other record so unexpected extra failure events still fail.
    # Source173's cleanup row (the CLI deleting the call's conversation) is checked in test_cli_context_gate.
    # Source233's prompt shape (sizes and hashes only) is also written before the call runs.
    for row in records:
        if row['event_type'] == 'native_cli.prompt_shape':
            assert CANARY not in json.dumps(row)
    return [row for row in records if row['event_type'] not in {
        'native_cli.request_fingerprint', 'native_cli.cache_session.deleted', 'native_cli.prompt_shape'}]


def _assert_receipt(error, record, request, adapter, stdout, stderr, code="cli_exit_error"):
    selected = stderr or stdout
    digest = hashlib.sha256(selected).hexdigest()
    assert error.code == code  # A structured provider code now types the failure; the receipt is unchanged.
    assert error.status_code is None and error.process_returncode == 17
    assert f"sha256={digest} bytes={len(selected)}" in str(error)
    assert f"diagnostic log {record['event_id']}" in str(error)
    assert f"lookup logs.read correlation request_id={request.request_id}" in str(error)
    assert record["event_type"] == "native_cli.exit_error"
    assert record["component"] == "harness.native-cli"
    assert record["level"] == "ERROR"
    expected = {
        "request_id": request.request_id,
        "provider_id": adapter.route.provider_id,
    }
    if "AR_MCP_CALLER_ID" in adapter.environment:
        expected["caller_id"] = adapter.environment["AR_MCP_CALLER_ID"]
    assert record["correlation"] == expected
    details = record["details"]
    assert details["returncode"] == 17
    assert details["selected_stream"] == ("stderr" if stderr else "stdout")
    assert details["selected_captured_bytes"] == len(selected)
    assert details["selected_sha256"] == digest
    assert details["provider_reported_only"] is True
    for name, raw in (("stdout", stdout), ("stderr", stderr)):
        assert details["streams"][name]["captured_bytes"] == len(raw)
        assert details["streams"][name]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert len(json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) <= 4096


@pytest.mark.parametrize("adapter_type", ADAPTERS)
@pytest.mark.parametrize("selected_stream", ("stderr", "stdout"))
def test_failure_receipt_is_queryable_without_captured_content(
    monkeypatch, tmp_path, adapter_type, selected_stream
):
    operation_log = OperationDebugLog(tmp_path / "logs")
    adapter = _adapter(adapter_type, tmp_path, operation_log).bind_caller("h14-child")
    request = ModelRequest(
        "h14-sensitive-request",
        (ModelMessage("user", "PROMPT-PRIVATE-" + CANARY),),
    )
    diagnostic = json.dumps({
        "type": "error",
        "error": {
            "code": "rate_limit_exceeded",
            "status_code": 429,
            "message": "MESSAGE-PRIVATE-" + CANARY,
            "nested": {"token": CANARY, "encoded": json.dumps({"secret": CANARY})},
        },
        "assistant": "ASSISTANT-PRIVATE-" + CANARY,
        "arguments": "--api-key   " + CANARY + " --token = " + CANARY,
    }).encode("utf-8") + b"\n" + b"\xff\xfe NONUTF8-PRIVATE-" + CANARY.encode() + b"\n"
    stdout = b"STDOUT-PRIVATE-" + CANARY.encode()
    stderr = diagnostic
    if selected_stream == "stdout":
        stdout, stderr = diagnostic, b""
    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process",
        lambda *args, **kwargs: _captured(stdout, stderr=stderr, returncode=17),
    )
    with pytest.raises(ModelProviderError) as raised:
        adapter.execute(request)
    # Reopen the main root and read through the actual application service.
    reopened = OperationDebugLog(tmp_path / "logs")
    records = _read(reopened, {"request_id": request.request_id})
    assert len(records) == 1
    _assert_receipt(raised.value, records[0], request, adapter, stdout, stderr, code="provider_rate_limited")
    assert records[0]["details"]["summaries"] == [
        {"stream": selected_stream, "code": "rate_limit_exceeded", "http_status": 429}
    ]
    assert records[0]["details"]["streams"][selected_stream]["decode_failures"] >= 1
    persisted = operation_log.path.read_bytes()
    observable = persisted + json.dumps(records).encode() + str(raised.value).encode()
    for forbidden in (
        CANARY, "PROMPT-PRIVATE-", "MESSAGE-PRIVATE-", "ASSISTANT-PRIVATE-",
        "STDOUT-PRIVATE-", "NONUTF8-PRIVATE-", "--api-key", "--token",
    ):
        assert forbidden.encode() not in observable
    assert b"\xff" not in persisted
    assert b"\xfe" not in persisted
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize(
    "record, expected",
    [
        ({"error": {"code": "authentication_error", "status": 401}},
         {"code": "authentication_error", "http_status": 401}),
        ({"type": "turn.failed", "error": {"code": "overloaded_error", "status_code": 503}},
         {"code": "overloaded_error", "http_status": 503}),
        ({"type": "error", "error": {"status": True, "status_code": 429}},
         {"http_status": 429}),
        ({"type": "error", "error": {"code": "private-unknown-code", "status": 500}},
         {"http_status": 500, "cli_code_unrecognised": True}),  # Slice 5: withheld, and said so.
        ({"type": "assistant", "error": {"code": "invalid_api_key", "status": 401}}, {}),
        ({"code": "invalid_api_key", "status": 401}, {}),
        ({"error": "authentication_error"}, {}),
        ({"nested": {"error": {"code": "invalid_api_key", "status": 401}}}, {}),
        ({"error": {"message": json.dumps({"error": {"code": "invalid_api_key", "status": 401}})}}, {}),
        ({"error": {"code": "private-unknown-code"}}, {}),
    ],
)
def test_only_approved_structured_error_envelopes_supply_labels(record, expected):
    details = exit_diagnostics(b"", json.dumps(record).encode(), 17)
    labels = [row for row in details["summaries"] if "unclassified_error_shape" not in row]
    assert labels == ([{"stream": "stderr", **expected}] if expected else [])
    assert all("code" not in row and "http_status" not in row
               for row in details["summaries"] if "unclassified_error_shape" in row)
    assert details["extraction_failed"] is False
    assert "private-unknown-code" not in json.dumps(details)


@pytest.mark.parametrize("record, where", [
    ({"type": "error", "error": {"code": "private-unknown-code", "status": 500}}, "label"),
    ({"type": "error", "error": {"code": "private-unknown-code", "message": "private-text"}}, "shape"),
    ({"type": "turn.failed", "error": {"type": "private_kind", "message": "read ECONNRESET"}}, "pattern"),
    ({"type": "error", "code": "private-unknown-code", "message": "private-text"}, "shape"),
])
def test_slice5_an_unapproved_cli_code_is_withheld_and_marked(record, where):
    """Slice 5: an unknown code or error type stays private; the row says one existed (a fixed boolean)."""
    summary, = exit_diagnostics(json.dumps(record).encode(), b"", 1)["summaries"]
    marked = summary["unclassified_error_shape"] if where == "shape" else summary
    assert marked["cli_code_unrecognised"] is True
    encoded = json.dumps(summary)
    assert all(value not in encoded for value in ("private-unknown-code", "private_kind", "private-text"))


@pytest.mark.parametrize("record", [
    {"type": "error", "error": {"code": "invalid_api_key", "status": 401}},
    {"type": "error", "message": "private-text"},
])
def test_slice5_an_approved_or_absent_code_is_not_marked(record):
    assert "cli_code_unrecognised" not in json.dumps(exit_diagnostics(json.dumps(record).encode(), b"", 1))


@pytest.mark.parametrize("status", [True, False, 99, 600, -1, "429", 429.0, None])
def test_invalid_http_status_values_are_not_retained(status):
    raw = json.dumps({
        "type": "error",
        "error": {"code": "insufficient_quota", "status": status, "status_code": status},
    }).encode()
    details = exit_diagnostics(b"", raw, 17)
    assert details["summaries"] == [{"stream": "stderr", "code": "insufficient_quota"}]


def test_plain_stderr_can_offer_only_an_advisory_safe_category():
    raw = b'Error: rate limit exceeded. secret-token-DO-NOT-RETAIN /private/path\n'
    details = exit_diagnostics(b'', raw, 1)
    assert details['stderr_text_category'] == 'rate_limit_exceeded'
    assert details['stderr_category_scope'] == 'fixed_pattern_not_verified'
    encoded = json.dumps(details)
    assert 'secret-token-DO-NOT-RETAIN' not in encoded and '/private/path' not in encoded
    assert details['selected_sha256'] == hashlib.sha256(raw).hexdigest()


def test_plain_stderr_unknown_or_malformed_json_never_invents_a_category():
    unknown = exit_diagnostics(b'', b'CLI exited for an unknown reason', 1)
    malformed = exit_diagnostics(b'', b'{"error":"rate limit exceeded"', 1)
    assert 'stderr_text_category' not in unknown
    assert 'stderr_text_category' not in malformed


def test_plain_stderr_category_respects_inspection_window_and_utf8_boundary():
    outside_window = b'x' * 9000 + b'rate limit exceeded' + b'x' * 9000
    invalid_utf8 = b'authentication failed\n\xff'
    stdout_only = exit_diagnostics(b'rate limit exceeded', b'', 1)
    assert 'stderr_text_category' not in exit_diagnostics(b'', outside_window, 1)
    assert 'stderr_text_category' not in exit_diagnostics(b'', invalid_utf8, 1)
    assert 'stderr_text_category' not in stdout_only


def test_oversized_plain_stderr_keeps_tail_category_when_utf8_is_cut():
    raw = b'x' * 8191 + '\u00e9'.encode('utf-8') + b'x' * 9000 + b'\nError: rate limit exceeded\n'
    details = exit_diagnostics(b'', raw, 1)
    assert details['stderr_text_category'] == 'rate_limit_exceeded'
    assert details['stderr_category_scope'] == 'fixed_pattern_not_verified'


def test_inspection_window_omits_an_incomplete_tail():
    first = b'{"error":{"code":"rate_limit_exceeded","status":429}}\n'
    # The second document closes beyond the inspection window. Its approved
    # fields must not be extracted from the visible, incomplete prefix.
    tail = b'{"error":{"code":"invalid_api_key","status":401,"message":"'
    raw = first + tail + b"x" * (16 * 1024) + b'"}}\n'
    details = exit_diagnostics(b"", raw, 17)
    assert details["summaries"] == [
        {"stream": "stderr", "code": "rate_limit_exceeded", "http_status": 429}
    ]
    metadata = details["streams"]["stderr"]
    assert metadata["inspection_window_bytes"] == 16 * 1024
    assert metadata["inspection_truncated"] is True
    assert metadata["incomplete_tail_omitted"] is True
    assert metadata["captured_bytes"] == len(raw)
    assert metadata["sha256"] == hashlib.sha256(raw).hexdigest()
    assert details["selected_sha256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("noise_stream", ["stdout", "stderr"])
@pytest.mark.parametrize("noise", [b"{}\n", (CANARY + " unstructured warning\n").encode()])
def test_noisy_stream_cannot_exclude_other_stream_failure(noise_stream, noise):
    failure = json.dumps({"type":"turn.failed", "error":{
        "code":"authentication_error", "status":401, "message":CANARY}}).encode()
    streams = {noise_stream:noise * 40, "stdout" if noise_stream == "stderr" else "stderr":failure}
    stdout, stderr = streams["stdout"], streams["stderr"]
    details = exit_diagnostics(stdout, stderr, 17)
    failure_stream = "stdout" if noise_stream == "stderr" else "stderr"
    assert sum(item["parse_attempts"] for item in details["streams"].values()) == 17
    assert details["streams"][noise_stream]["record_limit_reached"] is True
    assert details["streams"][failure_stream]["record_limit_reached"] is False
    assert details["streams"][failure_stream]["parse_attempts"] == 1
    assert details["summaries"] == [{"stream":failure_stream,"code":"authentication_error","http_status":401}]
    assert details["protocol_events"] == [{"stream":failure_stream,"type":"turn.failed"}]
    assert details["streams"][failure_stream]["sha256"] == hashlib.sha256(failure).hexdigest()
    assert CANARY not in json.dumps(details)


def test_jsonl_summaries_are_capped_and_details_fit_utf8_budget():
    raw = b"\n".join(
        json.dumps({"error": {
            "code": "internal_server_error", "status": 500,
            "message": CANARY + "\u2603" * 50,
        }}).encode("utf-8")
        for _ in range(12)
    ) + b"\n"
    details = exit_diagnostics(raw, raw, 17)
    assert len(details["summaries"]) == 8
    assert all(item["code"] == "internal_server_error" and item["http_status"] == 500
               for item in details["summaries"])
    assert [item["stream"] for item in details["summaries"]] == ["stderr"] * 4 + ["stdout"] * 4
    assert details["summary_truncated"] is True
    assert sum(item["parse_attempts"] for item in details["streams"].values()) <= 32
    encoded = json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    assert len(encoded) <= 4096
    assert CANARY.encode() not in encoded


@pytest.mark.parametrize("raw", [
    b'{"error":{"code":"invalid_api_key","code":"authentication_error","status":401}}',
    b'{"error":{"code":"invalid_api_key","status":401},"nested":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
])
def test_duplicate_keys_and_deep_documents_yield_metadata_only(raw):
    details = exit_diagnostics(b"", raw, 17)
    assert details["summaries"] == []
    assert details["streams"]["stderr"]["parse_failures"] >= 1
    assert details["streams"]["stderr"]["unrecognized"] is True
    assert details["selected_sha256"] == hashlib.sha256(raw).hexdigest()
    assert details["selected_captured_bytes"] == len(raw)
    assert "invalid_api_key" not in json.dumps(details)


@pytest.mark.parametrize("adapter_type", ADAPTERS)
@pytest.mark.parametrize("failure_stage", ["emit", "extraction"])
def test_secondary_diagnostic_failure_preserves_original_cli_error(
    monkeypatch, tmp_path, adapter_type, failure_stage
):
    operation_log = OperationDebugLog(tmp_path / "logs")
    adapter = _adapter(adapter_type, tmp_path, operation_log)
    raw = b'{"error":{"code":"invalid_api_key","status":401}}'
    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process",
        lambda *args, **kwargs: _captured(b"", stderr=raw, returncode=17),
    )
    target, attribute = (
        (operation_log, "emit") if failure_stage == "emit"
        else (native_cli_provider, "exit_diagnostics")
    )
    with patch.object(target, attribute, side_effect=RuntimeError(CANARY)):
        with pytest.raises(ModelProviderError) as raised:
            adapter.execute(_request())
    error = raised.value
    # Typed before the log write fails; with no extraction there is nothing to type.
    assert error.code == ("provider_account_unavailable" if failure_stage == "emit" else "cli_exit_error")
    assert error.status_code is None and error.process_returncode == 17
    assert f"sha256={hashlib.sha256(raw).hexdigest()} bytes={len(raw)}" in str(error)
    assert CANARY not in str(error)
    assert "diagnostic log " not in str(error)
    assert "lookup logs.read" not in str(error)
    assert _read(operation_log, {"request_id": "native-request-1"}) == []
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize("adapter_type", ADAPTERS)
@pytest.mark.parametrize("bad_field", ["not_dict", "event_id", "event_type", "correlation", "details", "returncode"])
def test_unconfirmed_emit_receipts_never_become_log_references(
    monkeypatch, tmp_path, adapter_type, bad_field
):
    operation_log = OperationDebugLog(tmp_path / "logs")
    adapter = _adapter(adapter_type, tmp_path, operation_log)
    request = _request()
    raw = b'{"error":{"code":"model_not_found","status":404}}'
    correlation = {"request_id": request.request_id, "provider_id": adapter.route.provider_id}
    if "AR_MCP_CALLER_ID" in adapter.environment:
        correlation["caller_id"] = adapter.environment["AR_MCP_CALLER_ID"]
    receipt = {
        "event_id": "log-" + "a" * 32,
        "event_type": "native_cli.exit_error",
        "correlation": correlation,
        "details": {"returncode": 17},
    }
    if bad_field == "not_dict":
        receipt = None
    elif bad_field == "returncode":
        receipt["details"] = {"returncode": 99}
    else:
        receipt[bad_field] = {
            "event_id": CANARY,
            "event_type": "unrelated.event",
            "correlation": {**correlation, "request_id": "another-request"},
            "details": CANARY,
        }[bad_field]
    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process",
        lambda *args, **kwargs: _captured(b"", stderr=raw, returncode=17),
    )
    with patch.object(operation_log, "emit", return_value=receipt) as emit:
        with pytest.raises(ModelProviderError) as raised:
            adapter.execute(request)
    failures = [call for call in emit.call_args_list if call.kwargs.get('event_type') == 'native_cli.exit_error']
    assert len(failures) == 1
    assert raised.value.code == "cli_exit_error"
    assert raised.value.status_code is None and raised.value.process_returncode == 17
    assert hashlib.sha256(raw).hexdigest() in str(raised.value)
    assert "diagnostic log " not in str(raised.value)
    assert "lookup logs.read" not in str(raised.value)
    assert CANARY not in str(raised.value)
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize("adapter_type", ADAPTERS)
def test_direct_constructor_without_logger_keeps_exit_contract(monkeypatch, tmp_path, adapter_type):
    adapter = _adapter(adapter_type, tmp_path)
    raw = ("unstructured stderr " + CANARY).encode()
    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process",
        lambda *args, **kwargs: _captured(b"", stderr=raw, returncode=17),
    )
    with pytest.raises(ModelProviderError) as raised:
        adapter.execute(_request())
    assert raised.value.code == "cli_exit_error"
    assert raised.value.status_code is None and raised.value.process_returncode == 17
    assert hashlib.sha256(raw).hexdigest() in str(raised.value)
    assert CANARY not in str(raised.value)
    assert "diagnostic log " not in str(raised.value)
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


@pytest.mark.parametrize("adapter_type", ADAPTERS)
def test_concurrent_bound_callers_keep_exact_private_log_correlation(
    monkeypatch, tmp_path, adapter_type
):
    operation_log = OperationDebugLog(tmp_path / "logs")
    adapter = _adapter(adapter_type, tmp_path, operation_log)
    original_environment = dict(adapter.environment)
    barrier = threading.Barrier(2)
    raw = b'{"error":{"code":"overloaded_error","status":503}}'
    captured = _captured(b"", stderr=raw, returncode=17)

    def run(*args, **kwargs):
        barrier.wait(timeout=10)
        return captured

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)

    def execute(caller):
        bound = adapter.bind_caller(caller)
        assert bound.operation_log is operation_log
        assert bound.environment["AR_MCP_CALLER_ID"] == caller
        request = ModelRequest("request-" + caller, (ModelMessage("user", CANARY),))
        with pytest.raises(ModelProviderError) as raised:
            bound.execute(request)
        return caller, bound, request, raised.value

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, ("child-one", "child-two")))
    event_ids = set()
    for caller, bound, request, error in results:
        records = _read(operation_log, {"caller_id": caller})
        assert len(records) == 1
        _assert_receipt(error, records[0], request, bound, b"", raw)
        event_ids.add(records[0]["event_id"])
        other = "child-two" if caller == "child-one" else "child-one"
        assert other not in json.dumps(records)
        assert other not in str(error)
    assert len(event_ids) == 2
    assert adapter.environment == original_environment
    assert CANARY not in operation_log.path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("agent-rocko-grok-*.json"))


def test_bootstrap_worker_and_reviewer_write_to_shared_main_log(monkeypatch, tmp_path):
    _configure(monkeypatch, tmp_path)
    monkeypatch.setenv("AR_HARNESS_WORKER_TRANSPORT", "codex_cli")
    monkeypatch.setenv("AR_HARNESS_REVIEWER_TRANSPORT", "grok_cli")
    monkeypatch.setenv("AR_HARNESS_WORKER_EXECUTABLE", sys.executable)
    monkeypatch.setenv("AR_HARNESS_REVIEWER_EXECUTABLE", sys.executable)
    monkeypatch.delenv("AR_HARNESS_WORKER_ENDPOINT")
    monkeypatch.delenv("AR_HARNESS_REVIEWER_ENDPOINT")
    bootstrap = model_harness_from_environment()
    worker, reviewer = bootstrap.runtime.worker, bootstrap.runtime.reviewer
    assert isinstance(worker, CodexCliModelAdapter)
    assert isinstance(reviewer, GrokCliModelAdapter)
    assert isinstance(worker.operation_log, OperationDebugLog)
    assert reviewer.operation_log is worker.operation_log
    main_log = OperationDebugLog(tmp_path / "logs")
    assert worker.operation_log.path.resolve() == main_log.path.resolve()
    raw = b'{"type":"turn.failed","error":{"code":"context_length_exceeded","status":400}}'
    monkeypatch.setattr(
        native_cli_provider, "_run_bounded_process",
        lambda *args, **kwargs: _captured(b"", stderr=raw, returncode=17),
    )
    event_ids = set()
    for role, adapter, provider_id in (
        ("worker", worker, "openai.codex-cli"),
        ("reviewer", reviewer, "xai.grok-cli"),
    ):
        assert adapter.route.provider_id == provider_id
        request = ModelRequest("bootstrap-" + role, (ModelMessage("user", CANARY),))
        with pytest.raises(ModelProviderError) as raised:
            adapter.execute(request)
        records = [row for row in _read(main_log, {"request_id": request.request_id})
                   if row["component"] != "harness.model-call-watch"]
        assert len(records) == 1
        _assert_receipt(raised.value, records[0], request, adapter, b"", raw, code="context_budget_exhausted")
        assert records[0]["details"]["summaries"] == [
            {"stream": "stderr", "code": "context_length_exceeded", "http_status": 400}
        ]
        event_ids.add(records[0]["event_id"])
        assert not list(adapter.scratch_root.glob("agent-rocko-grok-*.json"))
    assert len(event_ids) == 2
    assert CANARY not in main_log.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("padding", [b"{}\n" * 100, b"{}\n" * 10000], ids=["short-noise", "long-noise"])
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_terminal_failure_survives_progress_noise_with_same_inspection_limits(padding, stream):
    failure = json.dumps({"type": "turn.failed", "error": {
        "code": "context_length_exceeded", "status": 400, "message": CANARY}}).encode()
    raw = padding + failure
    details = exit_diagnostics(raw if stream == "stdout" else b"",
                               raw if stream == "stderr" else b"", 0)
    assert details["summaries"] == [{"stream": stream, "code": "context_length_exceeded", "http_status": 400}]
    assert details["protocol_events"][-1] == {"stream": stream, "type": "turn.failed"}
    assert details["streams"][stream]["parse_attempts"] <= 32
    assert details["streams"][stream]["inspection_window_bytes"] <= 16384
    assert CANARY not in json.dumps(details)
    assert len(json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode()) <= 4096


def test_terminal_protocol_label_survives_recognized_progress_and_summary_limits():
    noise = b'{"type":"item.completed"}\n' * 10000
    failed = b'{"type":"turn.failed","error":{"code":"unclassified_private_code"}}'
    details = exit_diagnostics(noise + failed, b"", 0)
    assert details["protocol_events"][-1] == {"stream": "stdout", "type": "turn.failed"}
    assert details["protocol_events_truncated"] is True
    errors = b'{"type":"error","error":{"code":"rate_limit_exceeded"}}\n' * 100
    final = b'{"type":"turn.failed","error":{"code":"context_length_exceeded"}}'
    details = exit_diagnostics(errors + final, b"", 0)
    assert details["summaries"][-1]["code"] == "context_length_exceeded"
    assert details["summary_truncated"] is True
    assert len(details["summaries"]) <= 8
