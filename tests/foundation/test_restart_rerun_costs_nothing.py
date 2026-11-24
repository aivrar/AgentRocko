"""Source323a (the endgame "robust", baby step 5, the bounded pass: fix A6).

A step whose own-tools job AR's restart ended fails with the restart's own code and the ordinary recovery runs it
again (Source319a). Before this fix that rerun was an ordinary one: it took a round of the repair budget, it was the
step's one retry, and a free or trial route got none. So a restart at the wrong moment ended a workflow that had
done nothing wrong.

Now the rerun after a restart is on the same route, counts as no round, uses no retry and holds on free and trial
routes too, for the step's first three reruns of that kind (the restart-repeat guard's own number). From the fourth
the ordinary budget applies as before.

The in-process tests are a real workflow (journal, controller, supervisor, recovery) whose step fails with the very
record a restart leaves. The last test kills a real AR process under a real child job and starts AR again."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import orchestration_workflow as workflow_module
from agent_rocko.orchestration_workflow_journal import (MAX_ROUND_INDEX, RESTART_RERUN_CODE, free_restart_rounds,
                                                        restart_rerun_limit, round_limit)
from . import test_restart_reruns_step as older
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _fresh_lock_proof, _job_processes, _markers, _until, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_restart_reruns_step import (WORKFLOW, _failed_record, _job_is_working, _job_seam, _open, _own_tools,
                                       _policy, _rows, _start_again)

RESTART = fab.INTERRUPTED
GONE = "route_unhealthy"


def test_the_numbers_are_the_guard_s_own():
    assert RESTART_RERUN_CODE == fab.INTERRUPTED == "cli_job_interrupted"
    assert restart_rerun_limit() == workflow_module._REPEATED_WAITING_STOP == 3


def _free_routes(scenario):
    """Every connected route says it is a free one, as a free-tier endpoint's row does."""
    rows = scenario.resolver.configured_model_routes
    scenario.resolver.configured_model_routes = lambda: [{**row, "usage_policy": "free_tier"} for row in rows()]


