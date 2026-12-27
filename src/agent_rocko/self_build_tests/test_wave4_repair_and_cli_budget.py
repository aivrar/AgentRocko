"""Host-test repair routing and native CLI discovery page regressions."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agent_rocko import model_request_context as windows
from agent_rocko.chat_native_turn import first_page
from agent_rocko.cli_job_fabric import step_tool_server
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, ModelToolDefinition
from agent_rocko.model_context_budget import context_limits
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.orchestration_workflow_plan import evidence_prompt, make_context, select_repairs


def _stage(name, deps=(), runtime=None):
    reviewer = name.startswith("review_")
    row = dict(workload_id=name, capsule_id=name, prompt=name, depends_on=list(deps),
               role="reviewer" if reviewer else "worker", max_output_tokens=2048,
               routing_phase="operation.workspace-edit.reviewer" if reviewer
               else "operation.workspace-edit.worker")
    if runtime:
        row["test_command"] = dict(runtime=runtime, arguments=["check"], timeout_seconds=10)
    return row


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.finding = dict(workload_id="host_test_node", kind="repairable",
                            detail="Node returned 3 instead of 5 on the second call.")

    def test_split_reviews(self):
        editors = ["edit_a", "edit_b"]
        plan = [_stage(name) for name in editors] + [
            _stage("host_test_node", editors, "node"),
            _stage("host_test_py", ["edit_a"], "python"),
            _stage("review_code", editors),
            _stage("review_tests", ["host_test_node", "host_test_py"]),
        ]
        reviews = dict(review_code=dict(approved=True, blocking_findings=[]),
                       review_tests=dict(approved=False, blocking_findings=[self.finding] * 2))
        selected, findings = select_repairs(plan, reviews)
        self.assertEqual(selected, plan)
        expected = [dict(self.finding, workload_id=name) for name in editors]
        self.assertEqual(findings, expected)
        context = make_context("wave4", 1, plan, {}, findings)
        for spec, finding in zip(selected[:2], expected):
            prompt, _ = evidence_prompt(spec, {}, context, read_artifact=self.fail)
            payload, _ = json.JSONDecoder().raw_decode(prompt[prompt.index("{"):])
            self.assertEqual(payload["blocking_findings"], [finding])

    def test_standalone_and_validation(self):
        plan = [_stage("host_test_node", runtime="node"),
                _stage("review_tests", ["host_test_node"])]
        reviews = dict(review_tests=dict(blocking_findings=[self.finding]))
        self.assertEqual(select_repairs(plan, reviews), (plan, [self.finding]))
        plan.insert(0, _stage("edit_a"))
        plan[1]["depends_on"] = ["edit_a"]
        for change, message in ((dict(workload_id="edit_a"), "invalid finding scope"),
                                (dict(kind="unsafe"), "review_blocked:unsafe")):
            reviews["review_tests"]["blocking_findings"] = [dict(self.finding, **change)]
            with self.assertRaisesRegex(ValueError, message):
                select_repairs(plan, reviews)


def _runner(native=True, reported=None):
    # Exercise the real page budget and ranking without an event store or provider calls.
    runner = object.__new__(MediatedModelToolTurnRunner)
    route = SimpleNamespace(native_cli=native, provider_id="codex_cli", model="wave4-test")
    runner.provider = SimpleNamespace(route=route, limits_scope="wave4-test", context_tokens=32768,
                                      model_context_tokens=reported)
    limits = context_limits(runner.provider)
    runner._reported_ceiling = limits.ceiling if limits.reported else None
    runner.context_tokens = limits.limit
    runner._events = lambda request_id: ()
    runner._budget_body = lambda request: json.dumps(request.as_dict()).encode()
    runner.native_tool_owner = False
    runner.recent_tool_ids = None
    runner.max_total_tool_calls = 10
    runner.routing_binding = SimpleNamespace(phase="chat", role=SimpleNamespace(role_id="worker"))
    runner.workload = SimpleNamespace()
    runner._host_asked_on_page = frozenset()
    runner.required_tool_ids = ("tool.catalog_page", "tool.schema")
    ids = (*runner.required_tool_ids, *(f"alpha{i:02d}.read" for i in range(16)), "zebra.read")
    bindings = [SimpleNamespace(provider_name=i.replace(".", "_"), tool_id=i) for i in ids]
    definitions = []
    for binding in bindings:
        properties = {"tool_id": {"type": "string"}} if binding.tool_id == "tool.schema" else {}
        definitions.append(ModelToolDefinition(binding.provider_name, "Read a record", {
            "type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False,
        }))
    runner.catalog = SimpleNamespace(bindings=bindings, definitions=definitions,
                                     binding_by_provider_name={b.provider_name: b for b in bindings})
    return runner


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        root = patch.object(windows, "_limits_root", return_value=None)
        root.start()
        self.addCleanup(root.stop)
        self.request = ModelRequest("wave4", (ModelMessage("user", "word " * 40000 + "zebra"),),
                                    max_output_tokens=11000)

    def test_discovery(self):
        runner = _runner()
        self.assertIsNone(windows.learned_window(runner.provider.route, runner.provider.limits_scope))
        try:
            definitions, bindings, visibility, _ = first_page(runner, self.request, persist_policy=False)
        except ModelProviderError as error:
            self.fail(str(error))
        self.assertTrue(set(runner.required_tool_ids) <= {b.tool_id for b in bindings.values()})
        ids = visibility["advertised_tool_ids"]
        self.assertIn("zebra.read", ids)
        self.assertIn("zebra.read", visibility["named_tool_ids"])
        self.assertTrue(any(tool.startswith("alpha") for tool in visibility["hidden_tool_ids"]))
        composition = SimpleNamespace(runner=runner, executor=SimpleNamespace())
        factory = step_tool_server(composition, "wave4", self.request, persist_policy=False)
        server = factory(Path("wave4.sock"), None, None)
        self.assertEqual(set(server._definitions), {d.name for d in definitions})

    def test_refusals(self):
        for runner in (_runner(native=False), _runner(reported=32768)):
            self.check_refusal(runner)
        runner = _runner()
        route, scope = runner.provider.route, runner.provider.limits_scope
        try:
            self.assertTrue(windows.learn_window(route, self.request, 32768, scope))
            self.check_refusal(runner)
        finally:
            windows.forget_learned_window(route, scope)

    def check_refusal(self, runner):
        with self.assertRaises(ModelProviderError) as caught:
            first_page(runner, self.request, persist_policy=False)
        self.assertEqual(caught.exception.code, "context_budget_exhausted")


def test_direct_and_routed_findings_deduplicate():
    plan = [_stage("edit_a"), _stage("host_test_node", ["edit_a"], "node"),
            _stage("review_all", ["edit_a", "host_test_node"])]
    direct = dict(workload_id="edit_a", kind="repairable", detail="Fix the return value.")
    blockers = [direct, dict(direct, workload_id="host_test_node")]
    reviews = dict(review_all=dict(approved=False, blocking_findings=blockers))
    assert select_repairs(plan, reviews) == (plan, [direct])
