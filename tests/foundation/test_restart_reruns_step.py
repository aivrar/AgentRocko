"""Source319a (baby step 5, build 2b): handled immediately after a failure.

1. A step whose own-tools job AR's restart ended runs again by itself, in the same workflow, from the kept patch.
2. Any other step caught by a restart stops the workflow with the reason "AR restarted", when, and which step; that
   stop is not counted as a failed attempt at the files.
Also: a kept patch git refuses takes the "could not be carried" branch; the dispatcher's first full pass is one log
line; the coordinator lease a dead AR process left is released when the workflow is taken up again (the runtime's
own _reconcile did that already; the real-child tests assert it).

An own-tools job's failure says so as its own saved fact, and the failed-step path accepts that on every route
(the user's decision A): a Codex or Grok worker's job is run again like a Claude worker's.

The three "real child" tests run a real workflow (journal, controller, supervisor, lease broker, recovery planner, the
workflow runtime's own dispatcher) in a Python process of its own that plays AR, end it with SIGKILL, and then start
the runtime again in this process over the same stores. Login files are stand-in files only.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import JobSettings
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.model_failure_steps import RETRY, next_step
from agent_rocko.model_provider import ModelExecutionCancelled, ModelProviderError
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _adapter, _fake_job, _fresh_lock_proof, _interrupted_run, _job_processes, _markers, _runs, _seam, _until,
    project_area, stand_in)
from .test_job_vouched_limit import SANDBOX

WORKFLOW = "workflow-under-test"


# --- The code ------------------------------------------------------------------------------------------------------------

def test_an_interrupted_job_is_a_known_failure_whose_next_step_is_the_same_route():
    error = fab.OwnToolsError(fab.INTERRUPTED, "AR restarted while this step's own-tools job was running")
    facts = capture_provider_failure(error)
    assert facts["code"] == "cli_job_interrupted" and facts["category"] == "provider"
    assert restore_provider_failure(facts).code == "cli_job_interrupted"
    assert "cli_job_interrupted" in RETRY and next_step("cli_job_interrupted") == "retry"
    assert failure_action(facts) == "retry"


# --- The row names its model call, and the lookup ----------------------------------------------------------------------

@POSIX
def test_a_run_s_row_names_the_model_call_it_is_the_job_of(project_area, monkeypatch):
    run, cli = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    run()
    row, = _runs(project_area)
    assert row["request_id"] == "r" and row["host_only_exchange"] is False and row["own_tools_job"] is True
    cli.adapter.host_only_exchange = True  # As the Claude route's adapter says of itself.
    run()
    assert _runs(project_area)[1]["host_only_exchange"] is True
    assert fab._call_of(SimpleNamespace(request_id=7), cli)["request_id"] is None, "only a text id is a call's id"


def _closed_by_restart(project_area, monkeypatch, request_id="recursive/abc"):
    """A row AR's start closed as interrupted, for the model call `request_id`."""
    area, job_root = _interrupted_run(project_area, monkeypatch)
    state = fab._read_state(area)
    state["runs"][0]["request_id"] = request_id
    fab._write_state(area, state)
    return area


@SANDBOX
def test_the_lookup_answers_only_for_the_run_of_that_call_closed_by_a_restart(project_area, monkeypatch):
    area = _closed_by_restart(project_area, monkeypatch)
    fabric = SimpleNamespace()
    monkeypatch.setattr(fab, "jobs_root_of", lambda _: project_area / "state" / "cli-jobs")
    ask = lambda **more: fab.interrupted_run(fabric, **{"experiment_id": "exp-1", "workload_id": "edit",  # noqa: E731
                                                        "request_id": "recursive/abc", **more})
    assert _runs(project_area)[0]["ended"] is False, "nobody has recovered it yet"
    found = ask()
    # The lookup itself recovered the run, under the area's lock, as the start-up thread would have.
    assert (found["code"], found["stopped_by"], found["ended"]) == ("cli_job_interrupted", "ar_restarted", True)
    assert found["patch_files"] == 2 and _markers(project_area) == []
    assert ask() == found, "asking again reads the same closed row"
    assert ask(request_id="recursive/other") is None, "another call's run is not this one"
    assert ask(workload_id="review") is None and ask(experiment_id="exp-2") is None
    assert ask(request_id="") is None and ask(request_id=None) is None
    # Source327a (item 11): a run that ended any other way is answered too. The question is asked only about a step
    # found running with nobody running it, so an end in the record means the step's own result was never saved.
    # (Before, each of the two below answered None and the step stayed running.)
    state = fab._read_state(area)
    state["runs"][0].update(stopped_by="nothing_new")
    fab._write_state(area, state)
    assert ask()["stopped_by"] == "nothing_new"
    state["runs"][0].update(stopped_by="ar_restarted", code="cli_job_failed")
    fab._write_state(area, state)
    assert ask()["code"] == "cli_job_failed"
    state["runs"][0].update(code="cli_job_interrupted")
    fab._write_state(area, state)
    assert ask() is not None
    # A run with no end in the record (and somebody holding it) is still not answered: see the tests above.
    (area / "state.json").write_text("{not json")
    assert ask() is None, "an unreadable record answers None; nothing is raised"
    monkeypatch.setattr(fab, "jobs_root_of", lambda _: None)
    assert ask() is None


@POSIX
def test_a_run_whose_marker_is_held_is_still_running_and_the_lookup_says_nothing(project_area, monkeypatch):
    area, _ = _interrupted_run(project_area, monkeypatch)
    state = fab._read_state(area)
    state["runs"][0]["request_id"] = "recursive/abc"
    fab._write_state(area, state)
    monkeypatch.setattr(fab, "jobs_root_of", lambda _: project_area / "state" / "cli-jobs")
    marker = Path(state["runs"][0]["marker"])
    held = fab._claim(marker)  # Another AR process is running that job.
    try:
        assert fab.interrupted_run(SimpleNamespace(), experiment_id="exp-1", workload_id="edit",
                                   request_id="recursive/abc") is None
        assert _runs(project_area)[0]["ended"] is False and marker.exists()
    finally:
        held.close()


# --- A kept patch that git refuses (the auditor's decision 2) -----------------------------------------------------------

def _stopped_with_a_patch(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="no_progress", edit="print('two')\n"))
    with pytest.raises(fab.OwnToolsError):
        run()
    return Path(_runs(project_area)[0]["patch"])


@SANDBOX
@pytest.mark.parametrize("how", ["does_not_fit", "cut_short"])
def test_a_kept_patch_git_refuses_starts_the_next_try_from_scratch_and_tells_it_why(project_area, monkeypatch, how):
    patch = _stopped_with_a_patch(project_area, monkeypatch)
    data = patch.read_bytes()
    # git itself refuses the kept patch. It no longer fits the file it changes (its old line is not in the project:
    # git apply ends with 1), or the file was cut short in the middle of a change (a corrupt patch: it ends with 128).
    broken = (data.replace(b"-print('one')", b"-print('zero')") if how == "does_not_fit"
              else data[:data.rindex(b"\n+")] + b"\n")
    assert broken != data and b"print('one')" in data
    patch.write_bytes(broken)
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()  # The step neither stops nor moves to another route: this try runs.
    first, second = _runs(project_area)
    assert seen[0]["app"] == "print('one')\n", "a fresh copy of the project"
    assert ("The previous session's changes could not be carried into this folder (git would not apply its kept "
            "patch to a fresh copy of the project). This folder is the project as it is now, with any work AR has "
            "taken from other jobs since: start your own work from scratch.") in seen[0]["prompt"]
    assert "Earlier work on this change is in the folder already" not in seen[0]["prompt"]
    assert "The previous session stopped early (no_progress)" in seen[0]["prompt"]
    assert patch.read_bytes() == broken, "the old patch file is left where it is"
    assert second["ok"] is True and second["patch_refused"] is True and "patch_refused" not in first
    # The copy the refused try made is gone; the area holds the first job's copy and this job's.
    area = project_area / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    assert sorted(path.name for path in area.glob("copy-*") if path.is_dir()) == sorted(
        Path(row["copy"]).name for row in (first, second))


@SANDBOX
def test_only_git_s_own_refusal_counts_a_sandbox_where_git_does_not_answer_is_a_copy_failure(project_area,
                                                                                            monkeypatch):
    patch = _stopped_with_a_patch(project_area, monkeypatch)
    patch.write_bytes(patch.read_bytes().replace(b"-print('one')", b"-print('zero')"))
    monkeypatch.setattr(cli_job_runner, "_git_answers", lambda box, cancellation=None: False)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_copy_failed", "cli_job_copy_failed keeps its meaning"
    assert "the first job's patch did not apply to a fresh copy" in str(stopped.value)


