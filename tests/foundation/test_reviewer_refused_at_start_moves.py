"""Source329a (fix 1, baby step 5): a reviewer refused at its start is moved by recovery like any failed step.

Run 2B (vme-linekit-4): the run refused reviewer review1 before its call ("reviewer_not_independent": a reviewer that
uses its CLI's own tools on the provider of the work it reviews). The step failed with no record of a model call, so
recovery's planner never saw it (failure_is_not_a_model_call) and the workflow blocked at the reviewer. Now the run's
refusal is made inside the step's recorded call, nothing sent (as a login marked out is, Source125), with a route code
recovery moves a step for: the planner then takes the step to the next route by its own rules (same pool, cooling,
independence), with no rule of its own for reviewers.

Real durable workflows (journal, controller, supervisor, lease broker, AR's real recovery and AR's real run-time
independence check) on stand-in routes; no model call. What is a stand-in, and only that:
- the routes and their answers;
- "this reviewer step uses its CLI's own tools" on the routes named (own_tools_step, the one question both the run and
  recovery ask), and, where it ran, that job itself (the route's plain answer is used in its place);
- in the "real_child" test the worker's CLI: a script run as a real child by AR's real job runner in the real sandbox.
Login files are stand-in files the stand-in CLI writes itself.
"""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent_rocko import cli_job_fabric as fab
from .test_job_stop_keeps_work import project_area, stand_in  # noqa: F401  (fixtures, used by name)
from .test_job_vouched_limit import SANDBOX
from .test_orchestration_workflow import _Adapter
from .test_restart_reruns_step import WORKFLOW, _job_seam, _open, _own_tools, _rows
from .test_workflow_failure_recovery import _policy, _scenario

CODE = "reviewer_not_independent"


def _review(document):
    return json.dumps({"schema_version": 2, "plan_sha256": document["plan_sha256"], "verdict": "approved",
                       "summary": "Verified saved outputs",
                       "evidence_sha256": list(dict.fromkeys(row["artifact_sha256"] for row in document["dependencies"])),
                       "blocking_findings": [], "suggested_tasks": []})


def _work(document):
    return json.dumps({"worker": document["assignment"]["workload_id"], "ok": True})


def _either(document):
    return _review(document) if "plan_sha256" in document else _work(document)


def _own_on(monkeypatch, provider, step="ra"):
    """Stand-in: reviewer step `step` uses its CLI's own tools on routes of `provider` (elsewhere it uses AR's tools).
    Where such a job is let run, its job is the route's plain answer. Returns the steps whose own-tools job ran, and
    every step a reviewer job was started for through the real seam (none may be)."""
    real_step = fab.own_tools_step
    jobs, started = [], []

    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False):  # way2-2: way 2's step passes author_job
        if spec["workload_id"] == step and executor.route.provider_id == provider:
            return "own", executor
        return real_step(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                         workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job)
    monkeypatch.setattr(fab, "own_tools_step", own_tools_step)
    monkeypatch.setattr(fab, "run_reviewer", lambda *args, **values: started.append(values.get("workload_id")) or (
        _ for _ in ()).throw(AssertionError("a reviewer job was started")))
    return jobs, started


def _plain_jobs(scenario, monkeypatch, jobs):
    """An own-tools job that the run lets start is replaced by the route's plain answer (no job runner here)."""
    runtime = scenario.fabric.harness.runtime
    borrowed = runtime.execute_borrowed_role

    def execute_borrowed_role(session, **values):
        if values.get("own_tools_job") and values.get("refused_at_start") is None:
            jobs.append(values["workload_id"])
            values = {**values, "own_tools_job": False, "model_execution": None, "executor": values["executor"]._inner}
        return borrowed(session, **values)
    monkeypatch.setattr(runtime, "execute_borrowed_role", execute_borrowed_role)


def _decisions(result, step):
    return [(row["code"], row["action"], row.get("to_route_ref")) for entry in result["rounds"]
            for row in entry.get("recovery", {}).get("decisions", []) if row["workload_id"] == step]


def _ra_failed(scenario, result):
    from agent_rocko.model_harness_runtime import operation_stream_id
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == "workflow-ra")
    events = scenario.fabric.harness.runtime.store.read_correlation(
        operation_stream_id(capsule.session, result["rounds"][0]["operation_id"]), "recursive-model/ra/1")
    return [event.payload for event in events if event.event_type == "recursive.model.failed"]


def _same_provider_reviewer(tmp_path, *, other=True):
    """The workers and their reviewers' own route are at one provider (two models); `other`: one more connected
    route, at another provider, that no step names."""
    scenario = _scenario(tmp_path)
    scenario.worker.reply = _work
    scenario.reviewer.route = replace(scenario.reviewer.route, provider_id=scenario.worker.route.provider_id)
    assert scenario.reviewer.route.model != scenario.worker.route.model
    other_route = None
    if other:
        other_route = _Adapter("reviewer", _review)
        other_route.route = replace(other_route.route, provider_id="resolved.other-reviewer", model="other-model")
        other_route.native_tool_owner, other_route.context_tokens, other_route.host_only_exchange = False, 32768, True
        scenario.resolver.executors["model-route:other"] = other_route
    return scenario, other_route


