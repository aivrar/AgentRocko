"""Source327a (baby step 5), part 2: eight questions from the audit of step 5, each settled by a test.

Each test sets up the situation the audit described and looks at what AR does. Source328a fixed a, c, d, f, g and h:
their tests now hold the fixed behaviour and say what it was before. `REAL` in a test's first line means the defect
is still there (b: waits for a decision; e: no production path asks the signal directly, the test is the alarm).

Stand-in jobs, stand-in routes and stand-in login files only (files the tests write themselves).
"""
from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import cli_job_sandbox
from agent_rocko.cli_job_sandbox import LOGIN_FILES, _stat_key, login_back
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _area, _fake_job, _fresh_lock_proof, _runs, _seam, project_area)
from .test_job_vouched_limit import S, SANDBOX, _end, _series
from .test_restart_reruns_step import _answering, _left_running
from .test_stop_report_after_jobs_end import _begin, _end as _end_run, _rows_workflow


# --- a. A later workflow with the same step name -------------------------------------------------------------------------

@POSIX
def test_a_a_later_workflow_s_step_of_the_same_name_starts_from_the_project_as_it_is(project_area, monkeypatch):
    """FIXED (Source328a). The step's record is kept per project copy and step name. Each run now says which
    workflow it is of, and a later workflow's step of the same name, in the same copy, starts from the project as
    it is. Before: it was given the earlier workflow's stopped work and told it was "earlier work on this change"."""
    seen, workflow = [], ["workflow-one"]
    real = fab._worker_job
    monkeypatch.setattr(fab, "_worker_job", lambda fabric, **values: real(
        fabric, **{**values, "workflow_context": {**values["workflow_context"], "workflow_id": workflow[0]}}))
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="nothing_new", edit="print('two')\n", seen=seen))
    with pytest.raises(fab.OwnToolsError):
        run(prompt="Workflow one's assignment.")
    first, = _runs(project_area)
    assert first["workflow"] == "workflow-one" and first["patch_files"] == 1
    workflow[0] = "workflow-two"
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="nothing_new", edit="print('three')\n", seen=seen))
    with pytest.raises(fab.OwnToolsError):
        run(prompt="A later workflow's assignment, another task.")
    later = seen[1]
    assert later["app"] == "print('one')\n", "the later workflow's job found the project as it is"
    assert "Earlier work on this change is in the folder already" not in later["prompt"]
    assert "ar-handoff.txt" not in later["files"] and later["copy"] != seen[0]["copy"]
    assert Path(first["patch"]).exists(), "the earlier workflow's kept patch stays where it is"
    # The later workflow's own next try carries on from its own stopped work, as before.
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run(prompt="A later workflow's assignment, another task.")
    assert seen[2]["app"] == "print('three')\n"
    assert "Earlier work on this change is in the folder already" in seen[2]["prompt"]
    assert [row["workflow"] for row in _runs(project_area)] == ["workflow-one", "workflow-two", "workflow-two"]


@POSIX
def test_a_a_run_saved_before_this_build_is_carried_on_from_as_before(project_area, monkeypatch):
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(
        ok=False, code="timeout", stopped_by="nothing_new", edit="print('two')\n", seen=seen))
    with pytest.raises(fab.OwnToolsError):
        run(prompt="An assignment.")
    area = _area(project_area)
    state = fab._read_state(area)
    del state["runs"][0]["workflow"]  # As a row of before Source328a: it says no workflow.
    fab._write_state(area, state)
    real = fab._worker_job
    monkeypatch.setattr(fab, "_worker_job", lambda fabric, **values: real(
        fabric, **{**values, "workflow_context": {**values["workflow_context"], "workflow_id": "any-workflow"}}))
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run(prompt="An assignment.")
    assert seen[1]["app"] == "print('two')\n"


