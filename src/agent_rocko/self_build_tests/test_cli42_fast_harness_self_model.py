"""Compact harness reads report configured routes without inspecting durable state."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import MagicMock, Mock, patch

from agent_rocko import orchestrator_fabric as fabric_module
from agent_rocko import orchestrator_application_services as services
from agent_rocko.application_services import ApplicationServiceError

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


def _handler(fabric):
    runtime = MagicMock()
    runtime.controller.fabric = fabric
    with ExitStack() as stack:
        for constructor in _SIDE_CONSTRUCTORS:
            stack.enter_context(patch("agent_rocko." + constructor))
        bindings = services.build_orchestrator_application_service_bindings(fabric, workflow_runtime=runtime)
    return next(b.handler for b in bindings if b.capability_id == "implementation.read")


def _runtime():
    route = NS(provider_id="provider", model="model", privacy="local", endpoint_origin="local")
    return NS(worker=NS(route=route, effort_sent="high"), reviewer=NS(route=route, effort_sent="low"),
              routing_policy=NS(policy_id="policy", version=1, policy_sha256="a"*64,
                                roles=(), skills=(), phase_routes=()))


class CompactHarness(unittest.TestCase):
    def setUp(self):
        self.context = NS(request_id="request", principal=NS(transport="local"))
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_compact_service(self):
        fabric = object.__new__(services.OrchestratorFabric)
        fabric.state_root = fabric.source_root = self.root
        fabric.chat_backups = None
        fabric.instance_id = "instance"
        fabric.operation_log = Mock()
        fabric._donor_libraries_loaded = False
        read = _handler(fabric)
        runtime = _runtime()
        guard = Mock(side_effect=AssertionError("must not be called for view=harness"))
        fabric.agent_graph = fabric.resource_broker = NS(snapshot=guard)
        fabric.implementation_graph = NS(verify=guard)
        fabric.containment = NS(active=guard)
        fabric._application_services = NS(catalog=guard)
        fabric._chat_application_catalog = guard
        harness = NS(runtime=runtime, skill_route_authority=NS(catalog=guard),
                     learning_recorder=NS(store=NS(count=guard)))
        route = vars(runtime.worker.route)
        routing = dict(policy_id="policy", policy_version=1, policy_sha256="a"*64,
                       worker_route=dict(route, reasoning_effort="high"),
                       reviewer_route=dict(route, reasoning_effort="low"))
        with patch.object(fabric_module, "read_bounded_json", guard), patch.object(
                fabric_module, "default_mediated_tool_registry", guard):
            for fabric.harness, expected in ((harness, routing), (None, None)):
                try:
                    result = read(self.context, dict(action="self_model", view="harness"))
                except ApplicationServiceError as exc:
                    self.fail(str(exc))
                self.assertGreater(result.pop("observed_at_ns"), 0)
                self.assertEqual(result, dict(view="harness", scope="configured_defaults_not_current_call",
                                              linux_distro=fabric_module.runtime_distro(),
                                              model_harness_enabled=expected is not None, harness_routing=expected))
                guard.assert_not_called()
                event = fabric.operation_log.emit.call_args.kwargs
                self.assertEqual(event["details"]["view"], "harness")
                self.assertEqual(event["correlation"]["request_id"], "request")
                self.assertFalse(event["durable"])

    def test_full_parity(self):
        self.assertTrue(hasattr(services.OrchestratorFabric, "self_model_harness"))
        fabric = services.OrchestratorFabric(state_root=self.root, source_root=Path(__file__).resolve().parents[3],
                                             build_id="build", instance_id="instance", resource_broker=None,
                                             harness=None, operation_log=Mock(spec=fabric_module.OperationDebugLog))
        fabric.harness = NS(runtime=_runtime())
        full = fabric.self_model()
        compact = fabric.self_model_harness()
        for key in ("model_harness_enabled", "linux_distro"):
            self.assertEqual(compact[key], full["runtime"][key])
        for key, value in compact["harness_routing"].items():
            self.assertEqual(value, full["durable_state"]["harness_routing"][key])

    def test_legacy_and_full(self):
        fabric = Mock(spec=services.OrchestratorFabric)
        del fabric.self_model_harness
        fabric.state_root = self.root
        fabric.chat_backups = None
        model = dict(runtime=dict(linux_distro="linux", model_harness_enabled=False),
                     durable_state=dict(harness_routing=None), observed_at_ns=7)
        fabric.self_model.return_value = model
        read = _handler(fabric)
        self.assertEqual(read(self.context, dict(action="self_model", view="harness")),
                         dict(view="harness", scope="configured_defaults_not_current_call",
                              **model["runtime"], harness_routing=None, observed_at_ns=7))
        self.assertIs(read(self.context, dict(action="self_model", view="full")), model)
        fabric.self_model.assert_called_with(request_id="request", verify_donor_sources=False)
        with self.assertRaises(ApplicationServiceError):
            read(self.context, dict(action="self_model", view="bad"))


def test_fast_harness_service():
    for name in unittest.defaultTestLoader.getTestCaseNames(CompactHarness):
        CompactHarness(name).debug()