def _workflow(tmp_path, monkeypatch, failures, *, free=False, backup=False, recovery=None, before_failing=None,
              **policy):
    """A real workflow whose step wa, an own-tools job, fails with each code of `failures` in turn and then works.
    "cli_job_interrupted" is the failure record AR writes for a step whose job its restart ended."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True, host_only=False, backup=backup)
    if free:
        _free_routes(scenario)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    left = list(failures)

    def wa(request):
        if left:
            if before_failing is not None:
                before_failing(scenario, len(failures) - len(left))
            raise fab.OwnToolsError(left.pop(0), "a stand-in for the step's failure")
    calls = _own_tools(scenario, wa, monkeypatch.setattr)
    made = {**_policy(), **policy}
    made["failure_recovery"] = {**made["failure_recovery"], **(recovery or {})}
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads, policy=made,
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    return SimpleNamespace(scenario=scenario, result=result, calls=calls)


def _decisions(result):
    return [[(row["workload_id"], row["code"], row["action"]) for row in entry["recovery"]["decisions"]]
            for entry in result["rounds"][1:] if "recovery" in entry]


RERUN = [("wa", RESTART, "retry")]


# --- Counts as no round ------------------------------------------------------------------------------------------------

def test_a_rerun_after_a_restart_takes_no_round_of_a_budget_that_has_none(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, [RESTART], max_repair_rounds=0)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert len(done.result["rounds"]) == 2 and len(done.calls) == 2 and _decisions(done.result) == [RERUN]
    decision, = done.result["rounds"][1]["recovery"]["decisions"]
    assert decision["from_capsule_id"] == decision["to_capsule_id"] == "workflow-wa" and "to_route_ref" not in decision
    failed = _failed_record(done.scenario, done.result["rounds"][0]["operation_id"])
    assert failed["error_code"] == RESTART


def test_three_reruns_after_restarts_are_free_and_the_fourth_meets_the_ordinary_budget(tmp_path, monkeypatch):
    done = _workflow(tmp_path / "three", monkeypatch, [RESTART] * 3, max_repair_rounds=0)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert len(done.result["rounds"]) == 4 and _decisions(done.result) == [RERUN] * 3
    # A fresh read replays the record the same: four rounds under a budget of none.
    again = done.scenario.controller._journal(WORKFLOW).snapshot()
    assert len(again["rounds"]) == 4 and again["config"]["policy"]["max_repair_rounds"] == 0
    assert free_restart_rounds(again["rounds"]) == (3, {"wa": 3})
    # The fourth restart in a row: the crash-loop stop. The ordinary budget has no round left.
    looped = _workflow(tmp_path / "four", monkeypatch, [RESTART] * 4, max_repair_rounds=0)
    assert (looped.result["status"], looped.result["reason"]) == (
        "blocked", "model_recovery_blocked:recovery_budget_exhausted")
    assert len(looped.result["rounds"]) == 4 and len(looped.calls) == 4


def test_a_free_rerun_gives_the_repairs_no_extra_round():
    """The budget moves by the free rounds and only by them: after a rerun under a budget of none, the next repair
    still finds no round left (the controller compares the round's index with this limit)."""
    def entry(*decisions):
        return {"recovery": {"decisions": [dict(zip(("workload_id", "code", "action"), row)) for row in decisions]}}
    none, two = {"max_repair_rounds": 0}, {"max_repair_rounds": 2}
    plain = {}
    assert round_limit(none) == round_limit(none, [plain]) == 0 and round_limit(two, [plain, plain]) == 2
    assert round_limit(none, [plain, entry(*RERUN)]) == 1, "round 1 was the rerun: index 1 is the last, as 0 was"
    assert round_limit(two, [plain, entry(*RERUN), plain, entry(*RERUN)]) == 4
    assert round_limit({"max_repair_rounds": None}, [plain, entry(*RERUN)]) == MAX_ROUND_INDEX, "the storage guard"
    assert round_limit({"max_repair_rounds": 4}, [plain] + [entry((f"s{n}", RESTART, "retry")) for n in range(20)]
                       ) == MAX_ROUND_INDEX, "never past the storage guard"
    # What does not count as no round.
    for other in (entry(("wa", RESTART, "fallback")), entry(("wa", "transport_error", "retry")),
                  entry(*RERUN, ("wb", "transport_error", "retry")), plain, {"recovery": None}, None):
        assert round_limit(none, [plain, other]) == 0
    moved = entry(*RERUN)
    moved["recovery"]["decisions"][0]["to_route_ref"] = "model-route:backup"
    assert round_limit(none, [plain, moved]) == 0
    # Each step has its own three; a round is free only when every rerun in it still is.
    both = entry(*RERUN, ("wb", RESTART, "retry"))
    assert free_restart_rounds([plain, both, both, both, both]) == (3, {"wa": 4, "wb": 4})
    assert free_restart_rounds([plain, entry(*RERUN)] * 3 + [both]) == (3, {"wa": 4, "wb": 1})


# --- Uses no retry, in either direction --------------------------------------------------------------------------------

def test_a_rerun_after_a_restart_needs_no_retry_setting(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, [RESTART], recovery={"retry_once": False})
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [RERUN]


def test_a_rerun_after_a_restart_does_not_spend_the_step_s_one_ordinary_retry(tmp_path, monkeypatch):
    done = _workflow(tmp_path / "after", monkeypatch, [RESTART, "transport_error"])
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [RERUN, [("wa", "transport_error", "retry")]]
    # And the other way round: the ordinary retry already spent does not stand in a restart's way.
    done = _workflow(tmp_path / "before", monkeypatch, ["transport_error", RESTART])
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [[("wa", "transport_error", "retry")], RERUN]
    # The ordinary retry is still one: a second ordinary failure on the same route has none.
    done = _workflow(tmp_path / "twice", monkeypatch, [RESTART, "transport_error", "transport_error"])
    assert done.result["status"] == "blocked" and len(done.result["rounds"]) == 3


def test_from_the_fourth_restart_the_ordinary_retry_applies_as_before(tmp_path, monkeypatch):
    """No fixed cap, a paid route with the one retry: three free reruns, the fourth is that one retry, a fifth has
    nothing left on this route (no other route is connected)."""
    done = _workflow(tmp_path / "four", monkeypatch, [RESTART] * 4)
    assert done.result["status"] == "accepted" and _decisions(done.result) == [RERUN] * 4
    done = _workflow(tmp_path / "five", monkeypatch, [RESTART] * 5)
    assert done.result["status"] == "blocked" and len(done.result["rounds"]) == 5 and len(done.calls) == 5


# --- Holds on free and trial routes --------------------------------------------------------------------------------------

def test_a_rerun_after_a_restart_holds_on_a_free_route_where_an_ordinary_failure_gets_no_retry(tmp_path, monkeypatch):
    done = _workflow(tmp_path / "restart", monkeypatch, [RESTART], free=True)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [RERUN]
    # The user's rule for every other failure stands: a free route gets a backup, never a retry.
    done = _workflow(tmp_path / "ordinary", monkeypatch, ["transport_error"], free=True)
    assert done.result["status"] == "blocked" and len(done.result["rounds"]) == 1


def test_with_a_backup_connected_the_rerun_after_a_restart_still_stays_on_its_own_route(tmp_path, monkeypatch):
    done = _workflow(tmp_path, monkeypatch, [RESTART], free=True, backup=True)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [RERUN] and done.scenario.backup.requests == []


# --- When the same route cannot take the rerun -----------------------------------------------------------------------------

def _own_route_goes_away(scenario, failed_before):
    """From now on the step's own route cannot be reached, as a CLI that was signed out meanwhile cannot; the backup
    route still can."""
    from agent_rocko.orchestrator_fabric import ModelRouteExecutionUnavailable
    recovery = scenario.controller.failure_recovery
    real = recovery.inspection_route

    def inspection_route(workflow_id, capsule, role, *, dispatch_id, **values):
        if workflow_id is None and capsule.capsule_id == "workflow-wa" and capsule.model_route_ref != "model-route:backup":
            raise ModelRouteExecutionUnavailable(GONE, "the route is not connected")
        return real(workflow_id, capsule, role, dispatch_id=dispatch_id, **values)
    recovery.inspection_route = inspection_route


def test_a_rerun_that_has_to_move_to_another_route_is_an_ordinary_round(tmp_path, monkeypatch):
    done = _workflow(tmp_path / "room", monkeypatch, [RESTART], backup=True, before_failing=_own_route_goes_away)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert _decisions(done.result) == [[("wa", RESTART, "fallback")]] and len(done.scenario.backup.requests) == 1
    # Under a budget with no round left there is none for it.
    done = _workflow(tmp_path / "none", monkeypatch, [RESTART], backup=True, before_failing=_own_route_goes_away,
                     max_repair_rounds=0)
    assert (done.result["status"], done.result["reason"]) == (
        "blocked", "model_recovery_blocked:recovery_budget_exhausted")
    assert len(done.result["rounds"]) == 1 and done.scenario.backup.requests == []


# --- Real child: AR killed under a job, on a free route, with no retry and no repair round ---------------------------------

HARD_POLICY = {"max_repair_rounds": 0, "recovery": {"retry_once": False}}


def _open_free(tmp, *, create, **how):
    scenario = _open(tmp, create=create, **how)
    _free_routes(scenario)
    return scenario


def child_main(tmp, root, fake):
    """The AR process of the kill test: the real workflow under the runtime's own dispatcher, its step wa a real
    child job. It never returns: the test ends it with SIGKILL."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open_free(tmp, create=True, host_only=False)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)

    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _job_seam(root, fake, setter, host_only=False)
    scenario.controller._job_steps = lambda config: [("wa", "exp-1")]
    _own_tools(scenario, lambda request: run(request, "thinks"), setter)
    policy = {**_policy(), "max_repair_rounds": 0}
    policy["failure_recovery"] = {**policy["failure_recovery"], "retry_once": False}
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads, policy=policy,
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    runtime.start()
    runtime.submit(WORKFLOW, "run-one")
    time.sleep(3600)


@SANDBOX
def test_real_child_ar_killed_under_a_job_on_a_free_route_with_no_retry_and_no_round_left_reruns_the_step_by_itself(
        tmp_path, stand_in, monkeypatch):
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_restart_rerun_costs_nothing import child_main; child_main(*sys.argv[1:])"
            % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(stand_in.root), str(stand_in.fake)],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def working():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            return _job_is_working(stand_in)
        row = _until(working, 120, "the step to be in the middle of its job")
        os.kill(ar.pid, signal.SIGKILL)  # AR dies under the job. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "the job to die with its AR process")
    assert row["ended"] is False and len(_markers(stand_in.root)) == 1

    # AR's next start over the same stores, with the same free route. Nothing is submitted or run by hand.
    monkeypatch.setattr(older, "_open", _open_free)
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"),
                         "job_other_route")
    result = again.result
    assert result["status"] == "accepted", result["reason"]
    assert result["policy"]["max_repair_rounds"] == 0 and result["policy"]["failure_recovery"]["retry_once"] is False
    assert len(result["rounds"]) == 2 and len(again.calls) == 1 and _decisions(result) == [RERUN]
    old, new = _rows(stand_in)
    assert (old["code"], old["stopped_by"], old["patch_files"]) == (RESTART, "ar_restarted", 1)
    assert new["ok"] is True and new["request_id"] == again.calls[0] and _markers(stand_in.root) == []
    given, = again.seen
    assert "The previous session stopped early (AR restarted)" in given["prompt"]
    assert (given["copy"] / "app.py").read_text() == "print('two')\n", "the rerun started from the kept patch"
    stop, = again.notice["job_report"]["stops"]
    assert stop["line"] == older.STOPPED_BY_RESTART


# --- The review's fixes ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("cap", [None, 0])
def test_at_the_storage_guard_there_is_no_free_rerun_and_the_words_are_the_budget_s(tmp_path, monkeypatch, cap):
    """F6. The record holds rounds up to the storage guard and no more. A restart at the last of them is not rerun:
    the workflow stops with the budget's own words. Before, the rerun was planned, the record refused the round
    after the guard, and the person read "round exceeds policy". (The guard is made small here to reach it.)"""
    from agent_rocko import orchestration_workflow_journal as journal_module
    monkeypatch.setattr(journal_module, "MAX_ROUND_INDEX", 1)
    monkeypatch.setattr(workflow_module, "MAX_ROUND_INDEX", 1)
    done = _workflow(tmp_path, monkeypatch, [RESTART, RESTART], max_repair_rounds=cap)
    assert (done.result["status"], done.result["reason"]) == (
        "blocked", "model_recovery_blocked:recovery_budget_exhausted")
    assert len(done.result["rounds"]) == 2 and len(done.calls) == 2 and _decisions(done.result) == [RERUN]


def test_the_slots_kept_for_rounds_follow_the_limit_the_rounds_are_checked_against(tmp_path, monkeypatch):
    """F7. A job's move of the limit is written only when the record keeps a slot for every round still allowed.
    After a free rerun one more round is allowed, so one more slot is kept. Asked from inside the running step, as
    a job's watch asks: a cap of 2, two rounds so far, one of them a free rerun, so 2 rounds are still allowed and
    4 slots are kept (those 2, the finish and a cancel's)."""
    from agent_rocko import orchestration_workflow_journal as journal_module
    seen = {}

    def end_of(state):
        return workflow_module.catch_all_of(state)["ends_at_ns"]

    def during_the_rerun(scenario, failed_before):
        if failed_before != 1:
            return
        journal = scenario.controller._journal(WORKFLOW)
        state = journal.snapshot()
        assert len(state["rounds"]) == 2 and round_limit(state["config"]["policy"], state["rounds"]) == 3
        with monkeypatch.context() as tight:
            tight.setattr(journal_module, "MAX_WORKFLOW_EVENTS", state["revision"] + 4)
            held = journal.extend_for_job(60, from_end_ns=end_of(state), end_of=end_of)
            seen["no_slot_to_spare"] = held.get("job_moved_from_ns")
            tight.setattr(journal_module, "MAX_WORKFLOW_EVENTS", state["revision"] + 5)
            moved = journal.extend_for_job(60, from_end_ns=end_of(state), end_of=end_of)
            seen["one_to_spare"] = moved.get("job_moved_from_ns") == end_of(state)
    done = _workflow(tmp_path, monkeypatch, [RESTART, "transport_error"], before_failing=during_the_rerun,
                     max_repair_rounds=2)
    assert done.result["status"] == "accepted", done.result["reason"]
    assert seen == {"no_slot_to_spare": None, "one_to_spare": True}
