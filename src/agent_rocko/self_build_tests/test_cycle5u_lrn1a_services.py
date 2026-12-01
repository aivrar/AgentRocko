import inspect
import unittest
from types import SimpleNamespace

from agent_rocko import orchestrator_application_services as services


def _context(**change):
    values = {"coordination_action": None, "operation_id": None, "mediated_tool_call": False,
              "principal": SimpleNamespace(principal_id="user/local")}
    values.update(change)
    return SimpleNamespace(**values)


class Lrn1aServices(unittest.TestCase):
    def test_person_only_action(self):
        self.assertIn("propose_skill_candidate", services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
        src = inspect.getsource(services)
        start = src.find('if action == "propose_skill_candidate":')
        end = src.find('if action == "capture_skill_candidate":', max(start, 0))
        self.assertGreaterEqual(start, 0)
        block = src[start:end]
        self.assertIn("if not _person_call(context):", block)
        self.assertIn("exact_request(payload)", block)
        self.assertNotIn("_fields(payload", block)

    def test_discovery_hides_person_only_action(self):
        discoverable = getattr(services, "_discoverable_actions", None)
        self.assertIsNotNone(discoverable, "capabilities must filter person-only actions")
        self.assertIn("propose_skill_candidate", discoverable(_context()))
        for change in ({"mediated_tool_call": True}, {"operation_id": "op-1"}, {"coordination_action": "create"},
                       {"principal": SimpleNamespace(principal_id="capsule/rocko")}):
            actions = discoverable(_context(**change))
            self.assertNotIn("propose_skill_candidate", actions)
            self.assertIn("capture_skill_candidate", actions)

    def test_guard_precedes_authority(self):
        src = inspect.getsource(services)
        parsed = src.find('action = _text(payload.get("action"), "action", maximum=32)')
        guard = src.find("if action in _PERSON_ONLY_MANAGEMENT_ACTIONS and not _person_call(context):", parsed)
        shared = src.find("fabric.require_orchestrator_management_authority(", parsed)
        self.assertGreater(parsed, 0)
        self.assertGreater(guard, parsed)
        self.assertLess(guard, shared)
