"""Linked revisions retain exact review evidence and require a separate run."""

from copy import deepcopy

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.workflow_revisions import revision_draft
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import (
    _registry,
    _invoke,
    _ok,
    _plain,
    READ,
    MANAGE,
)


def source(draft, accepted=None):
    return {
        "workflow_id": draft["workflow_id"],
        "revision": draft["revision"],
        "rationale": "Accept a scoped follow-up after reviewing the original results.",
        "accepted_suggestions": accepted or [],
    }


def test_revision_api_copies_exact_suggestion_runs_separately_and_survives_reopen(
    tmp_path,
):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    scenario.run()
    registry = _registry(scenario)
    draft = _plain(
        _ok(
            _invoke(
                registry,
                READ,
                {"action": "workflow_draft", "workflow_id": scenario.workflow_id},
            )
        )
    )
    assert draft["can_revise"] and draft["suggestions"]
    original = scenario.controller._journal(scenario.workflow_id).snapshot()
    suggestion = draft["suggestions"][0]
    body = {
        "action": "create_workflow",
        "workflow_id": "revised",
        "owner_capsule_id": "rocko",
        "workloads": deepcopy(draft["workloads"]),
        "policy": {**draft["policy"], "max_workers": 1},
        "revision_source": source(
            draft, [{"suggestion_id": suggestion["suggestion_id"], "workload_id": "wa"}]
        ),
        "command_id": "revision-create",
    }
    body["workloads"][0]["prompt"] += " Refined acceptance requirement."
    count = len(scenario.worker.requests)
    result = _plain(_ok(_invoke(registry, MANAGE, body)))
    assert result["dispatch"] == {"state": "prepared", "active": False}
    assert len(scenario.worker.requests) == count
    receipt = result["workflow"]["revision_source"]
    assert receipt["accepted_suggestions"][0]["task"]["reason"] == suggestion["reason"]
    assert _plain(_ok(_invoke(registry, MANAGE, body))) == result
    reopened = OrchestrationWorkflowController(scenario.fabric)
    config = reopened._journal("revised").snapshot()["config"]
    assert config["policy"]["max_workers"] == 1
    assert suggestion["title"] in next(
        s["prompt"] for s in config["original_workloads"] if s["workload_id"] == "wa"
    )
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == original
    scenario.workloads = config["original_workloads"]
    outcome = reopened.run(workflow_id="revised", run_id="revision-run")
    assert outcome["status"] == "accepted" and outcome["resource_status"] == "clear"


@pytest.mark.parametrize(
    "defect",
    [
        "stale",
        "unknown_suggestion",
        "reviewer_assignment",
        "same_id",
        "other_owner",
        "malformed_workload",
    ],
)
def test_invalid_revision_has_no_new_journal_or_execution(tmp_path, defect):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    scenario.run()
    draft = revision_draft(scenario.controller, scenario.workflow_id)
    request = source(draft)
    ident, owner = "invalid-revision", "rocko"
    if defect == "stale":
        request["revision"] -= 1
    if defect in {"unknown_suggestion", "reviewer_assignment"}:
        request["accepted_suggestions"] = [
            {
                "suggestion_id": "a" * 64
                if defect == "unknown_suggestion"
                else draft["suggestions"][0]["suggestion_id"],
                "workload_id": "ra" if defect == "reviewer_assignment" else "wa",
            }
        ]
    if defect == "same_id":
        ident = scenario.workflow_id
    if defect == "other_owner":
        owner = "unrelated-owner"
    if defect == "malformed_workload":
        scenario.workloads[0].pop("role")
    before = len(scenario.worker.requests)
    with pytest.raises(ValueError):
        scenario.controller.create(
            workflow_id=ident,
            owner_capsule_id=owner,
            workloads=scenario.workloads,
            policy={},
            command_id="invalid",
            revision_source=request,
        )
    assert len(scenario.worker.requests) == before
    assert scenario.controller._journal("invalid-revision")._read() is None


def test_unfinished_source_must_be_cancelled_before_revision(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.create()
    draft = revision_draft(scenario.controller, scenario.workflow_id)
    assert not draft["can_revise"]
    with pytest.raises(ValueError, match="Finish or cancel"):
        scenario.controller.create(
            workflow_id="revision",
            owner_capsule_id="rocko",
            workloads=scenario.workloads,
            policy={},
            command_id="revision",
            revision_source=source(draft),
        )
    scenario.control("cancel")
    draft = revision_draft(scenario.controller, scenario.workflow_id)
    assert draft["can_revise"]
    result = scenario.controller.create(
        workflow_id="revision",
        owner_capsule_id="rocko",
        workloads=scenario.workloads,
        policy={},
        command_id="revision",
        revision_source=source(draft),
    )
    assert result["status"] == "ready" and not result["has_run_request"]


def test_revision_tool_schema_is_only_in_new_policy_discovery():
    from agent_rocko.mediated_application_services import _typed_request

    tool = "application.orchestrators.create_workflow"
    assert (
        "revision_source"
        not in _typed_request(tool, discovery_version=27)["schema"]["properties"]
    )
    assert (
        "revision_source"
        in _typed_request(tool, discovery_version=28)["schema"]["properties"]
    )
