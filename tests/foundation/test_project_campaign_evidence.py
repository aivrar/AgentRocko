"""Creative campaigns retain exact native evidence across reviewed versions."""

import json
from copy import deepcopy

import pytest

from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import MANAGE, _invoke, _ok, _registry
from . import test_workflow_project_evidence as native


def _scenario(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    scenario._native_runtime = runtime
    registry = _registry(scenario, runtime)
    original_review = scenario.reviewer.reply

    def review(document):
        result = json.loads(original_review(document))
        if "native_project" in document:
            result["evidence_sha256"].append(document["native_project"]["reference"]["artifact"]["sha256"])
        return json.dumps(result)

    scenario.reviewer.reply = review
    return scenario, registry


def _request(scenario, *, version=0, selected=None, decisions=None):
    return dict(
        action="create_workflow", workflow_id=f"project-campaign-v{version + 1}",
        owner_capsule_id="rocko", workloads=deepcopy(scenario.workloads),
        policy={"max_workers": 2, "task_list_requested": True},
        command_id=f"project-campaign-create-{version + 1}",
        campaign={"campaign_id": "native-campaign", "expected_version": version,
                  "max_versions": 3, "decisions": decisions or [],
                  "rationale": "Complete the bounded creative review."},
        **({"project_evidence": deepcopy(selected)} if selected is not None else {}),
    )


def _run(scenario, version):
    workflow_id = f"project-campaign-v{version}"
    scenario.workloads = scenario.controller._journal(workflow_id).snapshot()["config"]["original_workloads"]
    result = scenario.controller.run(workflow_id=workflow_id, run_id=f"project-run-{version}")
    assert result["status"] == "accepted", result
    assert result["resource_status"] == "clear"
    return result


def _decisions(scenario, accept=True):
    return [dict(suggestion_id=row["suggestion_id"],
                 disposition="accept" if accept else "reject",
                 rationale="Check the suggested detail." if accept else "No further changes required.",
                 **({"workload_id": "wa"} if accept else {}))
            for row in scenario.controller.campaigns.read("native-campaign")["suggestions"]]


@pytest.mark.parametrize("changed", [False, True])
def test_campaign_api_preserves_snapshot_and_reopens_work_for_a_new_revision(tmp_path, monkeypatch, changed):
    scenario, registry = _scenario(tmp_path)
    recorded = {}

    def exercise(context):
        native._record(scenario, context)
        request = _request(scenario, selected=native.SELECTED)
        _ok(_invoke(registry, MANAGE, request, context))
        _ok(_invoke(registry, MANAGE, request, context))
        first = _run(scenario, 1)
        first_config = scenario.controller._journal(request["workflow_id"]).snapshot()["config"]
        selected = deepcopy(native.SELECTED)
        if changed:
            selected.update(revision=4, change_token="named:new-reviewed-revision")
        monkeypatch.setattr(native, "SELECTED", selected)
        native._record(scenario, context, suffix="next")
        next_request = _request(scenario, version=1, selected=selected, decisions=_decisions(scenario))
        _ok(_invoke(registry, MANAGE, next_request, context))
        second_config = scenario.controller._journal(next_request["workflow_id"]).snapshot()["config"]
        assert second_config["completion_delivery"]["root_id"] == first_config["completion_delivery"]["root_id"]
        assert second_config["campaign"]["root"] == first_config["campaign"]["root"]
        assert second_config["project_evidence"]["selection"] == selected
        assert second_config["campaign"]["reuse_workload_ids"] == ([] if changed else ["wb"])
        second = _run(scenario, 2)
        if not changed:
            assert second["outputs"]["wb"] == first["outputs"]["wb"]
        assert scenario.counts() == {"wa": 2, "wb": 2 if changed else 1, "ra": 2, "rb": 2}
        assert all(doc["native_project"]["reference"]["selection"] == selected
                   for doc in scenario.reviewer.payloads[-2:])
        scenario.controller.campaigns.finish(
            workflow_id=next_request["workflow_id"], expected_version=2,
            decisions=_decisions(scenario, accept=False), rationale="Reviewed the exact current project.",
            command_id="finish-native-campaign")
        recorded.update(request=request, config=first_config)

    native._calling(scenario, monkeypatch, exercise)

    restored = OrchestrationWorkflowController(scenario.fabric)
    restored.delivery_journal = scenario.controller.delivery_journal
    assert restored.campaigns.read("native-campaign")["status"] == "completed"
    assert restored._journal("project-campaign-v1").snapshot()["config"] == recorded["config"]


def test_interrupted_campaign_commit_reuses_exact_project_receipt_without_recapture(tmp_path, monkeypatch):
    from agent_rocko import workflow_project_evidence
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable

    scenario, registry = _scenario(tmp_path)

    def exercise(context):
        native._record(scenario, context)
        request = _request(scenario, selected=native.SELECTED)
        original_append = scenario.controller.campaigns._append

        def interrupted(*args, **kwargs):
            raise OSError("interrupted after child preparation")

        monkeypatch.setattr(scenario.controller.campaigns, "_append", interrupted)
        response = _invoke(registry, MANAGE, request, context)
        assert response.status != 200
        child = scenario.controller._journal(request["workflow_id"]).snapshot()["config"]
        with pytest.raises(HarnessExecutionLeaseUnavailable, match="not admitted"):
            scenario.controller.run(workflow_id=request["workflow_id"], run_id="uncommitted")
        assert not scenario.counts()
        monkeypatch.setattr(scenario.controller.campaigns, "_append", original_append)

        def no_recapture(*args, **kwargs):
            pytest.fail("exact prepared-child retry must reuse its saved project read")

        monkeypatch.setattr(workflow_project_evidence, "capture", no_recapture)
        _ok(_invoke(registry, MANAGE, request, context))
        assert scenario.controller._journal(request["workflow_id"]).snapshot()["config"] == child
        _run(scenario, 1)
        assert scenario.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}

    native._calling(scenario, monkeypatch, exercise)


@pytest.mark.parametrize("change", ["drop", "add", "selector", "older", "changed-retry"])
def test_campaign_refuses_changed_native_evidence_contract_before_dispatch(tmp_path, monkeypatch, change):
    scenario, registry = _scenario(tmp_path)

    def exercise(context):
        native._record(scenario, context)
        request = _request(scenario, selected=None if change == "add" else native.SELECTED)
        _ok(_invoke(registry, MANAGE, request, context))
        _run(scenario, 1)
        selected = deepcopy(native.SELECTED)
        if change == "drop":
            selected = None
        elif change == "selector":
            selected["project"] = {"name": "Different project"}
        elif change in {"older", "changed-retry"}:
            selected["revision"] -= 1
        next_request = (_request(scenario, version=1, selected=selected, decisions=_decisions(scenario))
                        if change != "changed-retry" else {**request, "project_evidence": selected})
        outcome = _invoke(registry, MANAGE, next_request, context)
        assert outcome.status in (400, 403, 409) and outcome.error_code
        assert scenario.controller.campaigns.read("native-campaign")["version"] == 1
        assert scenario.controller._journal("project-campaign-v2")._read() is None
        assert scenario.counts() == {"wa": 1, "wb": 1, "ra": 1, "rb": 1}

    native._calling(scenario, monkeypatch, exercise)
