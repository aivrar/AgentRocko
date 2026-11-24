"""Creation guidance reaches the lead without changing dispatch or authority."""

import json

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.model_provider import ModelToolCall
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_orchestration_workflow_services import _create, _invoke, _journal, _ok, _registry
from .test_orchestrator_fabric import _ToolExecutor
from .test_workflow_completion_delivery import _done


def test_lead_can_follow_creation_hint_without_approval_or_duplicate_dispatch(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)

    class Lead(_ToolExecutor):
        def execute(self, request, **kwargs):
            if len(self.requests) == 2:
                body = json.loads(next(message.content for message in request.messages
                    if message.role == "tool" and message.tool_call_id == "create"))
                assert body["result"]["ok"]
                result = body["result"]["result"]
                assert result["dispatch"] == {"state": "prepared", "active": False}
                assert not scenario.counts()
                hint = result["next_step"]
                assert hint["workflow_id"] == scenario.workflow_id
                assert hint["tool_id"] == "application.orchestrators.run_workflow"
                self.responses.insert(0, ("Start the saved plan.", (ModelToolCall(
                    "hinted-run", hint["tool_id"].replace(".", "_"),
                    {"workflow_id": hint["workflow_id"], "run_id": "stable-run"}),)))
            return super().execute(request, **kwargs)

    lead = Lead((
        ("Discover coordination.", tuple(ModelToolCall(action, "tool_schema",
            {"tool_id": "application.orchestrators." + action})
            for action in ("create_workflow", "run_workflow"))),
        ("Save the plan.", (ModelToolCall("create", "application_orchestrators_create_workflow",
            {"workflow_id": scenario.workflow_id, "workloads": scenario.workloads,
             "policy": {"max_workers": 2}, "command_id": "save-plan"}),)),
        ("The saved team is running.", ()),
        ("The team completed and passed review.", ()),
    ))
    from .test_recommendations_kept import answers_reminders  # Source312a: the lead never decides here.
    answers_reminders(lead)
    scenario.fabric.harness.runtime.worker = lead
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    scenario.fabric.reconcile_capabilities(registry, refresh_source=False)
    try:
        runtime.start()
        request = dict(capsule_id="rocko", request_id="original-task", prompt="Complete the bounded work.")
        response = scenario.fabric.chat(**request)
        assert response["status"] == "completed", response
        assert _done(runtime, scenario.workflow_id)["state"] == "delivered"
        assert scenario.controller.read(scenario.workflow_id)["status"] == "accepted"
        original = _journal(scenario)
        counts = scenario.counts()
        calls = len(lead.requests)
        replay = scenario.fabric.chat(**request)
        assert replay["replayed"] is True
        assert replay["result"] == response["result"]
        assert replay["status"] == response["status"]
        assert _journal(scenario) == original
        assert scenario.counts() == counts and len(lead.requests) == calls
        assert counts == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}
    finally:
        _stop(runtime)
    _clear(scenario.broker)


def test_manual_creation_keeps_existing_response_and_does_not_claim_coordination(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    registry = _registry(scenario, runtime)
    payload = _create(scenario)
    result = _ok(_invoke(registry, "orchestrators.manage", payload))
    assert set(result) == {"workflow", "completion", "dispatch"}
    before = _journal(scenario)
    assert _ok(_invoke(registry, "orchestrators.manage", payload)) == result
    assert _journal(scenario) == before and not scenario.counts()
    _clear(scenario.broker)
