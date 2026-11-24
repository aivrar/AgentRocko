"""Continuing plans use durable workflows, current reviews and fixed budgets."""

from copy import deepcopy

import pytest

from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from .test_orchestration_workflow import _Scenario, _create_route_bound_capsule


def _create(scenario, name="campaign-v1", version=0, *, plan=None, decisions=None, maximum=3):
    return scenario.controller.create(
        workflow_id=name, owner_capsule_id="rocko", workloads=plan or scenario.workloads,
        policy={"max_workers": 2, "task_list_requested": True}, command_id="create-" + name,
        campaign={"campaign_id": "campaign-test", "expected_version": version,
                  "max_versions": maximum, "decisions": decisions or [],
                  "rationale": "Complete the original request and its required checks."})


def _run(scenario, name="campaign-v1"):
    result = scenario.controller.run(workflow_id=name, run_id="run-" + name)
    assert result["status"] == "accepted", result
    assert result["resource_status"] == "clear"
    return result


def _decisions(scenario, *, accept=None):
    return [dict(suggestion_id=row["suggestion_id"], disposition="accept" if accept else "reject",
                 rationale="Required regression coverage." if accept else "Outside the requested scope.",
                 **({"workload_id": accept} if accept else {}))
            for row in scenario.controller.campaigns.read("campaign-test")["suggestions"]]


def test_campaign_preserves_work_requires_new_review_and_survives_restart(tmp_path):
    s = _Scenario(tmp_path, mode="approved")
    _create(s)
    first = _run(s)
    parent = s.controller.campaigns.read("campaign-test")
    assert parent["status"] == "awaiting_owner_decision"
    assert parent["suggestions"] and parent["completion"] is None
    with pytest.raises(ValueError, match="every current"):
        s.controller.campaigns.finish(workflow_id="campaign-v1", expected_version=1,
            decisions=[], rationale="Done.", command_id="premature-finish")
    _create_route_bound_capsule(s.fabric, capsule_id="workflow-wc", capsule_kind="worker",
                               model_route_ref="model-route:worker")
    plan = deepcopy(s.workloads)
    plan.append({**next(row for row in plan if row["workload_id"] == "wa"),
                 "workload_id": "wc", "capsule_id": "workflow-wc",
                 "prompt": "Add the required regression coverage.", "depends_on": ["wa", "wb"]})
    next(row for row in plan if row["workload_id"] == "ra")["depends_on"].append("wc")
    decisions = _decisions(s, accept="wc")
    _create(s, "campaign-v2", 1, plan=plan, decisions=decisions)
    # The host copies accepted suggestion text into the immutable assignment.
    s.workloads = s.controller._journal("campaign-v2").snapshot()["config"]["original_workloads"]
    assert "Owner-accepted reviewer suggestion" in next(row for row in s.workloads if row["workload_id"] == "wc")["prompt"]
    s.controller = OrchestrationWorkflowController(s.fabric)
    second = _run(s, "campaign-v2")
    assert s.counts() == {"wa": 1, "wb": 1, "wc": 1, "ra": 2, "rb": 2}
    for key in ("wa", "wb"):
        assert second["outputs"][key] == first["outputs"][key]
    assert all(row["status"] == "completed" for row in second["task_list"])
    parent2 = s.controller.campaigns.read("campaign-test")
    assert parent2["deadline_unix_ns"] == parent["deadline_unix_ns"]
    assert parent2["version"] == 2
    with pytest.raises(ValueError, match="another reviewed version"):
        s.controller.campaigns.finish(workflow_id="campaign-v2", expected_version=2,
            decisions=_decisions(s, accept="wc"), rationale="Done.", command_id="wrong-finish")
    request = dict(workflow_id="campaign-v2", expected_version=2, decisions=_decisions(s),
                   rationale="Required work is independently reviewed; extensions excluded.", command_id="finish")
    finished = s.controller.campaigns.finish(**request)
    assert finished["status"] == "completed"
    assert OrchestrationWorkflowController(s.fabric).campaigns.finish(**request) == finished
    assert s.counts() == {"wa": 1, "wb": 1, "wc": 1, "ra": 2, "rb": 2}