@SANDBOX
def test_git_answers_in_a_working_job_sandbox_and_a_patch_that_fits_is_applied_as_before(project_area, monkeypatch):
    _stopped_with_a_patch(project_area, monkeypatch)
    asked = []
    real = cli_job_runner._git_answers
    monkeypatch.setattr(cli_job_runner, "_git_answers", lambda box, cancellation=None: asked.append(1) or real(box))
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    assert seen[0]["app"] == "print('two')\n" and asked == [], "a patch that applies asks git nothing more"
    assert "patch_refused" not in _runs(project_area)[1]


def _git_steps(monkeypatch, before_apply=None):
    """AR's own git steps on a copy, as they really run, with each command's own words kept."""
    steps, real = [], cli_job_runner._watched_step

    def step(command, **more):
        words = command[command.index("git"):]
        if before_apply is not None and "apply" in words and "--check" not in words:
            before_apply()
        steps.append(words)
        return real(command, **more)
    monkeypatch.setattr(cli_job_runner, "_watched_step", step)
    return steps


def _copies(project_area):
    area = project_area / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    return sorted(path for path in area.glob("copy-*") if path.is_dir())


@SANDBOX
def test_refused_is_proven_without_writing_a_check_that_fails_never_reaches_the_real_apply(project_area,
                                                                                         monkeypatch):
    patch = _stopped_with_a_patch(project_area, monkeypatch)
    patch.write_bytes(patch.read_bytes().replace(b"-print('one')", b"-print('zero')"))
    steps = _git_steps(monkeypatch)
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run()
    applies = [words for words in steps if "apply" in words]
    assert len(applies) == 1 and "--check" in applies[0], "git was asked; nothing was written"
    assert applies[0][-3:] == ["--binary", "--whitespace=nowarn", cli_job_runner.AFTER_PATCH]
    assert any("rev-parse" in words for words in steps), "and git answers in that sandbox"
    assert _runs(project_area)[1]["patch_refused"] is True and seen[0]["app"] == "print('one')\n"


@SANDBOX
def test_a_patch_git_takes_whose_real_apply_then_fails_is_a_failed_copy_and_the_kept_work_stays(project_area,
                                                                                               monkeypatch):
    """A real write error after a check that passed: the copy's folder cannot be written when git applies."""
    patch = _stopped_with_a_patch(project_area, monkeypatch)
    kept = patch.read_bytes()
    first = _copies(project_area)
    locked = []

    def no_writing():
        new, = [path for path in _copies(project_area) if path not in first]
        new.chmod(0o555)
        locked.append(new)
    steps = _git_steps(monkeypatch, before_apply=no_writing)
    asked = []
    monkeypatch.setattr(cli_job_runner, "_git_answers", lambda box, cancellation=None: asked.append(1) or True)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    try:
        with pytest.raises(fab.OwnToolsError) as stopped:
            run()
    finally:
        for path in locked:
            path.chmod(0o755)
    applies = [words for words in steps if "apply" in words]
    assert ["--check" in words for words in applies] == [True, False], "the check passed, then the real apply ran"
    assert stopped.value.code == "cli_job_copy_failed" and asked == [], "not refused: git is asked nothing more"
    assert "the first job's patch did not apply to a fresh copy" in str(stopped.value)
    assert patch.read_bytes() == kept, "the kept work is still there for the next try"
    rows = _runs(project_area)
    assert rows[-1]["code"] == "cli_job_copy_failed" and not any(row.get("patch_refused") for row in rows)


@SANDBOX
def test_a_cancelled_step_is_cancelled_never_refused_no_fresh_copy_and_no_new_job(project_area, monkeypatch):
    patch = _stopped_with_a_patch(project_area, monkeypatch)
    patch.write_bytes(patch.read_bytes().replace(b"-print('one')", b"-print('zero')"))  # git would refuse it.
    before, copies = _runs(project_area), _copies(project_area)
    stop = threading.Event()
    stop.set()  # The person pressed Stop.
    asked, jobs = [], []
    monkeypatch.setattr(cli_job_runner, "_git_answers", lambda box, cancellation=None: asked.append(1) or True)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=jobs))
    with pytest.raises(ModelExecutionCancelled):
        run(cancellation=stop)
    assert jobs == [] and asked == [], "no new job, and git's refusal is not even asked about"
    assert _runs(project_area) == before, "no run and no failed-copy row: the step was cancelled"
    assert _copies(project_area) == copies, "no fresh copy is left"
    # The same patch with no Stop is refused, as before.
    run()
    assert _runs(project_area)[-1]["patch_refused"] is True and len(jobs) == 1


@SANDBOX
def test_git_answering_is_asked_of_the_real_sandbox_a_copy_with_no_repository_does_not_answer(project_area):
    from agent_rocko.cli_job_runner import make_job_copy
    from agent_rocko.cli_job_sandbox import JobSandbox
    import shutil
    area = project_area / "state" / "cli-jobs" / "aaaa" / "bbbb"
    area.mkdir(parents=True)
    for name, break_it, expected in (("with", False, True), ("without", True, False)):
        copy = make_job_copy(project_area / "project", area / ("copy-" + name))
        if break_it:
            shutil.rmtree(copy / ".git")
        box = JobSandbox(provider="codex", copy=copy, job_root=area / ("prepare-" + name))
        box.prepare()
        shutil.rmtree(box.after_dir, ignore_errors=True)  # As continue_copy does before its own git step.
        box.after_dir.mkdir(mode=0o700)
        try:
            assert cli_job_runner._git_answers(box) is expected, name
        finally:
            box.remove()


# --- The harness's record of an attempt a restart ended ----------------------------------------------------------------

def _started_attempt(tmp_path, *, completed=False, failed_code=None):
    """A real harness runtime and store holding what a dead AR process leaves of a step's model call: its accepted
    and started records and no end (or, for the other cases, an end)."""
    from agent_rocko.harness_event_store import HarnessEventSpec
    from agent_rocko.model_harness_runtime import operation_stream_id
    from .test_orchestration_workflow import _Scenario
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = scenario.fabric.harness.runtime
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == "workflow-wa")
    runtime._ensure_session(capsule.session)
    events = [HarnessEventSpec("recursive.model.started", {"workload_id": "wa", "attempt": 1,
                                                          "provider_id": "p", "requested_model": "m",
                                                          "privacy": "local_only"})]
    if completed:
        events.append(HarnessEventSpec("recursive.model.completed", {"workload_id": "wa", "attempt": 1}))
    if failed_code:
        events.append(HarnessEventSpec("recursive.model.failed", {"workload_id": "wa", "attempt": 1,
                                                                 "error_code": failed_code}))
    runtime._append(command_name="test.left-by-a-dead-process", command={}, stream_id=operation_stream_id(
        capsule.session, "operation-x"), stream_kind="operation", session=capsule.session,
        operation_id="operation-x", correlation_id="recursive-model/wa/1", events=tuple(events))
    read = lambda: [event for event in runtime.store.read_correlation(  # noqa: E731
        operation_stream_id(capsule.session, "operation-x"), "recursive-model/wa/1")]
    record = lambda **more: runtime.record_interrupted_attempt(capsule.session, **{  # noqa: E731
        "operation_id": "operation-x", "workload_id": "wa", "attempt": 1, "exchange_host_only": True,
        "error": fab.OwnToolsError(fab.INTERRUPTED, "AR restarted while this step's own-tools job was running"),
        **more})
    return SimpleNamespace(record=record, read=read, runtime=runtime, session=capsule.session)


def test_the_missing_end_record_is_written_once_with_the_typed_facts_the_recovery_reads(tmp_path):
    attempt = _started_attempt(tmp_path)
    assert attempt.record() is True
    failed, = [event.payload for event in attempt.read() if event.event_type == "recursive.model.failed"]
    assert failed["error_code"] == "cli_job_interrupted" and failed["error_type"] == "OwnToolsError"
    assert failed["provider_failure"] == {"version": 1, "category": "provider", "code": "cli_job_interrupted",
                                          "status_code": None, "process_returncode": None, "primary_failure": None}
    assert failed["host_tools_only"] is True and failed["exchange_host_only"] is True
    assert failed["recorded_after_restart"] is True and (failed["workload_id"], failed["attempt"]) == ("wa", 1)
    assert "own_tools_job" not in failed, "said only when the row says so"
    assert failure_action(failed["provider_failure"]) == "retry"
    count = len(attempt.read())
    assert attempt.record() is True and len(attempt.read()) == count, "writing it twice changes nothing"