@POSIX
def test_a_a_workflow_s_retry_after_another_workflow_s_job_carries_on_from_its_own_work(project_area, monkeypatch):
    """(Review R8) A's job, then B's, then A's retry: A carries on from its own kept patch, never from B's work and
    not from nothing. Before the fix the newest run was B's, so A started fresh and its kept work was not used."""
    seen, workflow = [], ["workflow-a"]
    real = fab._worker_job
    monkeypatch.setattr(fab, "_worker_job", lambda fabric, **values: real(
        fabric, **{**values, "workflow_context": {**values["workflow_context"], "workflow_id": workflow[0]}}))

    def job(prompt, **fake):
        run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen, **fake))
        return run(prompt=prompt)
    stopped = dict(ok=False, code="timeout", stopped_by="nothing_new")
    with pytest.raises(fab.OwnToolsError):
        job("A's assignment.", edit="print('from a')\n", **stopped)
    workflow[0] = "workflow-b"
    with pytest.raises(fab.OwnToolsError):
        job("B's assignment.", edit="print('from b')\n", **stopped)
    assert seen[1]["app"] == "print('one')\n"
    workflow[0] = "workflow-a"
    job("A's assignment.")  # A's retry, and it finishes.
    assert seen[2]["app"] == "print('from a')\n", "A's own kept work, not B's and not the bare project"
    assert "Earlier work on this change is in the folder already" in seen[2]["prompt"]
    workflow[0] = "workflow-b"
    job("B's assignment.")
    assert seen[3]["app"] == "print('from b')\n"
    # A repair round of A after its finished job: sw24 (B), a fresh copy of the project, never a kept one.
    workflow[0] = "workflow-a"
    job("A's assignment.")
    assert seen[4]["copy"] not in (seen[2]["copy"], seen[3]["copy"])
    assert "was taken into the project, so this folder holds it already" in seen[4]["prompt"]
    assert [row["workflow"][-1] for row in _runs(project_area)] == ["a", "b", "a", "b", "a"]


@POSIX
def test_a_a_run_of_before_this_build_behind_a_newer_run_is_not_carried_on_from(project_area, monkeypatch):
    seen, workflow = [], ["workflow-a"]
    real = fab._worker_job
    monkeypatch.setattr(fab, "_worker_job", lambda fabric, **values: real(
        fabric, **{**values, "workflow_context": {**values["workflow_context"], "workflow_id": workflow[0]}}))
    stopped = dict(ok=False, code="timeout", stopped_by="nothing_new")
    for edit in ("print('old')\n", "print('from a')\n"):
        run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen, edit=edit, **stopped))
        with pytest.raises(fab.OwnToolsError):
            run(prompt="An assignment.")
        if edit == "print('old')\n":
            area = _area(project_area)
            state = fab._read_state(area)
            del state["runs"][0]["workflow"]  # As a row of before Source328a.
            fab._write_state(area, state)
    workflow[0] = "workflow-b"
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    run(prompt="B's assignment.")
    assert seen[2]["app"] == "print('one')\n", "neither A's run nor the older one that says no workflow"


# --- b. A step whose lease's release cannot be proven ----------------------------------------------------------------------

def test_b_a_step_whose_old_process_s_hold_cannot_be_proven_gone_stays_running_until_its_lease_ends(tmp_path):
    """REAL, with a bound. While nothing proves the dead process let go of its capacity, the step stays running and
    the workflow "indeterminate", by design (Source319a). It does not stay so for ever: the lease has an end of its
    own, and once the broker shows it ended the step fails like any other and is run again."""
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    authority, broker, receipt = _left_running(tmp_path)
    resolver, order = _answering(authority, broker, receipt)

    def supervise(now_ns, run_id):
        return RecursiveOperationSupervisor(authority, broker, {"inspect": lambda context: None},
                                            clock_ns=lambda: now_ns, interrupted_resolver=resolver).run(run_id=run_id)
    for index in range(3):  # Asked again and again while the lease is alive: unknown each time, nothing written.
        result = supervise(receipt.admitted_at_ns + 1000 + index, f"before-{index}")
        assert result.status == "indeterminate" and result.snapshot.workloads[0].state == "running"
    assert [step[0] for step in order] == ["asked"] * 3
    # The lease's own end comes. The broker notices on its next call of any kind (every admission sweeps ended
    # leases); here that call is made by name.
    broker.recover_expired(now_ns=receipt.expires_at_ns + S)
    result = supervise(receipt.expires_at_ns + S, "after-the-lease-ended")
    assert result.snapshot.workloads[0].state == "failed", (result.status, order[3:])
    assert broker.lease_view(receipt.lease_id).status in ("expired", "released", "revoked")


