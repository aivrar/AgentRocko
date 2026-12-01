"""Focused native diagnostic regressions; no model process is launched."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.native_cli_provider import CodexCliModelAdapter, GrokCliModelAdapter, _CapturedProcess
from agent_rocko.operation_debug_log import OperationDebugLog


def captured(stdout=b'', stderr=b''):
    return _CapturedProcess(returncode=17, stdout=stdout, stderr=stderr,
        stdout_lines=tuple((line, 2_000_000) for line in stdout.splitlines(keepends=True)),
        started_at_ns=1, completed_at_ns=2,
        started_monotonic_ns=1_000_000, completed_monotonic_ns=3_000_000)


class NativeDiagnosticsTests(unittest.TestCase):
    def test_both_adapters_emit_queryable_correlated_failure_receipts(self):
        for adapter_type, provider_id in (
            (CodexCliModelAdapter, "openai.codex-cli"),
            (GrokCliModelAdapter, "xai.grok-cli"),
        ):
            with self.subTest(adapter=adapter_type.__name__), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                root = Path(directory)
                operation_log = OperationDebugLog(root / "logs")
                adapter = adapter_type(
                    executable=sys.executable,
                    workspace_root=root,
                    scratch_root=root,
                    operation_log=operation_log,
                ).bind_caller("packaged-child")
                request = ModelRequest(
                    "packaged-native-receipt", (ModelMessage("user", "bounded request"),)
                )
                raw = b'{"type":"error","error":{"code":"rate_limit_exceeded","status":429}}'
                process = captured(stderr=raw)
                with patch("agent_rocko.native_cli_provider._run_bounded_process", return_value=process):
                    with self.assertRaises(ModelProviderError) as raised:
                        adapter.execute(request)
                # A structured provider code types the failure, so recovery can act on it.
                self.assertEqual(raised.exception.code, "provider_rate_limited")
                self.assertIsNone(raised.exception.status_code)
                self.assertEqual(raised.exception.process_returncode, 17)
                registry = build_application_service_registry((
                    build_log_application_service_binding(OperationDebugLog(root / "logs")),
                ))
                context = ApplicationServiceContext(
                    "packaged-read",
                    ApplicationPrincipal.internal("logs-reader", ("logs:read",)),
                )
                result = registry.invoke(
                    "logs.read", context,
                    {"limit": 10, "event_type": "native_cli.exit_error",
                     "correlation": {"request_id": request.request_id}},
                )
                self.assertTrue(result.ok)
                payload = result.as_dict()["result"]
                self.assertEqual(payload["record_count"], 1)
                record, = payload["records"]
                self.assertEqual(record["event_type"], "native_cli.exit_error")
                self.assertEqual(record["correlation"], {
                    "request_id": request.request_id,
                    "provider_id": provider_id,
                    "caller_id": "packaged-child",
                })
                self.assertRegex(record["event_id"], r"^log-[0-9a-f]{32}$")
                self.assertIn("diagnostic log " + record["event_id"], str(raised.exception))
                self.assertIn(
                    "lookup logs.read correlation request_id=" + request.request_id,
                    str(raised.exception),
                )
                details = record["details"]
                self.assertEqual(details["returncode"], 17)
                self.assertEqual(details["selected_stream"], "stderr")
                self.assertEqual(details["selected_captured_bytes"], len(raw))
                self.assertEqual(details["selected_sha256"], hashlib.sha256(raw).hexdigest())
                self.assertEqual(details["summaries"], [
                    {"stream": "stderr", "code": "rate_limit_exceeded", "http_status": 429}
                ])
                self.assertFalse(list(root.glob("agent-rocko-grok-*.json")))

    def test_failure_logging_never_persists_raw_sensitive_content(self):
        canary = "H14-packaged-private-canary-8d0c71"
        for adapter_type in (CodexCliModelAdapter, GrokCliModelAdapter):
            with self.subTest(adapter=adapter_type.__name__), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                root = Path(directory)
                operation_log = OperationDebugLog(root / "logs")
                adapter = adapter_type(
                    executable=sys.executable,
                    workspace_root=root,
                    scratch_root=root,
                    operation_log=operation_log,
                )
                request = ModelRequest(
                    "packaged-private-request",
                    (ModelMessage("user", "PROMPT-PRIVATE-" + canary),),
                )
                records = [
                    {"type": "error", "error": {
                        "code": "authentication_error", "status": 401,
                        "message": "MESSAGE-PRIVATE-" + canary,
                        "nested": {"token": canary, "encoded": json.dumps({"secret": canary})},
                    }, "arguments": "--api-key   " + canary + " --token = " + canary},
                    {"type": "assistant", "text": "ASSISTANT-PRIVATE-" + canary},
                    {"error": {"code": "UNKNOWN-PRIVATE-" + canary, "status": True}},
                    {"error": {"status": 600, "message": json.dumps({"error": {
                        "code": "invalid_api_key", "status": 403, "message": canary,
                    }})}},
                ]
                stderr = b"\n".join(json.dumps(record).encode() for record in records)
                stderr += b"\n\xff\xfe STDERR-PRIVATE-" + canary.encode() + b"\n"
                stdout = ("STDOUT-PRIVATE-" + canary).encode()
                process = captured(stdout=stdout, stderr=stderr)
                with patch("agent_rocko.native_cli_provider._run_bounded_process", return_value=process):
                    with self.assertRaises(ModelProviderError) as raised:
                        adapter.execute(request)
                self.assertEqual(raised.exception.code, "cli_exit_error")
                self.assertIsNone(raised.exception.status_code)
                self.assertEqual(raised.exception.process_returncode, 17)
                logged = operation_log.tail(
                    limit=10, event_type="native_cli.exit_error",
                    correlation={"request_id": request.request_id},
                )
                self.assertEqual(len(logged), 1)
                details = logged[0]["details"]
                nested_message = records[3]["error"]["message"]
                self.assertEqual(details["summaries"], [
                    {"stream": "stderr", "code": "authentication_error", "http_status": 401},
                    {"stream": "stderr", "unclassified_error_shape": {
                        "fields": ["error"], "error_kind": "object", "error_fields": ["code", "status"],
                        "cli_code_unrecognised": True}},  # Slice 5 (decision D): withheld, and said so.
                    {"stream": "stderr", "unclassified_error_shape": {
                        "fields": ["error"], "error_kind": "object", "error_fields": ["message", "status"],
                        "message_chars": len(nested_message),
                        "message_sha256": hashlib.sha256(nested_message.encode('utf-8')).hexdigest()}},
                ])
                self.assertEqual(details["selected_sha256"], hashlib.sha256(stderr).hexdigest())
                self.assertEqual(details["selected_captured_bytes"], len(stderr))
                self.assertLessEqual(
                    len(json.dumps(details, ensure_ascii=True, separators=(",", ":")).encode("utf-8")),
                    4096,
                )
                durable = operation_log.path.read_bytes()
                observable = durable + json.dumps(logged).encode() + str(raised.exception).encode()
                for forbidden in (
                    canary, "PROMPT-PRIVATE-", "MESSAGE-PRIVATE-", "ASSISTANT-PRIVATE-",
                    "UNKNOWN-PRIVATE-", "STDERR-PRIVATE-", "STDOUT-PRIVATE-", "--api-key", "--token",
                ):
                    self.assertNotIn(forbidden.encode(), observable)
                self.assertNotIn(b"\xff", durable)
                self.assertNotIn(b"\xfe", durable)
                self.assertFalse(list(root.glob("agent-rocko-grok-*.json")))


if __name__ == "__main__":
    unittest.main()
