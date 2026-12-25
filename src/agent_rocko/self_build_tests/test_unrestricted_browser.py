"""Regression tests for Wave 7 opt-in Unrestricted Browser Mode."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.browser_control import (
    BrowserBackendAvailability,
    BrowserControlForbidden,
    BrowserControlInvalidRequest,
    BrowserControlRuntime,
    BrowserNavigationPolicy,
    BrowserNavigationRejected,
    build_browser_control_application_service_binding,
)
from agent_rocko.harness_settings import (
    PERSON_ONLY_SETTINGS,
    defaults,
    normalize_settings,
    person_only_changes,
    unrestricted_browser_enabled,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.task_browser_permissions import UNRESTRICTED_ACTIONS, permits_unrestricted


class _FakeDriver:
    backend_id = "playwright"

    def __init__(self, navigation_policy: BrowserNavigationPolicy):
        self._policy = navigation_policy
        self.active_policy = "public"
        self.visited: list[tuple[str, str]] = []
        self.closed = False

    def navigate(self, url: str, *, policy: str, timeout_ms: int):
        self._policy.validate(url, policy=policy)
        self.active_policy = policy
        self.visited.append((url, policy))
        return {"url": url, "title": f"Page {url}", "title_truncated": False}

    def screenshot(self, *, full_page: bool, timeout_ms: int) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    def close(self) -> bool:
        self.closed = True
        return True


class _FakeDriverFactory:
    def __init__(self):
        self.drivers: list[_FakeDriver] = []

    def availability(self):
        return (BrowserBackendAvailability("playwright", True, "1.60.0", True, "ready"),)

    def open_session(self, *, viewport, navigation_policy, device=None, startup_trace=None):
        driver = _FakeDriver(navigation_policy)
        self.drivers.append(driver)
        return driver


class UnrestrictedBrowserTests(unittest.TestCase):
    def test_harness_settings_default_off_person_only_and_strict_bool(self):
        base = defaults()
        self.assertNotIn("unrestricted_browser", base)
        self.assertFalse(unrestricted_browser_enabled(base))
        self.assertFalse(unrestricted_browser_enabled(None))
        self.assertIn("unrestricted_browser", PERSON_ONLY_SETTINGS)

        enabled = normalize_settings({**base, "unrestricted_browser": True})
        self.assertTrue(unrestricted_browser_enabled(enabled))
        self.assertEqual(person_only_changes(base, enabled), ["unrestricted_browser"])
        self.assertEqual(person_only_changes(enabled, base), ["unrestricted_browser"])

        with self.assertRaises(ValueError):
            normalize_settings({**base, "unrestricted_browser": "yes"})

    def test_navigation_policy_and_proxy_admit_public_localhost_and_lan_only_when_unrestricted(self):
        def fake_resolver(host: str, port: int):
            mapping = {
                "example.com": ("93.184.216.34",),
                "localhost": ("127.0.0.1",),
                "lan.local": ("192.168.1.25",),
            }
            return mapping.get(host, ("93.184.216.34",))

        standard = BrowserNavigationPolicy(resolver=fake_resolver)
        with self.assertRaises(BrowserNavigationRejected):
            standard.validate("http://127.0.0.1:10190/", policy="public")
        with self.assertRaises(BrowserNavigationRejected):
            standard.validate("http://127.0.0.1:10190/", policy="unrestricted")
        with self.assertRaises(BrowserNavigationRejected):
            standard.connection_addresses("127.0.0.1", 10190, "unrestricted")

        unrestricted = standard.for_unrestricted()
        for url in (
            "https://example.com/docs",
            "http://127.0.0.1:8080/",
            "http://192.168.1.25:8080/dashboard",
            "ws://127.0.0.1:8080/ws",
        ):
            decision = unrestricted.validate(url, policy="unrestricted")
            self.assertEqual(decision.policy, "unrestricted")
        self.assertEqual(unrestricted.connection_addresses("127.0.0.1", 8080, "unrestricted"), ("127.0.0.1",))
        self.assertEqual(unrestricted.connection_addresses("192.168.1.25", 8080, "unrestricted"), ("192.168.1.25",))
        # SEC-2: Agent Rocko's own owner UI origin on loopback port 10190 is ALWAYS forbidden.
        for blocked in ("http://127.0.0.1:10190/", "ws://127.0.0.1:10190/ws", "http://localhost:10190/"):
            with self.assertRaises(BrowserNavigationRejected):
                unrestricted.validate(blocked, policy="unrestricted")
        with self.assertRaises(BrowserNavigationRejected):
            unrestricted.connection_addresses("127.0.0.1", 10190, "unrestricted")
        # Embedded URL credentials remain forbidden even in unrestricted mode.
        with self.assertRaises(BrowserNavigationRejected):
            unrestricted.validate("http://user:pass@127.0.0.1:8080/", policy="unrestricted")

        proxy = BrowserConnectionProxy(lambda h, p, pol: unrestricted.connection_addresses(h, p, pol))
        try:
            proxy.set_policy("unrestricted")
            proxy.set_policy("public")
            with self.assertRaises(ValueError):
                proxy.set_policy("bogus")
        finally:
            proxy.close()

    def test_runtime_enforces_opt_in_blocks_upgrades_and_revokes_live_sessions_on_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            artifacts = ProductArtifactStore(Path(tmp) / "artifacts")
            factory = _FakeDriverFactory()
            flag = {"on": False}
            policy = BrowserNavigationPolicy(resolver=lambda host, port: ("93.184.216.34",))
            broker = GlobalResourceBroker(
                Path(tmp) / "resources.sqlite3",
                ResourceBudget(
                    ResourceVector(
                        8_000,
                        16_000_000_000,
                        64,
                        500_000_000,
                        500_000_000,
                        {},
                        network_receive_bytes_per_second=500_000_000,
                        network_send_bytes_per_second=500_000_000,
                    ),
                    ResourceVector(
                        1_000,
                        1_000_000_000,
                        8,
                        10_000_000,
                        10_000_000,
                        {},
                        network_receive_bytes_per_second=10_000_000,
                        network_send_bytes_per_second=10_000_000,
                    ),
                    ResourceVector(0, 0, 0, 0, 0, {}),
                ),
            )
            runtime = BrowserControlRuntime(
                artifacts,
                driver_factory=factory,
                navigation_policy=policy,
                resource_broker=broker,
                owner_instance_id="test-instance-1",
                unrestricted_enabled_reader=lambda: flag["on"],
            )
            binding = build_browser_control_application_service_binding(runtime)
            ctx = ApplicationServiceContext(
                "tool/open-1",
                ApplicationPrincipal.internal("capsule/rocko", ("browser:control",)),
                operation_id="op-browser-1",
                mediated_workload_id="wl-1",
                mediated_lease_id="lease-1",
                mediated_fencing_token=1,
            )

            # Default OFF: unrestricted open fails closed.
            with self.assertRaises(BrowserControlForbidden):
                runtime.open_session(ctx, viewport=(1280, 800), policy="unrestricted")

            # Enable live flag: unrestricted open succeeds, combining with preview_origins rejected.
            flag["on"] = True
            with self.assertRaises(BrowserControlInvalidRequest):
                runtime.open_session(
                    ctx,
                    viewport=(1280, 800),
                    preview_origins=("http://127.0.0.1:8000",),
                    policy="unrestricted",
                )

            opened = binding.handler(ctx, {"action": "session.open", "policy": "unrestricted"})
            session_id = opened["session_id"]
            self.assertEqual(opened["mode"], "unrestricted")
            self.assertEqual(opened["created_request_id"], "tool/open-1")
            self.assertEqual(opened["created_operation_id"], "op-browser-1")

            # Navigate defaults to unrestricted when policy omitted, and accepts policy alias.
            nav1 = binding.handler(ctx, {"action": "navigate", "session_id": session_id, "url": "http://127.0.0.1:8080/"})
            self.assertEqual(nav1["url"], "http://127.0.0.1:8080/")
            # Agent Rocko's own loopback port 10190 stays blocked even in unrestricted mode.
            with self.assertRaises(Exception):
                binding.handler(ctx, {"action": "navigate", "session_id": session_id, "url": "http://127.0.0.1:10190/"})
            nav2 = binding.handler(
                ctx,
                {
                    "action": "navigate",
                    "session_id": session_id,
                    "url": "http://192.168.1.50:3000/app",
                    "policy": "unrestricted",
                },
            )
            self.assertEqual(nav2["url"], "http://192.168.1.50:3000/app")

            # Standard session cannot be upgraded to unrestricted.
            std = binding.handler(ctx, {"action": "session.open"})
            self.assertEqual(std["mode"], "standard")
            with self.assertRaises(Exception) as upgrade_err:
                binding.handler(
                    ctx,
                    {
                        "action": "navigate",
                        "session_id": std["session_id"],
                        "url": "http://127.0.0.1:10190/",
                        "navigation_policy": "unrestricted",
                    },
                )
            self.assertIn("upgrade", str(upgrade_err.exception).lower())
            runtime.close_session(ctx, std["session_id"])

            # Turning the setting OFF immediately revokes and closes the active unrestricted session.
            flag["on"] = False
            with self.assertRaises(BrowserControlForbidden):
                runtime.navigate(
                    ctx,
                    session_id=session_id,
                    url="http://127.0.0.1:10190/",
                    policy="unrestricted",
                    confirm_private=False,
                    timeout_seconds=10,
                )
            self.assertTrue(factory.drivers[0].closed)

    def test_task_and_standing_authorization_honor_unrestricted_flag_and_lineage(self):
        from agent_rocko.orchestrator_levels import FULL_AUTO
        from agent_rocko.self_build_tests.test_wave21_standing_autonomous_grants import (
            LOCAL_USER,
            _Wave21Stack,
        )

        holder: dict[str, _Wave21Stack] = {}
        seen: dict[str, object] = {}

        def on_execute(request) -> str:
            stack = holder["stack"]
            auth = stack.authority
            capsule_id = "sub-browser"
            open_inv = stack.make_invocation(
                capsule_id=capsule_id,
                request_id=request.request_id,
                invocation_id=f"inv-br-open-{request.request_id}",
                tool_id="application.browser.control.effects",
                arguments={"payload_json": json.dumps({"action": "session.open", "policy": "unrestricted"})},
            )
            with mock.patch(
                "agent_rocko.orchestrator_levels.read_store",
                return_value={"revision": 1, "settings": {"orchestrator_levels": {capsule_id: FULL_AUTO}}},
            ):
                seen["when_off"] = auth.authorize(open_inv)

            with mock.patch(
                "agent_rocko.orchestrator_levels.read_store",
                return_value={
                    "revision": 2,
                    "settings": {
                        "orchestrator_levels": {capsule_id: FULL_AUTO},
                        "unrestricted_browser": True,
                    },
                },
            ):
                seen["when_on"] = auth.authorize(open_inv)
                nav_inv = stack.make_invocation(
                    capsule_id=capsule_id,
                    request_id=request.request_id,
                    invocation_id=f"inv-br-nav-{request.request_id}",
                    tool_id="application.browser.control.effects",
                    arguments={
                        "payload_json": json.dumps(
                            {
                                "action": "navigate",
                                "session_id": "browser-00000000000000000000000000000000",
                                "url": "http://127.0.0.1:10190/",
                                "policy": "unrestricted",
                            }
                        )
                    },
                )
                seen["foreign_session"] = auth.authorize(nav_inv)
            return "done"

        stack = _Wave21Stack(self, on_execute=on_execute)
        holder["stack"] = stack
        stack.create_sub("sub-browser")
        stack.authority.standing.grant(
            LOCAL_USER,
            capsule_id="sub-browser",
            grant_id="browser-grant",
            max_daily_effects=10,
            max_effects_per_wake=10,
            allowed_trigger_kinds=("agent",),
        )
        stack.fabric.enqueue_message(
            message_id="wake-browser-1",
            sender_capsule_id="rocko",
            recipient_capsule_id="sub-browser",
            message_type="assignment",
            visibility="summary",
            payload={"step": "open_browser"},
            deadline_at_ns=None,
            command_id="cmd-wake-browser-1",
        )
        res = stack.wake.run_once(capsule_id="sub-browser")["sub-browser"]
        self.assertEqual(res["status"], "completed")
        self.assertIsNone(seen["when_off"])
        self.assertIsNotNone(seen["when_on"])
        self.assertIsNone(seen["foreign_session"])
        self.assertIn("screenshot", UNRESTRICTED_ACTIONS)
        self.assertFalse(permits_unrestricted(stack.fabric, None, {"action": "session.open", "policy": "unrestricted"}, set()))


if __name__ == "__main__":
    unittest.main()
