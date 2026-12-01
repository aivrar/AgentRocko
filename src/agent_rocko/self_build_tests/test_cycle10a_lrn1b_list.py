import contextlib
import hashlib
import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from agent_rocko import orchestrator_application_services as services
from agent_rocko import orchestrator_read_actions as reads
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.historical_failure_curriculum import HistoricalFailureCase, HistoricalFailureCurriculum


def _case(n, split):
    fixture = b'{"n":%d}' % n
    digest = hashlib.sha256(fixture).hexdigest()
    return HistoricalFailureCase(schema_version=1, case_id="case-%d" % n, split=split, created_at_ns=n,
                                 source_trajectory_sha256=str(n) * 64, failure_evidence_sha256=("abcdef"[n] * 64,),
                                 repair_evidence_sha256=None, replay_fixture_sha256=digest), fixture


_SIDE_CONSTRUCTORS = (
    "follow_up_suggestions.FollowUpSuggestions",
    "task_build_authorization.TaskBuildAuthorization",
    "task_workspace_authorization.TaskWorkspaceAuthorization",
    "task_execution_authorization.TaskExecutionAuthorization",
    "application_source_update.ApplicationSourceUpdates",
    "application_restart.ApplicationRestart",
    "chat_approval_answer.ApprovalAnswerSweep",
    "agent_profiles.AgentProfiles",
)
PERSON = NS(coordination_action=None, operation_id=None, mediated_tool_call=False,
            principal=NS(principal_id="user", authenticated=True, remote=False))
MODEL = NS(coordination_action=None, operation_id=None, mediated_tool_call=True,
           principal=NS(principal_id="user", authenticated=True, remote=False))


class _Fabric(services.OrchestratorFabric):
    master_capsule_id = "rocko"

    def __init__(self, root):
        self.state_root = Path(root)
        self.chat_backups = None
        self.skill_packages = NS(root=Path(root) / "skills" / "packages", operation_log=None)

    def require_orchestrator_management_authority(self, **_):
        return None


def _handlers(root):
    runtime = mock.MagicMock()
    fabric = runtime.controller.fabric = _Fabric(root)
    with contextlib.ExitStack() as stack:
        for name in _SIDE_CONSTRUCTORS:
            stack.enter_context(mock.patch("agent_rocko." + name))
        bindings = services.build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime)
    handlers = {binding.capability_id: binding.handler for binding in bindings}
    return handlers["orchestrators.read"], handlers["orchestrators.manage"], runtime.controller


class Lrn1bFailureCases(unittest.TestCase):
    def test_read_checks_inputs_then_lists_read_only(self):
        self.assertTrue(hasattr(services, "_list_failure_cases"), "gap: failure case dispatch is missing")
        self.assertIn("mode=ro", inspect.getsource(services._list_failure_cases))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            read, manage, _ = _handlers(root)
            for bad in ({"split": "train"}, {"limit": 0}, {"cursor": 7}, {"bogus": 1}):
                with self.assertRaises(ApplicationServiceError):
                    read(PERSON, dict(bad, action="failure_cases"))
            with self.assertRaises(ApplicationServiceError) as refused:
                read(MODEL, {"action": "failure_cases"})
            self.assertEqual(refused.exception.code, "orchestrators.read.permission_denied")
            page = read(PERSON, {"action": "failure_cases"})
            self.assertEqual((page["cases"], page["next_cursor"]), ([], None))
            self.assertEqual(list(Path(root).iterdir()), [])
            with self.assertRaises(ApplicationServiceError):
                manage(PERSON, {"action": "failure_cases"})
            HistoricalFailureCurriculum(root).admit(*_case(1, "development"))

            with mock.patch.object(services.sqlite3, "connect", side_effect=AssertionError("storage reached")):
                for bad in ("not a cursor", "", "-x", "a" * 257, 7):
                    with self.assertRaisesRegex(ValueError, "cursor"):
                        services._list_failure_cases(root, cursor=bad)
            for bad in ("not a cursor", "", "-x", "a" * 257):
                with self.assertRaises(ApplicationServiceError):
                    read(PERSON, {"action": "failure_cases", "cursor": bad})

            page = read(PERSON, {"action": "failure_cases", "split": "development", "limit": 1})
            self.assertEqual([case["case_id"] for case in page["cases"]], ["case-1"])

    def test_manage_admits_and_read_does_not(self):
        self.assertTrue(hasattr(services, "_failure_curriculum"), "gap: failure case dispatch is missing")
        request = {"action": "admit_failure_case", "capsule_id": "rocko", "workflow_id": "wf-1",
                   "expected_revision": 3, "split": "development"}
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
            with mock.patch.object(services, "_failure_curriculum", return_value="curriculum"):
                with mock.patch.object(services, "_admit_failure_case", return_value={"admitted": True}) as admit:
                    read, manage, controller = _handlers(root)
                    with self.assertRaises(ApplicationServiceError):
                        read(PERSON, request)
                    with self.assertRaises(ApplicationServiceError) as refused:
                        manage(MODEL, request)
                    self.assertEqual(refused.exception.code, "orchestrators.manage.permission_denied")
                    with self.assertRaises(ApplicationServiceError) as stray:
                        manage(PERSON, dict(request, bogus=1))
                    self.assertIn("bogus", stray.exception.message)
                    admit.assert_not_called()
                    self.assertEqual(manage(PERSON, request), {"admitted": True})
                    admit.assert_called_once_with(controller, "curriculum", principal_id="user", capsule_id="rocko",
                                                  workflow_id="wf-1", expected_revision=3, split="development")

    def test_published_action_lists(self):
        self.assertIn("failure_cases", reads.PEOPLE_ONLY_READ_ACTIONS, "gap: failure_cases read is missing")
        self.assertNotIn("failure_cases", reads.visible_read_actions("capsule/rocko"))
        self.assertIn("admit_failure_case", services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
        self.assertNotIn("failure_cases", services.ORCHESTRATOR_MANAGEMENT_ACTIONS)
        self.assertIn("admit_failure_case", services._PERSON_ONLY_MANAGEMENT_ACTIONS)
        self.assertNotIn("admit_failure_case", services._discoverable_actions(MODEL))
