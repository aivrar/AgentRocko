"""Source281 (C): a review whose evidence is over AR's limit blocks with that limit's name, and no route is tried.

Real durable workflow, deterministic providers. The limit is lowered so a small output crosses it on the real path:
the reviewer's executor builds its evidence prompt, which raises inside the supervised workload."""
import json

from .test_workflow_failure_recovery import _scenario, _policy


def test_an_over_limit_review_names_the_limit_and_tries_no_other_route(tmp_path, monkeypatch):
    monkeypatch.setattr("agent_rocko.orchestration_workflow_plan.CONTEXT_LIMIT", 5000)
    scenario = _scenario(tmp_path, backup=True)
    reviewed = []
    review = scenario.reviewer.reply
    scenario.reviewer.reply = lambda document: reviewed.append(document) or review(document)
    scenario.worker.reply = lambda document: json.dumps(
        {"worker": document["assignment"]["workload_id"],
         "notes": "n" * (6000 if document["assignment"]["workload_id"] == "wa" else 10)})
    scenario.create(failure_recovery=_policy())  # The backup route stays in the pool.
    result = scenario.run()
    assert result["status"] == "blocked"
    assert result["reason"] == "evidence_artifact_over_bound:ra"
    assert not scenario.backup.requests  # Model failure recovery was not attempted on another route.
    assert not any(doc["assignment"]["workload_id"] == "ra" for doc in reviewed)
    saved = scenario.controller._saved(result["rounds"][-1]["operation_id"])
    states = {row["workload_id"]: row for row in saved["operation"]["workloads"]}
    assert states["ra"]["failure_reason"] == "executor_error:evidence_artifact_over_bound"
    # Running again observes the same block; nothing new is sent anywhere.
    before = scenario.counts().copy()
    again = scenario.run()
    assert again["status"] == "blocked" and again["reason"] == result["reason"]
    assert scenario.counts() == before and not scenario.backup.requests


def test_an_assessment_over_the_limit_names_the_limit_not_invalid_work(tmp_path, monkeypatch):
    """Both reviews ran under the normal limit; the limit drops before the workflow re-reads their evidence."""
    scenario = _scenario(tmp_path)
    review, calls = scenario.reviewer.reply, []

    def reply(document):
        calls.append(document["assignment"]["workload_id"])
        if len(calls) == 2:  # Every reviewer has built its evidence; only the assessment reads it again.
            monkeypatch.setattr("agent_rocko.orchestration_workflow_plan.CONTEXT_LIMIT", 5000)
        return review(document)

    scenario.reviewer.reply = reply
    scenario.worker.reply = lambda document: json.dumps(
        {"worker": document["assignment"]["workload_id"], "notes": "n" * 6000})
    scenario.create(failure_recovery=None)
    result = scenario.run()
    assert sorted(calls) == ["ra", "rb"]
    assert result["status"] == "blocked" and result["reason"] == "evidence_artifact_over_bound"