def test_campaign_reopens_existing_owner_without_replaying_unrelated_work(tmp_path):
    s = _Scenario(tmp_path, mode="approved")
    _create(s)
    _run(s)
    _create(s, "campaign-v2", 1, decisions=_decisions(s, accept="wa"))
    s.workloads = s.controller._journal("campaign-v2").snapshot()["config"]["original_workloads"]
    _run(s, "campaign-v2")
    assert s.counts() == {"wa": 2, "wb": 1, "ra": 2, "rb": 2}


def test_campaign_uncommitted_child_cannot_execute_and_identical_retry_recovers(tmp_path, monkeypatch):
    s = _Scenario(tmp_path, mode="approved")
    real_append = s.controller.campaigns._append
    def interrupted(*args, **kwargs):
        raise OSError("simulated interruption before parent commit")
    monkeypatch.setattr(s.controller.campaigns, "_append", interrupted)
    with pytest.raises(OSError, match="interruption"):
        _create(s)
    with pytest.raises(HarnessExecutionLeaseUnavailable, match="not admitted"):
        s.controller.run(workflow_id="campaign-v1", run_id="not-yet")
    assert not s.counts()
    monkeypatch.setattr(s.controller.campaigns, "_append", real_append)
    _create(s)
    _run(s)
    assert s.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}


@pytest.mark.parametrize("case", ["stale", "decision", "deletion", "budget", "no_progress"])
def test_campaign_rejects_unsafe_or_unbounded_revisions_before_execution(tmp_path, case):
    s = _Scenario(tmp_path, mode="approved")
    maximum = 1 if case == "budget" else 3
    _create(s, maximum=maximum)
    _run(s)
    plan = deepcopy(s.workloads)
    decisions = _decisions(s)
    version, match = 1, "no changed work"
    if case == "stale":
        version, match = 0, "version changed"
    elif case == "decision":
        decisions[0]["suggestion_id"], match = "0" * 64, "missing, stale"
    elif case == "deletion":
        plan = [row for row in plan if row["workload_id"] not in {"wa", "ra"}]
        match = "retain existing"
    elif case == "budget":
        match = "budget exhausted"
    with pytest.raises(ValueError, match=match):
        _create(s, "campaign-v2", version, plan=plan, decisions=decisions, maximum=maximum)
    assert s.controller.campaigns.read("campaign-test")["version"] == 1
    assert s.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}


@pytest.mark.parametrize("mode", ["provider_failure", "cancel"])
def test_campaign_stops_on_failed_or_cancelled_work(tmp_path, mode):
    s = _Scenario(tmp_path, mode="approved" if mode == "cancel" else mode)
    _create(s)
    if mode == "cancel":
        s.controller.control(workflow_id="campaign-v1", action="cancel", command_id="stop")
    else:
        assert s.controller.run(workflow_id="campaign-v1", run_id="fails")["status"] == "blocked"
    with pytest.raises(ValueError, match="finish independent review"):
        _create(s, "campaign-v2", 1)
    assert s.controller.campaigns.read("campaign-test")["version"] == 1


def test_missing_review_evidence_cannot_erase_pending_suggestions(tmp_path, monkeypatch):
    s = _Scenario(tmp_path, mode="approved")
    _create(s)
    _run(s)
    decisions = _decisions(s)
    def missing(ref):
        raise OSError("saved evidence unavailable")
    monkeypatch.setattr(s.controller, "_artifact", missing)
    with pytest.raises(ValueError, match="readable current review"):
        s.controller.campaigns.finish(workflow_id="campaign-v1", expected_version=1,
            decisions=decisions, rationale="Done.", command_id="finish")
    assert s.controller.campaigns._snapshot("campaign-test")["finished"] is None