def test_a_reviewer_the_run_refuses_at_its_start_is_moved_to_the_next_route(tmp_path, monkeypatch):
    scenario, other = _same_provider_reviewer(tmp_path)
    jobs, started = _own_on(monkeypatch, scenario.worker.route.provider_id)
    _plain_jobs(scenario, monkeypatch, jobs)
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    seen = (result["status"], result["reason"], _decisions(result, "ra"), len(other.requests))
    # Before Source329a: ("blocked", "workload_execution_failed:ra"), no decision: recovery never saw the step.
    assert _decisions(result, "ra") == [(CODE, "fallback", "model-route:other")], seen
    assert result["status"] == "accepted" and len(other.requests) == 1, seen
    # The refusal: nothing sent, no job started; its record is a failed model call with a route code.
    assert jobs == [] and started == []
    failed, = _ra_failed(scenario, result)
    assert (failed["error_code"], failed["host_tools_only"], failed["exchange_host_only"], failed["own_tools_job"]) \
        == (CODE, True, True, True)
    assert failed["provider_failure"] == {"version": 2, "category": "route", "code": CODE, "status_code": None,
                                          "process_returncode": None, "primary_failure": None}
    # rb, a reviewer with AR's tools on the same route, was not refused (the run's own rule is unchanged).
    assert [payload["assignment"]["workload_id"] for payload in scenario.reviewer.payloads] == ["rb"]


def test_a_refused_attempt_is_accepted_started_and_ended_in_one_append(tmp_path, monkeypatch):
    """R1: written in two appends, an AR that ended between them left the attempt started with no end; its replay then
    said IndeterminateModelAttempt for a call that sent nothing, and an own-tools step has no job row to close it by.
    Every append of ra's attempts is seen: the refused one is one append with its accept, start and end, so no state of
    the store has it started without its end. The moved attempt is an ordinary call (its accept, then its end)."""
    scenario, other = _same_provider_reviewer(tmp_path)
    jobs, started = _own_on(monkeypatch, scenario.worker.route.provider_id)
    _plain_jobs(scenario, monkeypatch, jobs)
    store = scenario.fabric.harness.runtime.store
    append, appends = store.append_command, []

    def append_command(**values):
        if values["correlation_id"].startswith("recursive-model/ra/"):
            appends.append(((values["stream_id"], values["correlation_id"]),
                            [spec.event_type for spec in values["events"]]))
        return append(**values)
    monkeypatch.setattr(store, "append_command", append_command)
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    assert result["status"] == "accepted", result["reason"]
    first, moved = appends[0][0], [types for attempt, types in appends[1:]]
    assert [types for attempt, types in appends if attempt == first] == [
        ["recursive.model.accepted", "recursive.model.started", "recursive.model.failed"]], appends
    assert moved[0] == ["recursive.model.accepted", "recursive.model.started"], appends
    assert moved[-1][0] == "recursive.model.completed", appends
    failed, = _ra_failed(scenario, result)  # The one end record, with the failure path's facts (as in the first test).
    assert (failed["error_code"], failed["host_tools_only"], failed["exchange_host_only"], failed["own_tools_job"]) \
        == (CODE, True, True, True)


def test_with_no_other_route_the_refusal_ends_as_recovery_s_own_no_route_left(tmp_path, monkeypatch):
    # The same pool rules the worker gets: the reviewer's route is not retried, and nothing else is connected.
    scenario, _ = _same_provider_reviewer(tmp_path, other=False)
    jobs, started = _own_on(monkeypatch, scenario.worker.route.provider_id)
    _plain_jobs(scenario, monkeypatch, jobs)
    scenario.create(max_repair_rounds=4, failure_recovery=_policy(retry_once=True))
    result = scenario.run()
    assert (result["status"], result["reason"]) == (
        "blocked", "model_recovery_blocked:recovery_candidates_exhausted:ra"), result["reason"]
    assert jobs == [] and started == [] and _decisions(result, "ra") == []


@SANDBOX
def test_real_child_the_reviewer_of_a_real_job_s_work_is_refused_without_a_process_and_moved(tmp_path, stand_in,
                                                                                             monkeypatch):
    """Worker wa's job runs for real (AR's real job runner, the real sandbox, the stand-in CLI as a real child). Its
    reviewer ra would use its CLI's own tools on the worker's own provider: the run refuses it at its start, no
    reviewer job is started, and recovery moves it to the route at another provider."""
    run, seen = _job_seam(stand_in.root, stand_in.fake, monkeypatch.setattr, host_only=False)
    scenario = _open(tmp_path, create=True, host_only=False, backup=True)
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    scenario.reviewer.route = replace(scenario.reviewer.route, provider_id=scenario.worker.route.provider_id)
    scenario.backup.reply = _either
    _own_tools(scenario, lambda request: run(request, "report"), monkeypatch.setattr)  # wa: a real job.
    _, started = _own_on(monkeypatch, scenario.worker.route.provider_id)
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 1, "failure_recovery": {"retry_once": True, "fallback_capsules": {},
                                                       "minimum_context_tokens": 16384, "privacy": "local_only"}},
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    status = (result["status"], result["reason"], _decisions(result, "ra"))
    assert _decisions(result, "ra") == [(CODE, "fallback", "model-route:backup")], status
    assert result["status"] == "accepted", status
    # One real job ran, wa's, and it ended well; nothing started for the refused reviewer.
    row, = _rows(stand_in)
    assert (row["ok"], row["ended"]) == (True, True) and len(seen) == 1 and started == []
    failed, = _ra_failed(scenario, result)
    assert (failed["error_code"], failed["host_tools_only"]) == (CODE, True)
    assert [payload["assignment"]["workload_id"] for payload in scenario.backup.payloads] == ["ra"]