def test_the_exchange_flag_is_the_route_s_own_and_never_assumed(tmp_path):
    attempt = _started_attempt(tmp_path)
    assert attempt.record(exchange_host_only=False) is True
    failed, = [event.payload for event in attempt.read() if event.event_type == "recursive.model.failed"]
    assert failed["exchange_host_only"] is False


def test_the_end_record_says_the_call_was_an_own_tools_job_when_the_row_says_so(tmp_path):
    attempt = _started_attempt(tmp_path)
    assert attempt.record(exchange_host_only=False, own_tools_job=True) is True
    failed, = [event.payload for event in attempt.read() if event.event_type == "recursive.model.failed"]
    assert failed["own_tools_job"] is True and failed["exchange_host_only"] is False, "each fact is its own"
    (tmp_path / "second").mkdir()
    other = _started_attempt(tmp_path / "second")
    assert other.record(own_tools_job="yes") is True
    failed, = [event.payload for event in other.read() if event.event_type == "recursive.model.failed"]
    assert "own_tools_job" not in failed, "only a plain yes"


@pytest.mark.parametrize("left", [{"completed": True}, {"failed_code": "timeout"}],
                         ids=["already_completed", "already_failed_another_way"])
def test_an_attempt_that_already_ended_is_left_as_it_ended(tmp_path, left):
    attempt = _started_attempt(tmp_path, **left)
    count = len(attempt.read())
    assert attempt.record() is False and len(attempt.read()) == count


def test_an_attempt_that_never_started_gets_no_end_and_only_a_typed_failure_is_taken(tmp_path):
    attempt = _started_attempt(tmp_path)
    assert attempt.record(attempt=2) is False, "attempt 2 has no start record"
    assert attempt.record(workload_id="wb") is False
    with pytest.raises(TypeError):
        attempt.record(error=RuntimeError("not a typed failure"))
    assert attempt.record(error=ModelProviderError("timeout", "another code")) is True, "the first end stands"
    assert attempt.record() is False, "and a second, different end is refused"


def test_a_session_busy_for_a_moment_is_waited_for_and_the_end_record_is_written(tmp_path):
    from agent_rocko.harness_event_store import session_stream_id
    attempt = _started_attempt(tmp_path)
    held = attempt.runtime.store.acquire_execution_lease(session_stream_id(attempt.session))
    release = threading.Timer(1.0, held.close)
    release.start()
    try:
        began = time.monotonic()
        assert attempt.record() is True, "a lock held for a moment does not leave the step unknown"
        assert time.monotonic() - began >= 0.9, "it waited for the holder"
    finally:
        release.cancel()
        release.join()
    assert [event.event_type for event in attempt.read()].count("recursive.model.failed") == 1


def test_a_session_held_past_the_stated_bound_answers_no_and_writes_nothing(tmp_path, monkeypatch):
    from agent_rocko import model_harness_runtime
    from agent_rocko.harness_event_store import session_stream_id
    assert model_harness_runtime.CHAT_LEASE_WAIT_SECONDS == 30.0, "the bound: the chat send's own wait"
    monkeypatch.setattr(model_harness_runtime, "CHAT_LEASE_WAIT_SECONDS", 0.6)
    attempt = _started_attempt(tmp_path)
    count = len(attempt.read())
    held = attempt.runtime.store.acquire_execution_lease(session_stream_id(attempt.session))
    try:
        began = time.monotonic()
        assert attempt.record() is False and 0.5 <= time.monotonic() - began < 10
    finally:
        held.close()
    assert len(attempt.read()) == count
    assert attempt.record() is True, "and the next look writes it"


def test_the_call_s_id_is_one_formula_fixed_by_operation_step_and_attempt():
    from agent_rocko.model_harness_runtime import recursive_request_id
    first = recursive_request_id("operation-x", "wa", 1)
    assert first == recursive_request_id("operation-x", "wa", 1) and first.startswith("recursive/")
    assert len({first, recursive_request_id("operation-x", "wa", 2), recursive_request_id("operation-x", "wb", 1),
                recursive_request_id("operation-y", "wa", 1)}) == 4


# --- The supervisor's hook ---------------------------------------------------------------------------------------------

def _left_running(tmp_path):
    """A step an earlier supervisor left running: admitted, gone to running, nobody running it."""
    from .test_recursive_operation_supervisor import _authority, _work
    authority, broker = _authority(tmp_path, (_work("inspect"),))
    admitted = authority.admit_ready(expected_operation_revision=authority.snapshot().revision, now_ns=200,
                                     command_id="admit-inspect")
    authority.transition_workload("inspect", "running", expected_operation_revision=admitted.snapshot.revision,
                                  expected_workload_attempt=1, observed_at_ns=201, command_id="running-before-crash")
    return authority, broker, admitted.admission.admitted[0]


def _supervise(authority, broker, resolver, run_id="after-restart"):
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    from .test_recursive_operation_supervisor import _clock
    called = []
    result = RecursiveOperationSupervisor(
        authority, broker, {"inspect": lambda context: called.append(context)}, clock_ns=_clock(),
        interrupted_resolver=resolver).run(run_id=run_id)
    assert called == [], "the hook never runs the step's executor"
    return result


def _answering(authority, broker, receipt, written=True):
    """A resolver that answers as cli_job_fabric.interrupted_step does, and what happened in which order."""
    order = []

    def record():
        order.append(("record", broker.lease_view(receipt.lease_id).status, authority.snapshot().workloads[0].state))
        return written

    def resolver(context):
        order.append(("asked", context.operation_id, context.workload.request.workload_id, context.attempt,
                      context.receipt.lease_id))
        return "cli_job_interrupted", record
    return resolver, order


def test_the_hook_fails_the_step_only_on_both_proofs_the_job_is_gone_and_so_is_its_hold_on_capacity(tmp_path):
    authority, broker, receipt = _left_running(tmp_path)
    resolver, order = _answering(authority, broker, receipt)
    asked = ("asked", "operation-1", "inspect", 1, receipt.lease_id)
    # 1. The job is gone by AR's record, but nothing proves the old process let go of its capacity: it stays unknown,
    #    and no end record is written for a step that stays running.
    result = _supervise(authority, broker, resolver)
    assert result.status == "indeterminate" and result.indeterminate_workload_ids == ("inspect",)
    assert result.snapshot.workloads[0].state == "running" and broker.lease_view(receipt.lease_id).status == "active"
    assert order == [asked], "asked, and nothing written"
    # 2. The lease has ended (here: released, as recover_stopped_local_requests does on its own proof): the question,
    #    then the end record with the lease already released and the step still running, then the step fails.
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id="rocko",
                   operation_id="operation-1", now_ns=5_000_000_000, reason="test_owner_exit_proven")
    result = _supervise(authority, broker, resolver, run_id="after-restart-2")
    assert order[1:] == [asked, ("record", "released", "running")]
    state, = result.snapshot.workloads
    assert result.status == "failed" and result.indeterminate_workload_ids == ()
    assert (state.state, state.failure_reason) == ("failed", "executor_error:cli_job_interrupted")
    assert broker.snapshot()["active_count"] == 0


def test_an_end_record_that_could_not_be_written_leaves_the_step_unknown(tmp_path):
    authority, broker, receipt = _left_running(tmp_path)
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id="rocko",
                   operation_id="operation-1", now_ns=5_000_000_000, reason="test_owner_exit_proven")
    for index, written in enumerate((False, None, "yes")):
        resolver, order = _answering(authority, broker, receipt, written=written)
        result = _supervise(authority, broker, resolver, run_id="after-restart-%d" % index)
        assert result.status == "indeterminate" and result.snapshot.workloads[0].state == "running", written
        assert [step[0] for step in order] == ["asked", "record"]


def test_the_hook_s_none_leaves_the_step_exactly_as_before(tmp_path):
    authority, broker, receipt = _left_running(tmp_path)
    result = _supervise(authority, broker, lambda context: None)
    assert result.status == "indeterminate" and result.snapshot.workloads[0].state == "running"
    assert broker.lease_view(receipt.lease_id).status == "active"
    # Also when the old process's hold on capacity is gone: no record of an interrupted job, no failure.
    broker.release(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token, owner_instance_id="rocko",
                   operation_id="operation-1", now_ns=5_000_000_000, reason="test_owner_exit_proven")
    result = _supervise(authority, broker, lambda context: None, run_id="after-restart-2")
    assert result.status == "indeterminate" and result.snapshot.workloads[0].state == "running"