def test_campaign_deadline_is_enforced_before_first_dispatch_after_restart(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace
    from agent_rocko import workflow_campaigns
    s = _Scenario(tmp_path, mode="approved")
    monkeypatch.setattr(workflow_campaigns, "time", SimpleNamespace(time_ns=lambda: time.time_ns() - 3600 * 10**9))
    _create(s)
    s.controller = OrchestrationWorkflowController(s.fabric)
    result = s.controller.run(workflow_id="campaign-v1", run_id="late-start")
    assert result["status"] == "blocked" and "deadline" in result["reason"]
    assert not s.counts()


def test_campaign_api_keeps_manual_task_root_and_rejects_a_new_origin(tmp_path):
    from .test_orchestration_workflow_services import _registry, _invoke, _ok, _plain, READ, MANAGE
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    s = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(s.controller)
    registry = _registry(s, runtime)
    request = dict(action="create_workflow", workflow_id="api-v1", owner_capsule_id="rocko",
        workloads=s.workloads, policy={"max_workers": 2}, command_id="api-campaign",
        notify_owner=True, campaign={"campaign_id": "api-campaign", "expected_version": 0})
    _ok(_invoke(registry, MANAGE, request))
    _run(s, "api-v1")
    state = _plain(_ok(_invoke(registry, READ, {"action": "campaign", "workflow_id": "api-v1"})))
    decisions = [{"suggestion_id": row["suggestion_id"], "disposition": "accept", "workload_id": "wa",
                  "rationale": "Required check."} for row in state["suggestions"]]
    next_request = {**request, "workflow_id": "api-v2", "command_id": "api-next",
                    "campaign": {"campaign_id": "api-campaign", "expected_version": 1,
                                 "decisions": decisions, "rationale": "Close required coverage."}}
    origin = {"kind": "manual_workflow", "principal_id": "user", "session_stream_id": "unrelated",
              "owner_capsule_id": "rocko", "command_id": "fresh-budget"}
    with pytest.raises(PermissionError, match="original task budget"):
        s.controller.create(**{key: value for key, value in next_request.items() if key not in {"action", "notify_owner"}},
                            _continuation={"origin": origin})
    _ok(_invoke(registry, MANAGE, next_request))
    config1 = s.controller._journal("api-v1").snapshot()["config"]
    config2 = s.controller._journal("api-v2").snapshot()["config"]
    assert config1["completion_delivery"]["root_id"] == config2["completion_delivery"]["root_id"]
    assert config1["campaign"]["root"] == config2["campaign"]["root"]
    s.workloads = config2["original_workloads"]
    _run(s, "api-v2")
    state = _plain(_ok(_invoke(registry, READ, {"action": "campaign", "workflow_id": "api-v1"})))
    assert state["current_workflow_id"] == "api-v2"
    finish = {"action": "control_workflow", "workflow_id": "api-v2", "control": "finish_campaign",
              "expected_version": 2, "command_id": "api-finish", "rationale": "Reviewed required work.",
              "decisions": [{"suggestion_id": row["suggestion_id"], "disposition": "reject",
                             "rationale": "Outside scope."} for row in state["suggestions"]]}
    assert _ok(_invoke(registry, MANAGE, finish))["campaign"]["status"] == "completed"


def test_campaign_model_controls_are_versioned_and_validate_real_schema(tmp_path):
    from agent_rocko.mediated_application_services import application_service_tool_catalog, _typed_request
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    catalog = application_service_tool_catalog(_specialist_service("orchestrators.manage", []),
                                              principal_id="capsule/rocko", discovery_version=30)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=30)
    assert "campaign" in _typed_request("application.orchestrators.create_workflow", discovery_version=30)["schema"]["properties"]
    assert "campaign" not in _typed_request("application.orchestrators.create_workflow", discovery_version=29)["schema"]["properties"]
    finish = registry.resolve("application.orchestrators.control_workflow", "1.0.0")
    result = finish.definition.validate_arguments({"workflow_id": "v1", "control": "finish_campaign",
        "command_id": "finish", "expected_version": 1, "rationale": "Reviewed.", "decisions": []})
    assert result["control"] == "finish_campaign"