# --- c. A delivery error while the delivery is "delivering" ----------------------------------------------------------------

def _held_service(looks=2):
    from agent_rocko.workflow_completion_delivery import WorkflowCompletionDelivery
    service, updates, logged = object.__new__(WorkflowCompletionDelivery), [], []
    service._lock, service._terminal_hints, service._damaged_records = threading.Lock(), {}, {}
    service._held, service.now = {}, [100.0]
    service._now = lambda: service.now[0]
    service.journal = SimpleNamespace(delivery=lambda workflow_id: {"state": "delivering", "revision": 3},
                                      update_delivery=lambda *values, **more: updates.append(values),
                                      validate_workflow=lambda config: {"limits": {"max_deferrals": looks}})
    service.runtime = SimpleNamespace(
        completion_notice=lambda workflow_id: SimpleNamespace(request_id="notice-1"),
        controller=SimpleNamespace(_journal=lambda workflow_id: SimpleNamespace(snapshot=lambda: {"config": {}})),
        operation_log=SimpleNamespace(emit=lambda **line: logged.append((line["event_type"], line["message"]))))
    return service, updates, logged


def test_c_a_delivery_that_fails_after_its_chat_turn_began_is_looked_at_again_while_ar_runs():
    """FIXED (Source328a). Its chat turn may already have run, so it is neither marked failed nor run again. It is
    held for the wait a deferred delivery gets, then the scan takes it up again and it is settled from the chat's
    own record. Before: it went on the list the scan skips until AR's next start."""
    service, updates, logged = _held_service(looks=2)
    service._fail_one("workflow-1", RuntimeError("the chat's record was busy"))
    assert updates == [], "its record is left as it is: still delivering"
    assert "workflow-1" not in service._terminal_hints
    assert service._held == {"workflow-1": (1, 102.0)}, "the scan passes it over for 2 seconds, not for good"
    assert logged == [("orchestrator.workflow.delivery_held", "A workflow's delivery stopped after its chat turn "
                       "began; it is looked at again from the chat's own record")]
    # It fails again at its next look: a longer wait. After as many looks as a delivery may be deferred, it waits
    # for the next start, as before.
    service._fail_one("workflow-1", RuntimeError("again"))
    assert service._held == {"workflow-1": (2, 104.0)}
    service._fail_one("workflow-1", RuntimeError("and again"))
    assert service._held == {} and "workflow-1" in service._terminal_hints and updates == []
    assert logged[-1][1].endswith("it waits for the next start")


def test_c_looks_that_did_nothing_between_failures_do_not_start_the_count_again():
    """(Review R3) deliver_one also returns without doing anything (busy, not due, owner not released, no notice).
    Before the fix every such return cleared the count, so failures between them were counted from one each time
    and the number of looks had no bound."""
    service, updates, logged = _held_service(looks=2)
    service._stop, service._deliveries = threading.Event(), {}
    service.wake = service._clear_scan_damage = lambda *values: None
    service._failure = lambda workflow_id, error: None
    script = iter([RuntimeError("one"), None, RuntimeError("two"), None, RuntimeError("three")])

    def deliver_one(workflow_id, **more):
        step = next(script)
        if step is not None:
            raise step
    service.deliver_one = deliver_one
    counts = []
    for _ in range(5):
        service._deliver("workflow-1")
        counts.append(service._held.get("workflow-1", (None,))[0])
    assert counts == [1, 1, 2, 2, None], "the third failure used up its looks"
    assert "workflow-1" in service._terminal_hints and updates == []
    # A delivery that is settled lets its count go.
    service._held["workflow-2"] = (1, 0.0)
    service.journal.delivery = lambda workflow_id: {"state": "delivered", "revision": 4}
    service.deliver_one = lambda workflow_id, **more: None
    service._deliver("workflow-2")
    assert "workflow-2" not in service._held