@pytest.mark.parametrize("answer", ["cli_job_interrupted", 7, ("not_a_known_code", lambda: True),
                                    ("cli_job_interrupted", "not a call"), ("cli_job_interrupted",),
                                    RuntimeError("the record could not be read")],
                         ids=["code_alone", "not_text", "unknown_code", "record_is_no_call", "no_record",
                              "resolver_raised"])
def test_the_hook_takes_only_a_known_failure_code_with_the_call_that_records_it(tmp_path, answer):
    authority, broker, receipt = _left_running(tmp_path)

    def resolver(context):
        if isinstance(answer, Exception):
            raise answer
        return answer
    result = _supervise(authority, broker, resolver)
    assert result.status == "cleanup_failed" and result.snapshot.workloads[0].state == "running"
    assert broker.lease_view(receipt.lease_id).status == "active"


def test_the_hook_must_be_callable():
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    with pytest.raises(TypeError):
        RecursiveOperationSupervisor.__init__(object.__new__(RecursiveOperationSupervisor), None, None, {},
                                              interrupted_resolver="no")


# --- Which copy a step's record is under ------------------------------------------------------------------------------

def test_a_step_maps_to_its_record_as_the_step_itself_finds_it():
    edit = {"workload_id": "edit", "capsule_id": "worker", "role": "worker", "routing_phase": fab.EDIT_PHASE,
            "depends_on": []}
    tests = {"workload_id": "tests", "capsule_id": "worker", "role": "worker", "routing_phase": fab.EDIT_PHASE,
             "depends_on": ["edit"], "test_command": {"argv": ["true"]}}
    review = {"workload_id": "review", "capsule_id": "reviewer", "role": "reviewer",
              "routing_phase": "operation.repository-tool.reviewer", "depends_on": ["edit", "tests"]}
    research = {"workload_id": "look", "capsule_id": "worker", "role": "worker",
                "routing_phase": "operation.repository-analysis.worker", "depends_on": []}
    by_id = {row["workload_id"]: row for row in (edit, tests, review, research)}
    asked = []

    def assignment_context(capsule_id, original_request):
        asked.append((capsule_id, original_request))
        return {"options": {"experiment_id": "copy-of-" + capsule_id}}
    fabric = SimpleNamespace(task_workspace_authority=SimpleNamespace(assignment_context=assignment_context))
    context = {"original_request": "the request"}
    assert fab.step_experiment(fabric, edit, context, by_id) == "copy-of-worker"
    assert fab.step_experiment(fabric, review, context, by_id) == "copy-of-worker", "under the worker's copy"
    assert asked == [("worker", "the request")] * 2
    assert fab.step_experiment(fabric, tests, context, by_id) is None, "a host test is no own-tools job"
    assert fab.step_experiment(fabric, research, context, by_id) is None, "a worker that edits no project copy"
    assert fab.step_experiment(fabric, edit, None, by_id) is None
    assert fab.step_experiment(SimpleNamespace(), edit, context, by_id) is None
    two = {**review, "depends_on": ["edit", "edit2"]}
    assert fab.step_experiment(fabric, two, context, {**by_id, "review": two, "edit2": {**edit, "workload_id": "edit2"}}
                               ) is None, "a reviewer of two editing workers runs no own-tools job"
    fabric.task_workspace_authority.assignment_context = lambda *args: None
    assert fab.step_experiment(fabric, edit, context, by_id) is None


def test_on_a_real_workspace_workflow_the_hook_finds_the_same_record_as_the_job_report(tmp_path, monkeypatch):
    """The real workspace authority and a real edit, host test, review workflow: the copy the hook looks under for
    each step is the one _job_steps names (318a), and the host test step has none."""
    from .test_task_workspace_authorization import OPTIONS, setup_task
    from .test_workflow_host_test_stage import host_workflow
    monkeypatch.setenv("AR_HARNESS_FAST_PATH", "0")
    env = setup_task(tmp_path, monkeypatch, options={**OPTIONS, "max_writes": 3, "max_runs": 3})
    host_workflow(env, monkeypatch, author=True)
    config = env.controller._journal("host-tests").snapshot()["config"]
    by_id = {row["workload_id"]: row for row in config["original_workloads"]}
    context = {"original_request": config.get("original_request")}
    found = {name: fab.step_experiment(env.fabric, spec, context, by_id) for name, spec in by_id.items()}
    assert found.pop("tests") is None
    assert sorted(found.items()) == sorted(env.controller._job_steps(config))
    assert set(found.values()) == {OPTIONS["experiment_id"]} and len(found) == 2


def _hook(monkeypatch, run=None, lines=None):
    """interrupted_step over a stand-in fabric: what it asked AR's record, and what it had the harness write."""
    spec = {"workload_id": "edit", "capsule_id": "worker", "role": "worker", "routing_phase": fab.EDIT_PHASE}
    recorded, rows = [], []

    def record(session, **values):
        recorded.append((session, values))
        return True
    # Source331a: AR's event store, as every runtime has one, with no refused attempt in it (refused_attempt).
    store = SimpleNamespace(read_command_range=lambda command_id: None)
    fabric = SimpleNamespace(harness=SimpleNamespace(runtime=SimpleNamespace(record_interrupted_attempt=record,
                                                                             store=store)))
    if lines is not None:
        fabric.operation_log = SimpleNamespace(emit=lambda **line: lines.append(line))
    monkeypatch.setattr(fab, "step_experiment", lambda *args: "copy")
    monkeypatch.setattr(fab, "interrupted_run", lambda fabric, **asked: rows.append(asked) or (
        {"host_only_exchange": True, "own_tools_job": True} if run is None else run))

    def ask(**more):
        return fab.interrupted_step(fabric, **{
            "workloads": [{"workload_id": "other"}, spec], "workload_id": "edit",
            "capsule_of": lambda row: SimpleNamespace(session="the session of " + row["capsule_id"]),
            "workflow_context": {}, "original_by_id": {}, "operation_id": "operation-x", "attempt": 2, **more})
    return SimpleNamespace(ask=ask, fabric=fabric, recorded=recorded, rows=rows)


def test_the_hook_s_answer_needs_the_closed_row_and_asking_writes_nothing(monkeypatch):
    from agent_rocko.model_harness_runtime import recursive_request_id
    hook = _hook(monkeypatch)
    code, write = hook.ask()
    assert code == "cli_job_interrupted" and hook.recorded == [], "asking writes nothing"
    assert hook.rows == [{"experiment_id": "copy", "workload_id": "edit",
                          "request_id": recursive_request_id("operation-x", "edit", 2)}]
    # The supervisor calls the second half once the old lease is proven released.
    assert write() is True
    session, values = hook.recorded[0]
    assert session == "the session of worker" and (
        values["operation_id"], values["workload_id"], values["attempt"]) == ("operation-x", "edit", 2)
    assert values["error"].code == "cli_job_interrupted"
    assert values["exchange_host_only"] is True and values["own_tools_job"] is True
    hook.fabric.harness.runtime.record_interrupted_attempt = lambda session, **values: False
    assert hook.ask()[1]() is False, "the harness said no (the attempt ended another way): the step stays unknown"
    hook.fabric.harness.runtime.record_interrupted_attempt = lambda session, **values: "yes"
    assert hook.ask()[1]() is False, "only a plain yes counts"
    monkeypatch.setattr(fab, "interrupted_run", lambda fabric, **asked: None)
    assert hook.ask() is None
    monkeypatch.setattr(fab, "step_experiment", lambda *args: None)
    assert hook.ask() is None and len(hook.recorded) == 1


@pytest.mark.parametrize("run, exchange, own", [
    ({"host_only_exchange": False, "own_tools_job": True}, False, True),
    ({"host_only_exchange": True, "own_tools_job": True}, True, True),
    ({"host_only_exchange": "yes", "own_tools_job": "yes"}, False, False),
    ({}, False, False),
], ids=["codex_or_grok", "claude", "not_plain_yeses", "no_facts"])
def test_the_end_record_carries_the_row_s_two_facts_whatever_the_route(monkeypatch, run, exchange, own):
    """The hook does not look at the route: it answers for every closed row and hands on the row's own facts."""
    hook = _hook(monkeypatch, run=run)
    code, write = hook.ask()
    assert code == "cli_job_interrupted" and write() is True
    values = hook.recorded[0][1]
    assert (values["exchange_host_only"], values["own_tools_job"]) == (exchange, own)


