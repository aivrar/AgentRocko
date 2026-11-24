"""Source325a (baby step 5): an own-tools job whose CLI died gets one retry on the same route, then moves on.

Before, a job whose CLI's process was killed went straight to another route: its codes (cli_exit_error; for the Claude
worker provider_failed, "Claude reported unknown") are not retry codes. In Part C that sent work to free routes after
two kills and a workflow ended blocked.

Real durable workflows (journal, controller, supervisor, lease broker, AR's real recovery) on stand-in routes; no
model call. What is a stand-in, and only that:
- the routes and their answers;
- "step wa uses its CLI's own tools" (own_tools_step, as the Source319a tests do it);
- in the tests without "real_child" in their name, the job itself: it raises the error a died job raises;
- in the "real_child" tests the CLI: a script run as a real child by AR's real job runner in the real sandbox, which
  kills its own process with signal 9, or prints the failure line a CLI prints. Where the step's job record sits
  (jobs_root_of, step_experiment) is fixed by the fixture, which has no project-copy authority.
Login files are stand-in files the stand-in CLI writes itself.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko.model_failure_steps import RETRY, next_step
from agent_rocko.model_harness_runtime import recursive_request_id
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.provider_failure_receipts import capture_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, POSIX, _area, _fake_job, _fresh_lock_proof, _seam, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import WORKFLOW, _failed_record, _in_reply, _job_seam, _open, _own_tools, _rows

BACKUP = "model-route:backup"


def _workflow(tmp_path, monkeypatch, wa, *, own=True, host_only=False, backup=True, retry_once=True, prepare=None):
    """A real workflow whose step wa runs `wa(request, n)` as its n-th try, on whichever route recovery chose:
    inside an own-tools job (own) or as an ordinary model call. `host_only`: what the worker route says of its own
    exchange (False as the Codex and Grok routes, True as the Claude route). `backup`: a second connected route at
    another provider that no step names. Returns the result, each try's request id, recovery's decisions for wa
    as (code, action, moved to), and every code recovery asked died_unnamed about (and what it passed with each)."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True, host_only=host_only, backup=backup)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    if prepare is not None:
        prepare(scenario)
    tries, asked, passed, real = [], [], [], getattr(fab, "died_unnamed", None)

    def job(request):
        tries.append(request.request_id)
        wa(request, len(tries))

    def died_unnamed(fabric, code, **more):
        asked.append(code)
        passed.append(more)
        return real(fabric, code, **more)
    if real is not None:  # (On the code before Source325a nothing asks: the tests then show what it did.)
        monkeypatch.setattr(fab, "died_unnamed", died_unnamed)
    (_own_tools(scenario, job, monkeypatch.setattr) if own else _in_reply(scenario, job))
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads,
        policy={"max_workers": 1, "failure_recovery": {"retry_once": retry_once, "fallback_capsules": {},
                                                       "minimum_context_tokens": 16384, "privacy": "local_only"}},
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    decisions = [(row["code"], row["action"], row.get("to_route_ref")) for entry in result["rounds"]
                 for row in entry.get("recovery", {}).get("decisions", []) if row["workload_id"] == "wa"]
    return SimpleNamespace(scenario=scenario, result=result, tries=tries, decisions=decisions, asked=asked,
                           passed=passed)


def _dies(times, code="cli_exit_error", error=fab.OwnToolsError):
    """The step's first `times` tries end as a job whose CLI died ends (or with `code`)."""
    def wa(request, n):
        if n <= times:
            raise error(code, "a test failure")
    return wa


# --- The rule: once more on the same route, then on as before ---------------------------------------------------------

@pytest.mark.parametrize("host_only", [False, True], ids=["codex_or_grok_like_route", "claude_like_route"])
def test_a_job_whose_cli_died_runs_once_more_on_the_same_route(tmp_path, monkeypatch, host_only):
    done = _workflow(tmp_path, monkeypatch, _dies(1), host_only=host_only)
    seen = (done.result["status"], done.result["reason"], done.decisions, len(done.tries))
    # Before Source325a: [("cli_exit_error", "fallback", "model-route:backup")], with another route connected.
    assert done.decisions == [("cli_exit_error", "retry", None)], seen
    assert done.result["status"] == "accepted" and len(done.tries) == 2, seen
    assert not done.scenario.backup.requests, "the other route was never called"
    failed = _failed_record(done.scenario, done.result["rounds"][0]["operation_id"])
    assert (failed["own_tools_job"], failed["error_code"], failed["exchange_host_only"]) == (
        True, "cli_exit_error", host_only)
    # What recovery asked: about exactly that attempt of that step, with what finds the step's job record.
    assert done.asked == ["cli_exit_error"]
    passed, = done.passed
    assert passed["spec"]["workload_id"] == "wa" and passed["attempt"] == 1
    assert passed["operation_id"] == done.result["rounds"][0]["operation_id"]
    assert sorted(passed["original_by_id"]) == sorted(row["workload_id"] for row in done.scenario.workloads)
    assert passed["workflow_context"]["original_workloads"] == list(passed["original_by_id"].values())