def test_c_the_held_delivery_is_settled_from_the_chat_s_record_and_its_turn_is_not_sent_again(tmp_path, monkeypatch):
    """A real delivery: the lead's turn runs and ends, then the delivery's own receipt cannot be written. The scan
    takes it up again when its wait is over and it ends delivered; the lead's model was called once."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from .test_orchestration_workflow import _Scenario
    from .test_orchestration_workflow_runtime import _clear
    from .test_workflow_completion_delivery import _completed_without_delivery
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    _completed_without_delivery(scenario, runtime)
    delivery, workflow_id = runtime.delivery, scenario.workflow_id
    update, now = delivery.journal.update_delivery, [1000.0]
    delivery._now = lambda: now[0]

    def fail_once(workflow, request_id, state, **more):
        if state == 'delivered':
            raise OSError('the delivery receipt could not be written')
        return update(workflow, request_id, state, **more)
    monkeypatch.setattr(delivery.journal, 'update_delivery', fail_once)
    delivery._deliver(workflow_id)  # The delivery thread's own body: the error is its to handle.
    assert delivery.journal.delivery(workflow_id)['state'] == 'delivering'
    assert len(scenario.bootstrap_worker.requests) == 1, "the lead's turn ran"
    # Before Source328a: the workflow was in _terminal_hints here, and no scan of this process took it up again.
    assert workflow_id not in delivery._terminal_hints and delivery._held[workflow_id][0] == 1
    monkeypatch.setattr(delivery.journal, 'update_delivery', update)

    def scanned():
        delivery._cursor = None
        while delivery._scan():
            pass
        with delivery._lock:
            return workflow_id in delivery._pending
    assert scanned() is False, "not before its wait is over"
    now[0] += 2.5
    assert scanned() is True, "then at the scan's own pace"
    delivery._deliver(workflow_id)
    assert delivery.journal.delivery(workflow_id)['state'] == 'delivered'
    assert len(scenario.bootstrap_worker.requests) == 1, "settled from the chat's record: no second turn"
    assert workflow_id not in delivery._held
    _clear(scenario.broker)


# --- d. The login copy-back's check, then replace ----------------------------------------------------------------------------

@POSIX
def test_d_a_login_refreshed_by_a_program_without_ar_s_lock_between_the_check_and_the_replace_is_kept(
        tmp_path, monkeypatch):
    """FIXED (Source328a). The copy-back checks that the real file is as it was at the job's start, copies the
    job's refreshed copy to a temporary, looks at the real file once more, and only then renames. A program that
    does not take AR's login lock and refreshes the real file in between keeps its refresh; the job's copy stays
    in its home. Before: that program's refresh was overwritten. Stand-in files only."""
    inside = LOGIN_FILES["codex"]
    real = tmp_path / "homes" / "auth-stand-in.json"
    home = tmp_path / "job-home"
    copy = home / inside
    real.parent.mkdir(parents=True)
    copy.parent.mkdir(parents=True)
    real.write_text("a stand-in login file, as it was when the job started")
    shutil.copyfile(real, copy)
    keys = (_stat_key(real), _stat_key(copy))
    copy.write_text("a stand-in login file, refreshed by the job (longer than before)")
    fsync = os.fsync

    def meanwhile(descriptor):  # Between AR's check and its rename: another program writes the real file.
        real.write_text("a stand-in login file, refreshed by another program just now")
        return fsync(descriptor)
    with monkeypatch.context() as during:
        during.setattr(cli_job_sandbox.os, "fsync", meanwhile)
        with pytest.raises(OSError, match="the real login changed while the job's copy was going back"):
            login_back(real, home, inside, *keys)
    assert real.read_text() == "a stand-in login file, refreshed by another program just now"
    assert copy.read_text() == "a stand-in login file, refreshed by the job (longer than before)", "kept, unopened"
    assert sorted(path.name for path in real.parent.iterdir()) == ["auth-stand-in.json"], "no temporary is left"
    # The next look finds the real file changed since the job began: it stays, for good.
    assert login_back(real, home, inside, *keys) == "conflict_kept_real"
    assert real.read_text() == "a stand-in login file, refreshed by another program just now"


