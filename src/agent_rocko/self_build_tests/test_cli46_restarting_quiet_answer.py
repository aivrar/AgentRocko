"""Check planned restart answers at registry and UI boundaries."""

import unittest
from unittest.mock import patch

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    ApplicationServiceResult, declare_application_service_catalog, quiet_answer,
)
from agent_rocko.first_party_ui import _registry_answer


def test_quiet_answer():
    for capability in ("orchestrators.read", "product.state"):
        assert quiet_answer(capability, "application.restarting")
        for code in ("observability.internal_error", "capability.unavailable"):
            assert not quiet_answer(capability, code)


class RestartAnswers(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.registry = ApplicationServiceRegistry(audit_sink=self.events.append)
        declare_application_service_catalog(self.registry)
        principal = ApplicationPrincipal("tester", "http", (), True, False)
        self.context = ApplicationServiceContext("restart-check", principal)
        self.assertTrue(self.registry.begin_application_maintenance())

    def test_quiet_classification(self):
        test_quiet_answer()

    def test_registry(self):
        for operation in ("invoke", "stream"):
            with self.subTest(operation=operation):
                args = ("product.state", self.context, {})
                if operation == "stream":
                    result = self.registry.stream(*args, self.fail)
                else:
                    result = self.registry.invoke(*args)
                self.assertEqual(result.status, 503)
                self.assertIs(result.ok, False)
                self.assertEqual(result.error_code, "application.restarting")
                self.assertIsNone(result.audit_failure)
                event = self.events.pop()
                self.assertEqual(event["event_type"], f"capability.{operation}.completed")
                self.assertEqual(event["error_code"], result.error_code)

    def test_ui(self):
        cap = "product.state"
        result = self.registry.invoke(cap, self.context, {})
        self.assertEqual(_registry_answer(result, cap, "invoke"),
                         ("completed", None, "application.restarting", None))
        failure = ApplicationServiceResult(self.context.request_id, cap, 503,
                                           error_code="service.unavailable")
        self.assertEqual(_registry_answer(failure, cap, "invoke"),
                         ("failed", "service.unavailable", None, None))

    def test_bypass(self):
        for cap, payload in (("self_build.application_update", {"action": "status"}),
                             ("system.shutdown", {})):
            with patch.object(self.registry, "_invoke") as dispatch:
                self.assertIs(self.registry.invoke(cap, self.context, payload), dispatch.return_value)
                dispatch.assert_called_once_with(cap, self.context, payload)