def test_a_second_death_on_that_route_moves_the_step_to_the_next_route_as_before(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, _dies(2))
    seen = (done.result["status"], done.result["reason"], done.decisions, len(done.tries))
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP)], seen
    assert done.result["status"] == "accepted" and len(done.tries) == 3, seen
    assert len(done.scenario.backup.requests) == 1, "the third try ran on the other route"


def test_one_retry_only_with_no_other_route_the_second_death_stands(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, _dies(9), backup=False)
    # The same end the first death had before Source325a, now after the one retry.
    assert (done.result["status"], done.result["reason"]) == (
        "blocked", "model_recovery_blocked:recovery_candidates_exhausted:wa")
    assert done.decisions == [("cli_exit_error", "retry", None)] and len(done.tries) == 2, "no loop"


# --- Who does not get it ----------------------------------------------------------------------------------------------

def _usage(policy):
    def prepare(scenario):
        rows = scenario.resolver.configured_model_routes
        scenario.resolver.configured_model_routes = lambda: [
            {**row, "usage_policy": policy} if row["route_ref"] == "model-route:worker" else row for row in rows()]
    return prepare


@pytest.mark.parametrize("policy", ["free_tier", "trial"])
def test_a_free_or_trial_route_gets_the_next_route_never_the_retry(tmp_path, monkeypatch, policy):
    done = _workflow(tmp_path, monkeypatch, _dies(1), prepare=_usage(policy))
    assert done.decisions == [("cli_exit_error", "fallback", BACKUP)], done.result["reason"]
    assert done.result["status"] == "accepted" and len(done.scenario.backup.requests) == 1


def test_the_retry_is_the_ordinary_one_and_is_off_when_retry_once_is_off(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, _dies(1), retry_once=False)
    assert done.decisions == [("cli_exit_error", "fallback", BACKUP)], done.result["reason"]


@pytest.mark.parametrize("state", ["cooling", "out"])
def test_a_login_ar_knows_is_cooling_or_used_up_is_not_given_the_retry(tmp_path, monkeypatch, state):
    """AR's own marks (model_route_cooling), shown on the route's status the way the real route owner shows them
    (model_route_execution.route_statuses ends with the same overlay)."""
    from agent_rocko import model_route_cooling as cooling
    monkeypatch.setattr(cooling, "_rows", {})
    monkeypatch.setattr(cooling, "_last_failure", {})

    def prepare(scenario):
        rows = scenario.resolver.route_statuses
        scenario.resolver.route_statuses = lambda: cooling.overlay(rows(), scenario.resolver.configured_model_routes)
        logins.append(scenario.worker.route.provider_id)
    logins = []

    def wa(request, n):
        if n == 1:  # AR learns it while the job runs, as its own note of a failed call does.
            (cooling.cool(logins[0], reason="repeated_failures") if state == "cooling" else cooling.mark_out(logins[0]))
            raise fab.OwnToolsError("cli_exit_error", "a test failure")
    done = _workflow(tmp_path, monkeypatch, wa, prepare=prepare)
    assert cooling.left(logins[0]) > 0
    assert done.decisions == [("cli_exit_error", "fallback", BACKUP)], (done.result["status"], done.result["reason"])
    assert done.asked == ["cli_exit_error"], "the job did die unnamed; the login's own state kept the retry from it"


@pytest.mark.parametrize("code", ["provider_rate_limited", "provider_account_unavailable", "context_budget_exhausted",
                                  "job_looping", "job_waiting_input", "cli_job_failed", "cli_job_capture_failed"])
def test_a_failure_ar_names_keeps_the_step_it_had(tmp_path, monkeypatch, code):
    done = _workflow(tmp_path, monkeypatch, _dies(1, code))
    assert done.decisions == [(code, "fallback", BACKUP)], (done.result["status"], done.result["reason"])
    assert done.asked == [code], "asked, and answered no"


def test_a_code_that_was_a_retry_code_already_is_not_asked_about(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, _dies(1, "transport_error"))
    assert done.decisions == [("transport_error", "retry", None)] and done.asked == []