def test_the_hook_never_raises_any_error_is_one_log_line_and_the_step_stays_as_it_was(monkeypatch):
    lines = []
    hook = _hook(monkeypatch, lines=lines)

    def raising(error):
        def call(*args, **values):
            raise error
        return call
    said = lambda: [(line["event_type"], line["level"], line["details"]) for line in lines]  # noqa: E731
    # Asking: no such step, the copy lookup, AR's record, the agent's session.
    assert hook.ask(workloads=[]) is None
    assert said()[-1] == ("cli_job.interrupted_step.not_read", "WARNING", {
        "workload_id": "edit", "attempt": 2, "stage": "asking", "error_type": "StopIteration"})
    assert hook.ask(capsule_of=raising(KeyError("no such agent"))) is None and said()[-1][2]["error_type"] == "KeyError"
    monkeypatch.setattr(fab, "interrupted_run", raising(RuntimeError("the record could not be read")))
    assert hook.ask() is None and said()[-1][2]["error_type"] == "RuntimeError"
    monkeypatch.setattr(fab, "step_experiment", raising(ValueError("no workspace")))
    assert hook.ask() is None and said()[-1][2] == {"workload_id": "edit", "attempt": 2, "stage": "asking",
                                                    "error_type": "ValueError"}
    assert len(lines) == 4 and hook.recorded == [], "one line each, nothing written"
    # Recording: the harness raises. False, one line.
    hook = _hook(monkeypatch, lines=lines)
    hook.fabric.harness.runtime.record_interrupted_attempt = raising(OSError("the store is not there"))
    assert hook.ask()[1]() is False
    assert len(lines) == 5 and said()[-1][2] == {"workload_id": "edit", "attempt": 2, "stage": "recording",
                                                 "error_type": "OSError"}
    # A log that cannot be written, or none at all, changes nothing.
    hook.fabric.operation_log = SimpleNamespace(emit=raising(OSError("the log is full")))
    assert hook.ask(workloads=[]) is None and hook.ask()[1]() is False
    del hook.fabric.operation_log
    assert hook.ask(workloads=[]) is None and hook.ask()[1]() is False


# --- The restart's stop in plain words, and the stops that count attempts ----------------------------------------------

def _controller(started_ns):
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
    controller = object.__new__(OrchestrationWorkflowController)
    controller.fabric = SimpleNamespace(started_at_ns=started_ns)
    return controller


START = 1_794_392_954_000_000_000  # 2026-11-11 10:29:14 UTC


def _left(*steps, at=START - 1):
    return {"indeterminate_workload_ids": [name for name, _ in steps],
            "operation": {"workloads": [{"workload_id": name, "state": "running", "updated_at_ns": when or at}
                                        for name, when in steps]}}


def test_a_restart_s_stop_says_when_and_which_step_was_running():
    entry = {"workloads": [{"workload_id": "tests", "role": "worker", "test_command": {"argv": ["true"]}},
                           {"workload_id": "edit", "role": "worker"}, {"workload_id": "review", "role": "reviewer"}]}
    one = _controller(START)._restart_stop(entry, _left(("tests", None)))
    assert one == {"restarted_at_ms": START // 1_000_000,
                   "steps": [{"workload_id": "tests", "role": "worker", "host_test": True}],
                   "line": "AR restarted at 2026-11-11 10:29 UTC while step tests (the host test) was running. Its "
                           "result is unknown, so the workflow stopped here. This is not a failure of the work."}
    two = _controller(START)._restart_stop(entry, _left(("review", None), ("edit", None)))
    assert [step["workload_id"] for step in two["steps"]] == ["edit", "review"]
    assert two["line"] == ("AR restarted at 2026-11-11 10:29 UTC while steps edit (a worker) and review (a reviewer) "
                           "were running. Their results are unknown, so the workflow stopped here. This is not a "
                           "failure of the work.")


def test_a_step_this_process_itself_left_unknown_is_not_a_restart_s_stop():
    entry = {"workloads": [{"workload_id": "edit", "role": "worker"}, {"workload_id": "tests", "role": "worker"}]}
    controller = _controller(START)
    assert controller._restart_stop(entry, _left(("edit", START))) is None, "it went to running after this start"
    assert controller._restart_stop(entry, _left(("edit", None), ("tests", START + 5))) is None, "every step must"
    assert controller._restart_stop(entry, _left()) is None
    assert controller._restart_stop(entry, {**_left(("edit", None)), "indeterminate_workload_ids": ["edit", "gone"]}
                                    ) is None, "a step with no record proves nothing"
    assert _controller(None)._restart_stop(entry, _left(("edit", None))) is None, "no start time kept: no claim"
    saved = _left(("edit", None))
    saved["operation"]["workloads"][0]["updated_at_ns"] = "yesterday"
    assert controller._restart_stop(entry, saved) is None


def test_a_restart_stands_with_route_trouble_in_the_stops_that_count_attempts():
    from agent_rocko import orchestration_workflow as workflow
    assert workflow.RESTART_REASON == "ar_restarted"
    assert workflow._not_an_attempt("ar_restarted") and workflow._not_an_attempt("model_recovery_blocked:busy")
    for counted in ("indeterminate_work", "workload_execution_failed:wa", "ar_restarted:more", "", None,
                    "review_blocked:stale_evidence"):
        assert not workflow._not_an_attempt(counted), counted


def _finished(status, reason, paths=("a.py",)):
    return {"status": status, "reason": reason, "rounds": [],
            "config": {"policy": {"file_scopes": {"edit": list(paths)}}}}


def test_a_workflow_stopped_by_a_restart_is_not_counted_as_a_blocked_attempt_at_its_files(monkeypatch):
    from agent_rocko.orchestration_workflow import OrchestrationWorkflowController, RepeatedTargetRefused
    controller = object.__new__(OrchestrationWorkflowController)
    config = _finished("blocked", None)["config"]
    history = []
    monkeypatch.setattr(controller, "_finished_in_request", lambda continuation: iter(history))
    # Blocked for a reason of the work, then stopped by a restart: one attempt counted, a third workflow may start.
    history[:] = [_finished("blocked", "ar_restarted"), _finished("blocked", "review_blocked:stale_evidence")]
    controller._refuse_repeated_target({}, config)
    # Two restarts in a row say nothing about the work either.
    history[:] = [_finished("blocked", "ar_restarted"), _finished("blocked", "ar_restarted")]
    controller._refuse_repeated_target({}, config)
    # As before: two blocks of the work refuse a third; and the old reason for a restart counted (TRIAL21).
    history[:] = [_finished("blocked", "review_blocked:stale_evidence"), _finished("blocked", "indeterminate_work")]
    with pytest.raises(RepeatedTargetRefused):
        controller._refuse_repeated_target({}, config)
    # A restart between two real blocks neither counts nor resets, as route trouble does.
    history[:] = [_finished("blocked", "worker_output_coverage_missing"), _finished("blocked", "ar_restarted"),
                  _finished("blocked", "review_blocked:stale_evidence")]
    with pytest.raises(RepeatedTargetRefused):
        controller._refuse_repeated_target({}, config)


def _reviewed(status, reason):
    return {"status": status, "reason": reason, "rounds": [], "config": {"policy": {"file_scopes": {}}}}


def test_the_re_review_stop_and_the_repeated_failure_stop_treat_a_restart_as_route_trouble(monkeypatch):
    from agent_rocko.orchestration_workflow import NoProgressFollowUpRefused, OrchestrationWorkflowController
    controller = object.__new__(OrchestrationWorkflowController)
    history = []
    monkeypatch.setattr(controller, "_finished_in_request", lambda continuation: iter(history))
    # Re-review: a restart's stop neither counts nor resets, so the two review blocks around it still stop a third.
    history[:] = [_reviewed("blocked", "ar_restarted"), _reviewed("blocked", "review_blocked:stale_evidence"),
                  _reviewed("blocked", "review_blocked:stale_evidence")]
    with pytest.raises(NoProgressFollowUpRefused):
        controller._refuse_progressless_rereview({})
    # And one review block with a restart's stop is not two blocks of the work.
    history[:] = [_reviewed("blocked", "review_blocked:stale_evidence"), _reviewed("blocked", "ar_restarted")]
    controller._refuse_progressless_rereview({})
    # Repeated failure: two restarts in a row do not stop the request (two failures of the work would) ...
    history[:] = [_reviewed("blocked", "ar_restarted")] * 2
    controller._refuse_repeated_failure({})
    history[:] = [_reviewed("blocked", "worker_output_coverage_missing")] * 2
    with pytest.raises(ValueError, match="repeated_failure"):
        controller._refuse_repeated_failure({})
    # ... three in a row do, as with route trouble.
    history[:] = [_reviewed("blocked", "ar_restarted")] * 3
    with pytest.raises(ValueError, match="repeated_failure: the last 3 workflows"):
        controller._refuse_repeated_failure({})


