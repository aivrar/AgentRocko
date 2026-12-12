"""Source305 (item 4, auditor design and letter 110500): no fixed repair round cap. Repairs go on while each round
makes progress: the open blocking findings change without growing, or the failing test result changes. Two rounds in
a row without progress, or a finding coming back after a round fixed it, stop the workflow with no_progress. An
explicit cap still holds, old journals keep theirs, and a follow-up after a re-review that changed nothing is refused.
The loop tests run real rounds through the workflow controller, its journal and the operation fabric."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.orchestration_workflow import NoProgressFollowUpRefused, OrchestrationWorkflowController
from .test_orchestration_workflow import _Scenario


class _Scripted(_Scenario):
    """Reviewer ra reports the scripted findings for each round on wa; rb always approves wb."""

    def __init__(self, tmp_path, script):
        super().__init__(tmp_path)
        self.script = script

    def worker_reply(self, document):
        return json.dumps({"worker": document["assignment"]["workload_id"], "round": document["round_index"]})

    def review_reply(self, document):
        assignment = document["assignment"]
        hashes = list(dict.fromkeys(item["artifact_sha256"] for item in document["dependencies"]))
        details = self.script[document["round_index"]] if assignment["workload_id"] == "ra" else []
        findings = [{"workload_id": "wa", "kind": "repairable", "detail": detail} for detail in details]
        return json.dumps({"schema_version": 2, "plan_sha256": document["plan_sha256"],
                           "verdict": "rejected" if findings else "approved", "summary": "Checked.",
                           "evidence_sha256": hashes, "blocking_findings": findings, "suggested_tasks": []})


def test_repairs_go_past_the_old_cap_while_each_round_makes_progress(tmp_path):
    # Fix one, break one, as in run 2: each round's findings differ and are no more. Seven rounds; the old cap was 5.
    script = [["A", "B"], ["B", "C"], ["C"], ["D"], ["E"], ["F"], []]
    scenario = _Scripted(tmp_path, script)
    created = scenario.create()
    assert created["policy"]["max_repair_rounds"] is None
    outcome = scenario.run()
    assert (outcome["status"], outcome["reason"]) == ("accepted", "reviews_accepted_untested"), outcome["reason"]
    assert len(outcome["rounds"]) == len(script)


@pytest.mark.parametrize("script, reason", [
    ([["A"], ["A"], ["A"]], "no_progress:not_reduced:wa: A"),  # The same finding twice in a row after the first.
    ([["A"], ["A", "B"], ["A", "B", "C"]], "no_progress:not_reduced:wa: A"),  # Different, but more each time.
    ([["A"], ["B"], ["A"]], "no_progress:finding_returned:wa: A"),  # A was fixed in round 1 and came back.
], ids=["same", "growing", "returned"])
def test_rounds_without_progress_stop_with_no_progress(tmp_path, script, reason):
    scenario = _Scripted(tmp_path, script + [["never reached"]] * 4)
    scenario.create()
    outcome = scenario.run()
    assert (outcome["status"], outcome["reason"]) == ("blocked", reason)
    assert len(outcome["rounds"]) == len(script)


def test_an_explicit_cap_still_holds_and_an_old_create_replays(tmp_path):
    scenario = _Scripted(tmp_path, [["A"], ["B"], ["C"], ["D"], []])
    created = scenario.create(max_repair_rounds=2)
    # A workflow made while 2 was the default: its exact create replay leaves the cap out and still matches.
    assert scenario.create() == created
    outcome = scenario.run()
    assert (outcome["status"], outcome["reason"]) == ("blocked", "repair_budget_exhausted")
    assert len(outcome["rounds"]) == 3


def _finished(status, reason, scopes=None, evidence=None):
    config = {"policy": {"file_scopes": scopes} if scopes else {}}
    if evidence is not None:
        config["project_evidence"] = {"selection": evidence}
    return {"status": status, "reason": reason, "config": config, "rounds": []}


def test_a_follow_up_after_a_re_review_that_changed_nothing_is_refused():
    def check(snapshots, results=None):
        results = iter(results or [frozenset(), frozenset()])
        fake = SimpleNamespace(
            _finished_in_request=lambda continuation: iter(snapshots),
            _test_result=lambda snapshot: next(results),
            _sealed_candidates=lambda snapshot: SimpleNamespace(
                seals=frozenset(), referenced=frozenset(), unsure=False
            ),
        )
        OrchestrationWorkflowController._refuse_progressless_rereview(fake, {})
    rereview = _finished("blocked", "review_blocked: still wrong")
    edited = _finished("blocked", "workload_execution_failed: wa", {"edit": ["a.py"]})
    with pytest.raises(NoProgressFollowUpRefused) as refused:
        check([rereview, edited])
    assert refused.value.kind == "no_progress_followup" and refused.value.reasons == ("review_blocked",
                                                                                      "workload_execution_failed")
    check([rereview])  # One block: a re-review may follow it.
    check([_finished("blocked", "review_blocked: x", {"edit": ["a.py"]}), rereview])  # Edited: the per-file
    # stop counts it.
    check([rereview, edited], [frozenset({"Host test ended failed"}), frozenset()])  # The test result changed.
    check([_finished("blocked", "review_blocked: x", evidence={"revision": 3}),
           _finished("blocked", "review_blocked: y", evidence={"revision": 2})])  # The project changed.
    # Blocked in execution, not by its reviews: the repeated-failure stop judges it, which counts getting further.
    check([_finished("blocked", "workload_execution_failed: wa"), rereview])
    check([_finished("accepted", None), rereview])
    with pytest.raises(NoProgressFollowUpRefused):  # Route trouble that may clear neither counts nor resets.
        check([_finished("blocked", "model_recovery_blocked: cooling"), rereview,
               _finished("cancelled", None), edited])


def test_a_workflow_past_round_five_still_gets_its_completion_notice(tmp_path):
    """Auditor (Grok review of 305): the completion notice, which delivery waits on, refused more than 5 rounds."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow_runtime import _accepted, _clear, _requested, _stop, _until
    scenario = _Scripted(tmp_path, [["A"], ["B"], ["C"], ["D"], ["E"], ["F"], []])
    scenario.create()
    _requested(scenario, scenario.workflow_id)  # The runtime runs the rounds and then writes the notice.
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=2)
    try:
        runtime.start()
        # Seven rounds: this proves the notice, not speed, so a loaded run gets a longer wait than _accepted's 10 s.
        _until(lambda: runtime.completion(scenario.workflow_id), timeout=120)
        completion = _accepted(runtime, scenario.workflow_id)
        read = scenario.controller.read(scenario.workflow_id)
        assert completion["round_count"] == len(read["rounds"]) == 7
        assert completion["current_operation_id"] == read["rounds"][6]["operation_id"]
        notice = runtime.completion_notice(scenario.workflow_id)  # What delivery hands the owner's turn.
        assert notice is not None and json.loads(notice.content)["completion"]["round_count"] == 7
        _stop(runtime)
        _clear(scenario.broker)
    finally:
        runtime.stop(timeout_seconds=10)