@pytest.mark.parametrize("code", ["cli_exit_error", "provider_failed"])
def test_the_same_code_outside_an_own_tools_job_moves_on_as_before(tmp_path, monkeypatch, code):
    """A CLI route called with AR's tools, or any other route: its failure record does not say own-tools job."""
    done = _workflow(tmp_path, monkeypatch, _dies(1, code, ModelProviderError), own=False, host_only=True)
    assert done.decisions == [(code, "fallback", BACKUP)], (done.result["status"], done.result["reason"])
    assert done.asked == [], "not an own-tools job: the question is not asked"
    assert "own_tools_job" not in _failed_record(done.scenario, done.result["rounds"][0]["operation_id"])


def test_the_shared_tables_are_as_they_were():
    """The retry is not a new retry code: every other reader of RETRY and next_step reads what it read before."""
    assert "cli_exit_error" not in RETRY and "provider_failed" not in RETRY
    assert next_step("cli_exit_error") == next_step("provider_failed") == "fallback"
    for code in ("cli_exit_error", "provider_failed"):
        assert failure_action(capture_provider_failure(fab.OwnToolsError(code, "x"))) == "fallback"
    assert failure_action(capture_provider_failure(ModelExecutionCancelled())) is None, "a cancel is never run again"


# --- The question itself: AR's own row for the job of exactly that attempt --------------------------------------------

@POSIX
def test_a_provider_failed_counts_only_when_the_row_of_that_attempt_s_job_names_nothing_more(project_area,
                                                                                             monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="provider_failed", stopped_by="provider_failed", edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    area = _area(project_area)

    def row(**changes):
        state = fab._read_state(area)
        state["runs"][0].update(changes)
        fab._write_state(area, state)
    row(request_id=recursive_request_id("op-1", "edit", 1))
    monkeypatch.setattr(fab, "jobs_root_of", lambda _: project_area / "state" / "cli-jobs")
    experiments = {"edit": "exp-1"}
    monkeypatch.setattr(fab, "step_experiment", lambda fabric, spec, context, by_id: experiments[spec["workload_id"]])

    def ask(code="provider_failed", step="edit", **more):
        return fab.died_unnamed(SimpleNamespace(), code, **{
            "spec": {"workload_id": step}, "workflow_context": {}, "original_by_id": {}, "operation_id": "op-1",
            "attempt": 1, **more})
    before = (area / "state.json").read_bytes()
    assert ask() is True
    assert (area / "state.json").read_bytes() == before, "asking writes nothing"
    # Another attempt's, another operation's or another step's job is not this one.
    assert ask(attempt=2) is False and ask(operation_id="op-2") is False
    experiments["review"] = "exp-1"
    assert ask(step="review") is False
    experiments["edit"] = None
    assert ask() is False, "a step with no project copy has no job record"
    experiments["edit"] = "exp-1"
    # A failure AR names has a word of its own; a stop that is not this code is not this failure.
    for word in ("model_unavailable", "rate_limited", "signed_out", "quota", "context_full", "user_cancelled", None):
        row(stopped_by=word)
        assert ask() is False, word
    row(stopped_by="provider_failed", code="timeout")
    assert ask() is False
    row(code="cancelled", stopped_by="cancelled")
    assert ask("cancelled") is False, "only this one code is read from the row"
    row(stopped_by="provider_failed")
    row(code="provider_failed", ended=False, marker=str(project_area / "state" / "cli-jobs" / "running" / "gone.json"))
    assert ask() is False, "a job with no end in the record has not been seen to die"
    row(ended=True)
    assert ask() is True
    # The process's own end needs no row: the failure record's code says it.
    assert ask("cli_exit_error") is True and ask("cli_exit_error", step="review", attempt=7) is True
    for code in ("timeout", "job_looping", "provider_rate_limited", "cancelled", "cli_job_failed", "", None):
        assert ask(code) is False, code
    # Nothing here raises: a record that can't be read, or a lookup that fails, answers no.
    monkeypatch.setattr(fab, "step_experiment", lambda *args: (_ for _ in ()).throw(KeyError("no such agent")))
    assert ask() is False
    monkeypatch.setattr(fab, "step_experiment", lambda fabric, spec, context, by_id: "exp-1")
    (area / "state.json").write_text("{not json")
    assert ask() is False
    monkeypatch.setattr(fab, "jobs_root_of", lambda _: None)
    assert ask() is False


# --- Real child: the CLI's own process really dies --------------------------------------------------------------------

DYING = CLI + r'''
if scenario == "dies":            # The CLI's own process is killed in the middle of its job (signal 9).
    os.kill(os.getpid(), 9)
if scenario == "turn_failed":     # The CLI reports a failed turn and says nothing AR has a name for.
    out(type="turn.failed", error={{"message": "the turn ended"}})
    time.sleep(60)
if scenario == "no_model":        # The CLI reports a failure AR names: its provider does not have the model.
    out(type="error", code="model_not_found", message="no such model")
    time.sleep(60)
'''


@pytest.fixture
def dying(stand_in):
    import sys
    stand_in.fake.write_text(DYING.format(python=sys.executable))
    return stand_in


KILLED = 137  # As the sandbox reports a process ended by signal 9 (128 + 9); the real kills of Part C read the same.


def _job_json(row):
    return json.loads((Path(row["records"]) / "job.json").read_text())


@SANDBOX
def test_real_child_a_cli_killed_mid_job_is_run_again_on_the_same_route_from_the_kept_patch(tmp_path, dying,
                                                                                            monkeypatch):
    run, seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies" if n == 1 else "report"))
    result = done.result
    assert done.decisions == [("cli_exit_error", "retry", None)], (result["status"], result["reason"])
    assert result["status"] == "accepted" and len(result["rounds"]) == 2 and len(done.tries) == 2
    assert not done.scenario.backup.requests, "the other route was never called"
    # AR's record: the job's own process ended by signal 9 with its work kept; nothing of AR's had stopped it.
    died, again = _rows(dying)
    assert (died["ok"], died["code"], died["stopped_by"], died["patch_files"], died["ended"]) == (
        False, "cli_exit_error", None, 1, True)
    assert _job_json(died)["returncode"] == KILLED and died["request_id"] == done.tries[0]
    failed = _failed_record(done.scenario, result["rounds"][0]["operation_id"])
    assert (failed["error_code"], failed["own_tools_job"], failed["exchange_host_only"]) == (
        "cli_exit_error", True, False)
    # The retry: a new job on the same route, in a fresh copy that starts from the kept patch, and told so.
    assert again["ok"] is True and again["request_id"] == done.tries[1] and again["provider"] == died["provider"]
    first, second = seen
    assert second["copy"] != first["copy"] and (second["copy"] / "app.py").read_text() == "print('two')\n"
    assert "Earlier work on this change is in the folder already" in second["prompt"]
    assert "started with: print('two')" in again["handoff"], "the new job found the earlier job's edit"


@SANDBOX
def test_real_child_killed_a_second_time_the_step_moves_to_another_route(tmp_path, dying, monkeypatch):
    run, seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)
    done = _workflow(tmp_path, monkeypatch, lambda request, n: run(request, "dies") if n <= 2 else None)
    result = done.result
    assert done.decisions == [("cli_exit_error", "retry", None), ("cli_exit_error", "fallback", BACKUP)], (
        result["status"], result["reason"])
    assert result["status"] == "accepted" and len(done.tries) == 3 and len(seen) == 2
    assert len(done.scenario.backup.requests) == 1, "the other route answered the step"
    first, second = _rows(dying)
    assert [(row["code"], row["stopped_by"], _job_json(row)["returncode"]) for row in (first, second)] == [
        ("cli_exit_error", None, KILLED)] * 2
    assert (seen[1]["copy"] / "app.py").read_text() == "print('two')\n", "the second job started from the kept patch"
    assert Path(second["patch"]).exists() and second["patch_files"] == 1, "and its work is kept for the next route"