# --- The dispatcher's first full pass ---------------------------------------------------------------------------------------

def _runtime(tmp_path, lines):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True)
    log = SimpleNamespace(emit=lambda **line: lines.append(line))
    return scenario, BoundedWorkflowRuntime(scenario.controller, max_active=1, operation_log=log)


def test_the_dispatcher_says_its_first_full_pass_in_one_line(tmp_path):
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    lines = []
    scenario, runtime = _runtime(tmp_path, [])
    scenario.create(max_workers=1)
    try:  # An earlier AR run: one workflow, run to its end and saved.
        runtime.start()
        runtime.submit(scenario.workflow_id, "run-one")
        _until(lambda: scenario.controller.read(scenario.workflow_id)["status"] == "accepted", 60, "the workflow")
    finally:
        runtime.stop(timeout_seconds=20)
    # A new start reads every saved workflow once, and says so in one line.
    again = BoundedWorkflowRuntime(scenario.controller, max_active=1,
                                   operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)))
    try:
        again.start()
        _until(lambda: [line for line in lines if line["event_type"] == "orchestrator.workflow.first_scan"], 30,
               "the first full pass")
        time.sleep(6)  # A later pass: the line is said once only.
    finally:
        again.stop(timeout_seconds=20)
    said = [line for line in lines if line["event_type"] == "orchestrator.workflow.first_scan"]
    assert len(said) == 1
    details = said[0]["details"]
    assert set(details) == {"pages", "streams", "milliseconds", "read_milliseconds", "pages_by_scan", "queued",
                            "unreadable"}
    assert details["pages_by_scan"] == {"workflow.run_requested": 1, "workflow.control": 1}, "both scans ended"
    # Wave 5 skips already-terminal (accepted) workflows during first_scan via _state_hints/_eligible(), so queued == 0.
    assert details["pages"] == 2 and details["streams"] == 1 and details["queued"] == 0, "the one saved workflow"
    assert 0 <= details["read_milliseconds"] <= details["milliseconds"] and details["unreadable"] == 0
    assert said[0]["level"] == "INFO" and said[0]["durable"] is True


# --- Real child: AR's process is killed in the middle of a real workflow ----------------------------------------------

def _open(tmp, *, create, host_only=True, backup=False):
    """The real workflow scenario over the stores under `tmp`: made (create) or opened again after a restart.
    `host_only`: what the worker route says of its own exchange. True as the Claude route says of itself
    (claude_sdk_provider); False as the Codex and Grok CLI routes say when they run with their own tools
    (native_cli_provider). `backup`: a second connected route, at another provider, that no step names."""
    from dataclasses import replace
    from .test_orchestration_workflow import _Adapter, _Scenario
    from .test_orchestrator_fabric import _create_route_bound_capsule
    scenario = _Scenario(Path(tmp), mode="approved", create_capsules=create)
    plain = lambda document: json.dumps({"worker": document["assignment"]["workload_id"], "ok": True})  # noqa: E731
    scenario.worker.reply = plain
    adapters = [scenario.worker, scenario.reviewer]
    if backup:
        scenario.backup = _Adapter("worker", plain)
        scenario.backup.route = replace(scenario.backup.route, model="backup-model",
                                        provider_id="resolved.other-worker")
        scenario.resolver.executors["model-route:backup"] = scenario.backup
        adapters.append(scenario.backup)
        if create:
            _create_route_bound_capsule(scenario.fabric, capsule_id="backup", capsule_kind="worker",
                                        model_route_ref="model-route:backup")
    for adapter in adapters:
        adapter.native_tool_owner = False
        adapter.host_only_exchange = host_only
        adapter.context_tokens = 32768

    def review(document):
        return json.dumps({"schema_version": 2, "plan_sha256": document["plan_sha256"], "verdict": "approved",
                           "summary": "Verified saved outputs",
                           "evidence_sha256": list(dict.fromkeys(
                               row["artifact_sha256"] for row in document["dependencies"])),
                           "blocking_findings": [], "suggested_tasks": []})
    scenario.reviewer.reply = review
    scenario.resolver.configured_model_routes = lambda: [
        {"route_ref": ref, "provider_id": executor.route.provider_id, "model": executor.route.model,
         "privacy": executor.route.privacy, "context_tokens": executor.context_tokens,
         "supported_roles": ["worker", "reviewer"]} for ref, executor in scenario.resolver.executors.items()]
    scenario.resolver.route_statuses = lambda: [
        {"route_ref": ref, "published": True, "available_capacity": 2, "active_health": None}
        for ref in scenario.resolver.executors]
    return scenario


def _job_seam(root, fake, setter, host_only=True):
    """AR's real worker step for workflow step `wa` (run_worker, AR's real job runner, the real sandbox) on a
    stand-in route whose CLI is the stand-in script as a real child. Returns run(request, prompt) and what each job
    was given. Call it before _own_tools: it keeps AR's own run_worker."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    root = Path(root)
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row = SimpleNamespace(root=root / "state"), {"id": "codex"}
    cli.adapter = _adapter(fake)
    cli.adapter.host_only_exchange = host_only
    cli.run_job = lambda run_job, *, cancellation=None: run_job(cli.adapter, cancellation)
    seen, real, run_worker = [], cli_job_runner.run_cli_job, fab.run_worker

    def spy(adapter, **values):
        seen.append({"prompt": values["prompt"], "files": dict(values["tmp_files"]), "copy": Path(values["copy"])})
        return real(adapter, **values)
    setter(cli_job_runner, "run_cli_job", spy)
    setter(fab, "_project_source", lambda authority, experiment_id: (root / "project", "git"))
    setter(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    setter(fab, "_job_settings", lambda cli: JobSettings(limits=JobLimits(no_progress_seconds=60.0)))
    setter(fab, "capture", lambda fabric, **values: {"included": [
        {"path": name, "change": "modified"} for _, name in fab._changed_names(values["records"])], "outside": []})
    setter(fab, "_result", lambda cli, request, content, started_ns, outcome, events: SimpleNamespace(
        content=content, outcome=outcome))
    # Where this workflow's step keeps its job record, and which copy it is under.
    setter(fab, "jobs_root_of", lambda fabric: root / "state" / "cli-jobs")
    setter(fab, "step_experiment", lambda fabric, spec, context, by_id: (
        "exp-1" if spec["workload_id"] == "wa" else None))

    def run(request, prompt):
        # Source339a (b): the task's grant, read again before the copy and before the capture, is active.
        fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
            assignment_context=lambda capsule_id, original: {"state": "active", "options": {
                "experiment_id": "exp-1", "editable_paths": ["app.py"]}}))
        return run_worker(fabric, executor=cli, capsule_id="workflow-wa",
                          spec={"workload_id": "wa"}, request=request, prompt=prompt,
                          workspace_task={"options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}},
                          workflow_context={"original_request": {"origin": "stand-in"}})
    return run, seen


def _own_tools(scenario, wa, setter):
    """Step wa runs as an own-tools job through the fabric's own seam, as a CLI worker with its own tools does: the
    fabric is told "own" for that step, so it hands the harness its own-tools call and says the call is one
    (execute_borrowed_role), and the harness's own failure path writes the record. The job itself is `wa(request)`;
    its answer is then the route's plain one. Returns the request ids of the calls that reached the job path."""
    calls, real_step = [], fab.own_tools_step

    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False, **more):  # way2-2: author_job; the fabric also passes report/exact
        if spec["workload_id"] == "wa":
            return "own", executor
        return real_step(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                         workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job, **more)

    def run_worker(fabric, *, executor, capsule_id, spec, request, prompt, workspace_task, workflow_context,
                   cancellation=None, on_stream_event=None, job_context=None, **_more):  # Road line 4: the step's context.
        assert spec["workload_id"] == "wa"
        calls.append(request.request_id)
        wa(request)
        return executor.execute(request, cancellation=cancellation, on_stream_event=on_stream_event)

    def run_read_only_step(fabric, cli, capsule, request, server_factory, cancellation, **_more):
        calls.append(request.request_id)
        wa(request)
        return cli.execute(request, cancellation=cancellation)
    setter(fab, "own_tools_step", own_tools_step)
    setter(fab, "run_worker", run_worker)
    setter(fab, "run_read_only_step", run_read_only_step)
    return calls