@POSIX
def test_d_a_job_s_end_keeps_the_home_when_the_real_login_changed_under_the_copy_back(tmp_path, monkeypatch):
    """The job path's own word for it is "failed": the home stays (Source323a, A1) and is looked at again."""
    from agent_rocko.cli_job_sandbox import LOGIN_LIVE, JobSandbox
    provider = next(name for name, live in LOGIN_LIVE.items() if live is False)  # A CLI whose login is copied.
    real = tmp_path / "homes" / "auth-stand-in.json"
    real.parent.mkdir(parents=True)
    real.write_text("a stand-in login file, as it was when the job started")
    box = JobSandbox(provider=provider, copy=tmp_path, job_root=tmp_path / "job", login_file=real)
    if not box.available() or box.program_refusal() is not None:
        pytest.skip("no job sandbox here")
    box.prepare()
    copy = box.home / LOGIN_FILES[provider]
    copy.write_text("a stand-in login file, refreshed by the job (longer than before)")
    fsync = os.fsync

    def meanwhile(descriptor):
        real.write_text("a stand-in login file, refreshed by another program just now")
        return fsync(descriptor)
    with monkeypatch.context() as during:
        during.setattr(cli_job_sandbox.os, "fsync", meanwhile)
        with pytest.raises(OSError):
            box.finish_login()
    assert real.read_text() == "a stand-in login file, refreshed by another program just now"
    assert copy.exists()
    box.remove()


@POSIX
def test_d_a_copy_back_nothing_disturbs_goes_back_as_before(tmp_path):
    inside = LOGIN_FILES["codex"]
    real, home = tmp_path / "homes" / "auth-stand-in.json", tmp_path / "job-home"
    copy = home / inside
    real.parent.mkdir(parents=True)
    copy.parent.mkdir(parents=True)
    real.write_text("a stand-in login file, as it was when the job started")
    shutil.copyfile(real, copy)
    keys = (_stat_key(real), _stat_key(copy))
    copy.write_text("a stand-in login file, refreshed by the job (longer than before)")
    assert login_back(real, home, inside, *keys) == "copied_back"
    assert real.read_text() == "a stand-in login file, refreshed by the job (longer than before)"


# --- e. Another thread asking the caller's own signal during a move ------------------------------------------------------------

def test_e_the_request_s_own_signal_asked_directly_after_its_end_passed_keeps_that_end_for_good(tmp_path):
    """REAL in the signal, and no path to it found: the request's signal (nested_workflow) latches its end the
    moment it is asked past it, and a move written afterwards does not unlatch it. Source323a (A4) keeps the
    workflow's own signal from asking it while a move is being written. Every asker AR has goes through the
    workflow's own signal; this test asks the request's signal directly, which nothing in AR does."""
    scenario, runtime, journal, own_end = _series(tmp_path)
    config = journal.snapshot()["config"]
    shift = own_end - (time.time_ns() + int(0.3 * S))
    runtime.nested.clock = lambda: time.time_ns() + shift  # The end is 0.3 s away on the request's clock.
    signal = runtime.nested.cancellation(config, None)
    assert signal.is_set() is False
    time.sleep(0.5)  # The end passes while "a move is being written": nothing is in the record yet.
    assert signal.is_set() is True and signal.reason == "workflow_deadline"
    moved = journal.extend_for_job(3600, from_end_ns=own_end, end_of=_end)
    assert moved["job_extensions"] == 1 and runtime.nested.deadline(config) == own_end + 3600 * S
    assert signal.is_set() is True, "latched: the move that came after does not bring it back"


# --- f. Left folders at a job's start --------------------------------------------------------------------------------------------

def _left_rows(project_area, count, login=(), other_login=()):
    area = _area(project_area)
    rows = []
    for number in range(1, count + 1):
        job_root = area / f"run-{number}-aaaaaaaa"
        (job_root / "home").mkdir(parents=True)
        rows.append({"run": number, "provider": "grok" if number in other_login else "codex", "role": "worker",
                     "ok": False, "code": "timeout",
                     "stopped_by": "nothing_new", "patch": None, "ended": True, "started_at_ns": number,
                     "ended_at_ns": number, "operation": "edit", "job_root": str(job_root),
                     "marker": str(area.parent.parent / "running" / f"m-{number}.json"), "private_folder_left": True,
                     **({"login": "failed"} if number in login else {})})
    fab._write_state(area, {"copy": None, "runs": rows})
    return area


