"""Impossible initial contexts fail before a workflow, lease or provider call."""
import pytest

from .test_orchestration_workflow import _Scenario


def test_impossible_context_rejected_without_queue_or_provider(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 8192
    for spec in scenario.workloads:
        if spec["role"] == "worker":
            spec["max_output_tokens"] = 8192
    with pytest.raises(ValueError, match="No workflow was queued") as rejected:
        scenario.create()
    assert "route capacity 8192" in str(rejected.value)
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()["active_count"] == 0


def test_smaller_answer_can_be_selected_before_any_work_is_queued(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    scenario.worker.context_tokens = 16384
    for spec in scenario.workloads:
        if spec["role"] == "worker":
            spec["max_output_tokens"] = 16384
    with pytest.raises(ValueError, match="Reduce max_output_tokens"):
        scenario.create()
    for spec in scenario.workloads:
        if spec["role"] == "worker":
            spec["max_output_tokens"] = 512
    saved = scenario.create()
    assert scenario.controller._journal(scenario.workflow_id)._read() is not None
    assert not scenario.worker.requests
    # Re-reading/replaying a durable create never revalidates old context against
    # today's route size or mutates a previously accepted workflow configuration.
    scenario.worker.context_tokens = 512
    assert scenario.create()["revision"] == saved["revision"]


def test_cli_owned_context_is_not_guessed_from_http_budget(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.worker.context_tokens = 512
    scenario.worker.native_tool_owner = True
    scenario.create()
    assert not scenario.worker.requests