def _in_reply(scenario, wa):
    """Step wa is an ordinary model call (no own-tools job): `wa(request)` runs inside the route's reply."""
    calls = []

    def worker(document):
        name = document["assignment"]["workload_id"]
        if name == "wa":
            request = scenario.worker.requests[-1]  # One worker at a time (max_workers 1): this call's request.
            calls.append(request.request_id)
            wa(request)
        return json.dumps({"worker": name, "ok": True})
    scenario.worker.reply = worker
    return calls


def _policy():
    return {"max_workers": 1, "failure_recovery": {"retry_once": True, "fallback_capsules": {},
                                                   "minimum_context_tokens": 16384, "privacy": "local_only"}}


def _create(scenario):
    scenario.controller.create(
        workflow_id=WORKFLOW, owner_capsule_id="rocko", workloads=scenario.workloads, policy=_policy(),
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})


def _call_events(scenario, operation_id, attempt=1):
    """What the harness holds for step wa's model call of that attempt."""
    from agent_rocko.model_harness_runtime import operation_stream_id
    capsule = next(row for row in scenario.fabric.agent_graph.snapshot().capsules if row.capsule_id == "workflow-wa")
    return list(scenario.fabric.harness.runtime.store.read_correlation(
        operation_stream_id(capsule.session, operation_id), f"recursive-model/wa/{attempt}"))


def _failed_record(scenario, operation_id, attempt=1):
    failed, = [event.payload for event in _call_events(scenario, operation_id, attempt)
               if event.event_type == "recursive.model.failed"]
    return failed


# --- Decision A, in one process: the own-tools fact decides, not the route ----------------------------------------------

def _failing_workflow(tmp_path, monkeypatch, *, own, code, times=1):
    """A real workflow on a worker route that is not host-only. Step wa fails `times` times with `code`: inside an
    own-tools job (own) or as an ordinary model call."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=True, host_only=False)
    BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    failed = []

    def wa(request):
        if len(failed) < times:
            failed.append(1)
            raise (fab.OwnToolsError if own else ModelProviderError)(code, "a test failure")
    calls = _own_tools(scenario, wa, monkeypatch.setattr) if own else _in_reply(scenario, wa)
    lines, log = [], scenario.fabric.operation_log  # The fabric's own log, listened to.
    emit = log.emit
    monkeypatch.setattr(log, "emit", lambda **line: lines.append(line) or emit(**line))
    _create(scenario)
    result = scenario.controller.run(workflow_id=WORKFLOW, run_id="test-run")
    return SimpleNamespace(scenario=scenario, result=result, calls=calls, lines=lines)


def test_an_own_tools_job_s_failure_is_run_again_on_a_route_that_is_not_host_only(tmp_path, monkeypatch):
    done = _failing_workflow(tmp_path, monkeypatch, own=True, code="transport_error")
    result = done.result
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 2 and len(done.calls) == 2
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["workload_id"], decision["code"], decision["action"]) == ("wa", "transport_error", "retry")
    failed = _failed_record(done.scenario, result["rounds"][0]["operation_id"])
    # The record's own facts: the route's exchange is not host-only, and the call was an own-tools job.
    assert failed["own_tools_job"] is True and failed["exchange_host_only"] is False
    assert failed["host_tools_only"] is True and failed["error_code"] == "transport_error"
    assert done.scenario.worker.host_only_exchange is False, "the route's own flag is untouched"


def test_the_same_failure_outside_an_own_tools_job_is_still_refused_on_that_route(tmp_path, monkeypatch):
    done = _failing_workflow(tmp_path, monkeypatch, own=False, code="transport_error")
    result = done.result
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa")
    assert len(result["rounds"]) == 1 and len(done.calls) == 1
    failed = _failed_record(done.scenario, result["rounds"][0]["operation_id"])
    assert "own_tools_job" not in failed and failed["exchange_host_only"] is False
    refused, = [line["details"]["reason"] for line in done.lines
                if line["event_type"] == "workflow.recovery.not_attempted"]
    assert refused == "failure_has_no_host_only_exchange_receipt"


def test_a_stop_code_still_stops_an_own_tools_job_on_every_route(tmp_path, monkeypatch):
    done = _failing_workflow(tmp_path, monkeypatch, own=True, code="cli_job_project_changed")
    result = done.result
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa")
    assert len(result["rounds"]) == 1 and len(done.calls) == 1, "nothing was run again"
    assert _failed_record(done.scenario, result["rounds"][0]["operation_id"])["own_tools_job"] is True


def test_an_own_tools_job_that_keeps_failing_ends_on_the_ordinary_budget(tmp_path, monkeypatch):
    """One retry on the same route, no other route connected: the second failure stands. No loop."""
    done = _failing_workflow(tmp_path, monkeypatch, own=True, code="transport_error", times=5)
    assert done.result["status"] == "blocked" and len(done.result["rounds"]) == 2 and len(done.calls) == 2


# --- The AR process of the kill tests ------------------------------------------------------------------------------------

CASES = {"job": {"host_only": True}, "job_other_route": {"host_only": False},
         "job_backup": {"host_only": False, "backup": True}, "other": {}}


def child_main(tmp, root, fake, case):
    """The AR process of the kill tests: the real workflow under the runtime's own dispatcher. It never returns:
    the test ends it with SIGKILL."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp, create=True, **CASES[case])
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)

    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _job_seam(root, fake, setter, host_only=CASES[case].get("host_only", True))
    scenario.controller._job_steps = lambda config: [("wa", "exp-1")]

    def other(request):  # A step that is no own-tools job: its model call is still out when AR dies.
        (Path(tmp) / "in-call").write_text(request.request_id)
        time.sleep(3600)
    if case == "other":
        _in_reply(scenario, other)
    else:
        _own_tools(scenario, lambda request: run(request, "thinks"), setter)
    _create(scenario)
    runtime.start()
    runtime.submit(WORKFLOW, "run-one")
    (Path(tmp) / "submitted").write_text("1")
    time.sleep(3600)


def _kill_ar_mid_step(tmp_path, stand_in, case, working):
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_restart_reruns_step import child_main; child_main(*sys.argv[1:])"
            % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(stand_in.root), str(stand_in.fake), case],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def check():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            return working()
        found = _until(check, 120, "the step to be in the middle of its work")
        os.kill(ar.pid, signal.SIGKILL)  # AR dies. No clean-up of its own runs.
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "the job to die with its AR process")
    return found


def _start_again(tmp_path, stand_in, monkeypatch, wa, case):
    """A new AR start over the same stores: the scenario opened again, the runtime's own dispatcher started. Nothing
    is submitted and nothing is run by hand."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp_path, create=False, **CASES[case])
    lines = []
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1,
                                     operation_log=SimpleNamespace(emit=lambda **line: lines.append(line)))
    run, seen = _job_seam(stand_in.root, stand_in.fake, monkeypatch.setattr,
                          host_only=CASES[case].get("host_only", True))
    monkeypatch.setattr(scenario.controller, "_job_steps", lambda config: [("wa", "exp-1")])
    wire = _in_reply if case == "other" else lambda scenario, call: _own_tools(scenario, call, monkeypatch.setattr)
    calls = wire(scenario, lambda request: wa(run, request))
    before = {view.receipt.lease_id: view.receipt.request for view in scenario.broker.active_leases()}
    runtime.start()
    try:
        _until(lambda: scenario.controller.read(WORKFLOW)["status"] in ("accepted", "blocked", "cancelled"), 240,
               "the workflow to end by itself")
        result = scenario.controller.read(WORKFLOW)
        _until(lambda: runtime.completion_notice(WORKFLOW) is not None, 30, "the completion notice")
        notice = json.loads(runtime.completion_notice(WORKFLOW).content)
    finally:
        runtime.stop(timeout_seconds=30)
    return SimpleNamespace(scenario=scenario, result=result, notice=notice, seen=seen, calls=calls, lines=lines,
                           leases_before=before)


def _job_is_working(stand_in):
    """The run's row once the stand-in CLI is in the middle of its job: its stand-in login is in the job's folder and
    its edit is in the job's copy."""
    area = stand_in.root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-wa")
    if not (area / "state.json").exists():
        return None
    rows = json.loads((area / "state.json").read_text())["runs"]
    if not rows or not (Path(rows[0]["job_root"]) / "home" / ".codex" / "stand-in.json").exists():
        return None
    return rows[0] if (Path(rows[0]["copy"]) / "app.py").read_text() == "print('two')\n" else None