def _slow_removals(monkeypatch, seconds_each):
    """Each removal fails and takes `seconds_each` on the clock the cleanup reads. Returns the run folders tried."""
    tried, clock = [], [0.0]

    def rmtree(path, **more):
        clock[0] += seconds_each
        if Path(path).parent.name not in tried:
            tried.append(Path(path).parent.name)
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    monkeypatch.setattr(fab, "time", SimpleNamespace(monotonic=lambda: clock[0], time_ns=time.time_ns,
                                                     time=time.time, sleep=time.sleep))
    return tried


@POSIX
def test_f_the_cleanup_of_left_folders_at_a_job_s_start_is_bounded_and_the_rest_waits(project_area, monkeypatch):
    """FIXED (Source328a). A start of a step spends a bounded time on the private folders ended runs of it left;
    the rows it did not get to stay flagged and wait for the next start. Before: all of them, at every start,
    however long each try took (300 folders: 300 tries at each start)."""
    area = _left_rows(project_area, 300)
    tried = _slow_removals(monkeypatch, 1.0)  # Five folders a run: five seconds a run.
    fab._record_at_start(area)
    assert len(tried) == 2, "ten seconds: two runs, not three hundred"
    assert all(row["private_folder_left"] is True for row in fab._read_state(area)["runs"]), "the rest waits"
    # No fixed order: over many starts every run is tried, so runs that cannot be removed never hide the others.
    for _ in range(40):
        fab._record_at_start(area)
    assert len(tried) > 60


@POSIX
def test_f_a_home_kept_for_a_login_copy_is_looked_at_first(project_area, monkeypatch):
    """The step's next job copies the login right after this look, so a run whose refreshed login copy has not gone
    back is taken first (the newest first), whatever else is left."""
    area = _left_rows(project_area, 300, login=(7, 150))
    tried = _slow_removals(monkeypatch, 1.0)
    fab._record_at_start(area)
    assert tried == ["run-150-aaaaaaaa", "run-7-aaaaaaaa"]


@POSIX
def test_f_the_kept_home_of_the_login_this_job_copies_comes_before_newer_ones_of_other_logins(
        project_area, monkeypatch):
    """(Review R7) Newer kept homes of other logins must not use up the bound before the kept home of the login the
    starting job is about to copy. That one is looked at first, and always, whatever the bound."""
    area = _left_rows(project_area, 300, login=(7, 150, 200), other_login=(150, 200))
    tried = _slow_removals(monkeypatch, 6.0)  # One run takes more than the whole bound.
    fab._record_at_start(area, None, "codex")
    assert tried == ["run-7-aaaaaaaa"]
    del tried[:]
    fab._remove_left_folders(area, fab._read_state(area), seconds=0, provider="codex")
    assert tried == ["run-7-aaaaaaaa"], "always, even with no time at all; the rest waits"
    del tried[:]
    fab._record_at_start(area, None, "grok")
    assert tried == ["run-200-aaaaaaaa"]


@POSIX
def test_f_a_worker_s_start_says_which_login_it_is_about_to_copy(project_area, monkeypatch):
    asked, real = [], fab._record_at_start
    monkeypatch.setattr(fab, "_record_at_start",
                        lambda area, log=None, provider=None: asked.append(provider) or real(area, log, provider))
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    run(prompt="An assignment.")
    assert asked == [_runs(project_area)[0]["provider"]] and asked[0]


@POSIX
def test_f_folders_that_can_be_removed_all_go_at_one_start_as_before(project_area, monkeypatch):
    area = _left_rows(project_area, 40)
    monkeypatch.setattr(fab, "_fresh_lock_proof", lambda *values, **more: None, raising=False)
    fab._record_at_start(area)
    rows = fab._read_state(area)["runs"]
    assert not any(row["private_folder_left"] for row in rows)
    assert not any((Path(row["job_root"]) / "home").exists() for row in rows)


