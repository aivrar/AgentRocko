"""A stray `limit` isn't refused, anything else still is, and a read that pages still checks it."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.orchestrator_application_services import _fields as orchestrator_fields
from agent_rocko.workflow_revisions import _worker_target_hint
from agent_rocko.workflow_test_stage import ReviewApprovedFailedTest
from agent_rocko.workspace_experiment_application_services import _fields as workspace_fields
from .test_orchestration_workflow import _Scenario


def test_a_stray_limit_passes_both_checks():
    orchestrator_fields({"action": "conversation", "capsule_id": "c", "limit": 8}, {"action", "capsule_id"})
    workspace_fields({"action": "experiment_runs", "experiment_id": "e", "limit": 8}, {"action", "experiment_id"})


def test_a_field_the_check_wants_is_still_required_when_limit_is_expected():
    workspace_fields({"action": "x", "limit": 8}, {"action", "limit"})
    workspace_fields({"action": "x"}, {"action", "limit"})


def test_any_other_stray_field_is_still_refused():
    with pytest.raises(ApplicationServiceError):
        orchestrator_fields({"action": "conversation", "capsule_id": "c", "extra": 1}, {"action", "capsule_id"})
    with pytest.raises(ValueError):
        workspace_fields({"action": "experiment_runs", "experiment_id": "e", "extra": 1}, {"action", "experiment_id"})
    with pytest.raises(ValueError):
        workspace_fields({"action": "experiment_runs"}, {"action", "experiment_id"})


def test_the_refusal_says_the_entry_can_go():
    assert "can simply be removed" in _worker_target_hint({"suite": {}}, "source_outputs[].target_workload_ids")


def test_a_review_that_approved_a_failed_test_says_so(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")

    def refuse(_document):
        raise ReviewApprovedFailedTest("review cannot approve failed or stale host test evidence")

    scenario.reviewer.reply = refuse
    scenario.create()
    outcome = scenario.run()
    assert outcome["status"] == "blocked" and outcome["reason"] == "review_approved_failed_test:ra"