def _rows(stand_in):
    return json.loads((stand_in.root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-wa")
                       / "state.json").read_text())["runs"]


def _dead_coordinator_lease_released(again):
    dead = [lease_id for lease_id, request in again.leases_before.items()
            if request.workload_id == "workflow-coordinator"]
    assert len(dead) == 1 and again.scenario.broker.lease_view(dead[0]).status == "released"
    assert again.scenario.broker.lease_view(dead[0]).terminal_reason == "runtime_coordinator_recovery"


STOPPED_BY_RESTART = ("The worker job on codex for step wa stopped: AR restarted while it was running. Kept: its "
                      "changes so far are kept as a patch (1 file changed).")


@SANDBOX
@pytest.mark.parametrize("case", ["job", "job_other_route"], ids=["host_only_route", "codex_or_grok_like_route"])
def test_real_child_a_step_whose_job_a_restart_ended_runs_again_by_itself_from_the_kept_patch(
        tmp_path, stand_in, monkeypatch, case):
    host_only = CASES[case]["host_only"]
    row = _kill_ar_mid_step(tmp_path, stand_in, case, lambda: _job_is_working(stand_in))
    assert row["ended"] is False and row["request_id"].startswith("recursive/")
    assert row["host_only_exchange"] is host_only and row["own_tools_job"] is True
    assert len(_markers(stand_in.root)) == 1, "the dead AR left its run with no end and its marker"

    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"), case)
    result = again.result
    # One workflow, finished by itself: nobody submitted or ran anything after the start.
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 2 and again.calls and len(again.calls) == 1
    assert again.calls[0] != row["request_id"], "the rerun is a new attempt of the same step"
    # Round 1: the step failed with the restart's own code, and the ordinary recovery chose the same route again.
    operation_id = result["rounds"][0]["operation_id"]
    first = {item["workload_id"]: item for item in again.scenario.controller._saved(
        operation_id)["operation"]["workloads"]}
    assert (first["wa"]["state"], first["wa"]["failure_reason"]) == ("failed", "executor_error:cli_job_interrupted")
    failed = _failed_record(again.scenario, operation_id)
    assert failed["recorded_after_restart"] is True and failed["own_tools_job"] is True
    assert failed["exchange_host_only"] is host_only, "the route's own flag, as the row saved it"
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["workload_id"], decision["code"], decision["action"]) == ("wa", "cli_job_interrupted", "retry")
    assert decision["from_capsule_id"] == decision["to_capsule_id"] == "workflow-wa"
    # AR's record: the interrupted run closed with its work kept, the next run started from it and was told why.
    old, new = _rows(stand_in)
    assert (old["code"], old["stopped_by"], old["patch_files"], old["request_id"]) == (
        "cli_job_interrupted", "ar_restarted", 1, row["request_id"])
    assert new["ok"] is True and new["request_id"] == again.calls[0] and _markers(stand_in.root) == []
    given, = again.seen
    assert "Earlier work on this change is in the folder already" in given["prompt"]
    assert "The previous session stopped early (AR restarted)" in given["prompt"]
    assert given["copy"] != Path(old["copy"]) and (given["copy"] / "app.py").read_text() == "print('two')\n"
    # The lead's notice of the one finished workflow says what happened on the way.
    assert again.notice["completion"]["status"] == "accepted" and again.notice["completion"]["workflow_id"] == WORKFLOW
    stop, = again.notice["job_report"]["stops"]
    assert stop["line"] == STOPPED_BY_RESTART
    assert "restart" not in again.notice["job_report"], "the workflow was not stopped by the restart"
    # Nothing of the dead AR holds capacity: its coordinator lease was released when the workflow was taken up.
    assert result["resource_status"] == "clear"
    _dead_coordinator_lease_released(again)
    assert again.scenario.broker.snapshot()["active_count"] == 0
    assert len([line for line in again.lines if line["event_type"] == "orchestrator.workflow.first_scan"]) == 1


@SANDBOX
def test_real_child_after_a_restart_the_same_route_runs_once_more_and_then_a_backup_takes_the_step(
        tmp_path, stand_in, monkeypatch):
    """A route that is not host-only, with a second route connected. Killed mid-job: the restart's code is a retry
    code, so the same route runs the step once more. That job really stops (the stand-in CLI loops and AR's watch
    ends it): not a retry code, and the one retry is spent, so a backup takes the step. Every job is a real child."""
    row = _kill_ar_mid_step(tmp_path, stand_in, "job_backup", lambda: _job_is_working(stand_in))
    tries = []

    def wa(run, request):
        tries.append(request.request_id)
        if len(tries) == 1:
            run(request, "loops")
    again = _start_again(tmp_path, stand_in, monkeypatch, wa, "job_backup")
    result = again.result
    assert result["status"] == "accepted", result["reason"]
    assert len(result["rounds"]) == 3 and len(tries) == 2 and len(again.seen) == 1
    first, = result["rounds"][1]["recovery"]["decisions"]
    assert (first["workload_id"], first["code"], first["action"]) == ("wa", "cli_job_interrupted", "retry")
    assert "to_route_ref" not in first and first["to_capsule_id"] == "workflow-wa"
    second, = result["rounds"][2]["recovery"]["decisions"]
    assert (second["workload_id"], second["code"], second["action"], second["to_route_ref"]) == (
        "wa", "job_looping", "fallback", "model-route:backup")
    # Both failures were own-tools jobs on a route that is not host-only: each record says so.
    for index, code in ((0, "cli_job_interrupted"), (1, "job_looping")):
        failed = _failed_record(again.scenario, result["rounds"][index]["operation_id"])
        assert (failed["error_code"], failed["own_tools_job"], failed["exchange_host_only"]) == (code, True, False)
    assert len(again.scenario.backup.requests) == 1, "the backup route answered the step"
    old, looped = _rows(stand_in)
    assert (old["code"], old["request_id"]) == ("cli_job_interrupted", row["request_id"])
    assert (looped["code"], looped["stopped_by"], looped["request_id"]) == ("job_looping", "looping", tries[0])
    assert [stop["code"] for stop in again.notice["job_report"]["stops"]] == ["cli_job_interrupted", "job_looping"]
    _dead_coordinator_lease_released(again)


@SANDBOX
def test_real_child_any_other_step_caught_by_a_restart_stops_the_workflow_and_says_ar_restarted(
        tmp_path, stand_in, monkeypatch):
    request_id = _kill_ar_mid_step(tmp_path, stand_in, "other", lambda: (
        (tmp_path / "in-call").read_text() if (tmp_path / "in-call").exists() else None))
    started = time.time_ns()
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: pytest.fail("the step ran again"),
                         "other")
    result = again.result
    assert (result["status"], result["reason"]) == ("blocked", "ar_restarted")
    assert len(result["rounds"]) == 1 and again.calls == [], "nothing was run again: the step's result is unknown"
    operation_id = result["rounds"][0]["operation_id"]
    state = {item["workload_id"]: item["state"] for item in again.scenario.controller._saved(
        operation_id)["operation"]["workloads"]}
    assert state["wa"] == "running", "the step keeps its own record; the workflow says why it stopped"
    assert request_id.startswith("recursive/")
    kinds = [event.event_type for event in _call_events(again.scenario, operation_id)]
    assert "recursive.model.started" in kinds and "recursive.model.failed" not in kinds, "no end record was written"
    # The lead's notice: AR restarted, when, and which step was running.
    assert (again.notice["completion"]["status"], again.notice["completion"]["reason"]) == ("blocked", "ar_restarted")
    restart = again.notice["job_report"]["restart"]
    assert restart["steps"] == [{"workload_id": "wa", "role": "worker", "host_test": False}]
    assert started // 1_000_000 <= restart["restarted_at_ms"] <= time.time_ns() // 1_000_000
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(restart["restarted_at_ms"] // 1000))
    assert restart["line"] == (f"AR restarted at {when} while step wa (a worker) was running. Its result is unknown, "
                               "so the workflow stopped here. This is not a failure of the work.")
    assert again.notice["job_report"]["stops"] == [] and again.notice["job_report"]["stop_count"] == 0
    assert again.scenario.controller.job_report(WORKFLOW) == again.notice["job_report"]
    # The dead AR's coordinator lease is released here too.
    _dead_coordinator_lease_released(again)