@POSIX
def test_f_ar_s_own_start_has_no_bound_as_before(project_area, monkeypatch):
    area = _left_rows(project_area, 30)
    tried = _slow_removals(monkeypatch, 1.0)
    state = fab._read_state(area)
    still = fab._remove_left_folders(area, state)
    assert len(tried) == 30 and len(still) == 30


# --- g. An "unavailable" report saved first ----------------------------------------------------------------------------------------

def test_g_a_report_saved_as_unavailable_gives_way_to_a_later_look_that_works(tmp_path, monkeypatch):
    """FIXED (Source328a). The line "not available" is saved by the last look when it fails. When that completion
    is tried again and the look works, the report itself is saved and is what a read gives. Before: the first saved
    one stood, and the report stayed "not available" although it could now be read."""
    seen = fab.jobs_seen

    def busy(*values, **more):
        raise OSError("the record was busy")
    monkeypatch.setattr(fab, "jobs_seen", busy)
    made = _rows_workflow(tmp_path, monkeypatch, lambda root: _end_run(_begin(root, "edit", "run-1")))
    controller, workflow_id = made.workflow.controller, made.workflow.workflow_id
    assert controller.job_report(workflow_id) is None, "the look at the finish failed and saved nothing"
    made.runtime._complete(made.journal)  # The last look fails too: the one line is saved in the report's place.
    assert "unavailable" in controller.job_report(workflow_id)
    controller._save_job_report(made.journal.snapshot(), settled=True)  # It fails again: the line is saved once.
    assert len(controller.delivery_journal._events("jobreport", workflow_id)) == 1
    monkeypatch.setattr(fab, "jobs_seen", seen)
    controller._save_job_report(made.journal.snapshot(), settled=True)  # The completion, tried again: it works now.
    report = controller.job_report(workflow_id)
    assert "unavailable" not in report and report["stop_count"] == 1 and len(report["stops"]) == 1
    assert report["stops"][0]["workload_id"] == "edit"
    # The report that was saved stands, as any first saved report does.
    controller._save_job_report(made.journal.snapshot(), settled=True)
    assert controller.job_report(workflow_id) == report
    assert len(controller.delivery_journal._events("jobreport", workflow_id)) == 2


# --- h. A kill between the patch's move and the names' move ---------------------------------------------------------------------

@SANDBOX
def test_h_a_kill_between_the_moves_never_leaves_a_patch_beside_another_reading_s_names(project_area, monkeypatch):
    """FIXED (Source328a). The names say which patch they are of and go in around the patch: wherever a kill
    falls, the patch that is there has its own names. Before: a kill between the two moves left the new patch
    beside the earlier reading's names. (More cases: test_patch_and_names_as_one.)"""
    from agent_rocko.cli_job_runner import make_job_copy, read_job_copy_record, recover_interrupted_job
    copy = make_job_copy(project_area / "project", project_area / "copy")
    base = read_job_copy_record(copy)["base"]
    job_root = project_area / "state" / "run-1-aaaaaaaa"
    (copy / "app.py").write_text("print('two')\n")
    first = recover_interrupted_job(provider="codex", copy=copy, job_root=job_root, base=base,
                                    work_root=project_area / "state" / "recover-a")
    assert first["patch_bytes"] > 0 and fab._changed_names(job_root / "records") == [("M", "app.py")]
    (copy / "other.py").write_text("x = 1\n")  # The copy changes before the second reading (a live job's would).
    replace, moves = os.replace, []

    def killed(source, target):
        moves.append(Path(target).name)
        if Path(target).name == "diff.names":
            raise KeyboardInterrupt("AR is killed here")
        return replace(source, target)
    monkeypatch.setattr(cli_job_runner.os, "replace", killed)
    with pytest.raises(KeyboardInterrupt):
        recover_interrupted_job(provider="codex", copy=copy, job_root=job_root, base=base,
                                work_root=project_area / "state" / "recover-b")
    monkeypatch.setattr(cli_job_runner.os, "replace", replace)
    assert moves == ["diff.names.next", "diff.patch", "diff.names"]
    patch = (job_root / "records" / "diff.patch").read_bytes()
    assert b"other.py" in patch, "the new patch is in place"
    assert sorted(fab._changed_names(job_root / "records")) == [("A", "other.py"), ("M", "app.py")], (
        "with its own names")
