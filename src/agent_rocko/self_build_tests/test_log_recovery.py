"""Guard explicit, nonmutating partial diagnostic log reads."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.log_application_services import build_log_application_service_binding
from agent_rocko.operation_debug_log import OperationDebugLog


class LogRecoveryTests(unittest.TestCase):
    def test_partial_read_requires_opt_in_and_preserves_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            operation_log = OperationDebugLog(Path(directory) / "logs")
            receipt = operation_log.emit(
                level="INFO",
                event_type="fixture.completed",
                component="log-recovery-test",
                message="Fixture completed",
                correlation={"request_id": "packaged-log-recovery"},
                details={"step": "complete"},
                durable=True,
            )
            canary = "packaged-malformed-private-canary-73a91"
            with operation_log.path.open("ab") as stream:
                stream.write(b'{"private":"' + canary.encode("ascii") + b'", broken}\n')
            original = operation_log.path.read_bytes()
            registry = build_application_service_registry((
                build_log_application_service_binding(operation_log),
            ))
            context = ApplicationServiceContext(
                "packaged-recovery-read",
                ApplicationPrincipal.internal("logs-reader", ("logs:read",)),
            )
            for request in ({"limit": 10}, {"limit": 10, "allow_partial": False}):
                with self.subTest(request=request):
                    result = registry.invoke("logs.read", context, request)
                    self.assertFalse(result.ok)
                    self.assertNotIn(canary, json.dumps(result.as_dict()))
                    self.assertEqual(operation_log.path.read_bytes(), original)

            result = registry.invoke(
                "logs.read", context, {"limit": 10, "allow_partial": True},
            )
            self.assertTrue(result.ok)
            payload = result.as_dict()["result"]
            self.assertEqual(payload["state"], "partial")
            self.assertEqual(payload["skipped_records"], 1)
            self.assertEqual(payload["record_count"], 1)
            self.assertEqual(
                [record["event_id"] for record in payload["records"]],
                [receipt["event_id"]],
            )
            self.assertNotIn(canary, json.dumps(result.as_dict()))
            self.assertEqual(operation_log.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