@SANDBOX
@pytest.mark.parametrize("scenario, word, retried", [("turn_failed", "provider_failed", True),
                                                     ("no_model", "model_unavailable", False)],
                         ids=["a_failure_nobody_named", "a_named_failure"])
def test_real_child_a_reported_failure_is_run_again_only_when_ar_has_no_name_for_it(tmp_path, dying, monkeypatch,
                                                                                    scenario, word, retried):
    run, seen = _job_seam(dying.root, dying.fake, monkeypatch.setattr, host_only=False)

    def wa(request, n):
        if n == 1:
            run(request, scenario)
        elif retried:
            run(request, "report")
    done = _workflow(tmp_path, monkeypatch, wa)
    result = done.result
    stopped = _rows(dying)[0]
    assert (stopped["code"], stopped["stopped_by"], stopped["patch_files"]) == ("provider_failed", word, 1)
    assert done.asked == ["provider_failed"]
    expected = ("provider_failed", "retry", None) if retried else ("provider_failed", "fallback", BACKUP)
    assert done.decisions == [expected], (result["status"], result["reason"])
    assert result["status"] == "accepted" and len(done.scenario.backup.requests) == (0 if retried else 1)
    if retried:
        assert "started with: print('two')" in _rows(dying)[1]["handoff"]
