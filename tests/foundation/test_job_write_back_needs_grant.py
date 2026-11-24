"""Source339a (b): an own-tools job's work goes into the project only while its step may still write there.

Before the job's copy is made, and again just before AR takes the job's changes into the project (right after AR has
read what the job changed), the step looks at two things in this order: has the person pressed Stop, and is the
step's permission to change the project still active.
- A Stop before the start: the step is cancelled (ModelExecutionCancelled), with no copy, no job and no run row.
- A permission that is gone before the start (revoked, expired, refused when read again, not readable, not this
  copy's, or no way to read it at all): no copy, no job, and the step stops with the code cli_job_grant_gone.
- After the CLI has exited, the same two looks. A refusal closes the run row, keeps the job's patch, writes one log row
  and stops the step (code "cancelled" for a Stop, cli_job_grant_gone for a permission). The capture never begins and
  its "capture began" note is never written. The job report says the Stop's cause in the cause's own words, or the
  permission in its own words, and that the patch is kept.
- An active permission still captures. No other route is tried for either code (they are in the stop table).

What is real and what is a stand-in:
- Real in every test: AR's worker step (run_worker: its area, run record, copies, markers, the refusal's code and
  log row, the job report's words and the lead's list of stopped jobs), the stop table (next_step, failure_action)
  and the failure receipt (capture_provider_failure).
- Stand-ins in the plain tests: the CLI job (a function that writes a patch and its names list, as
  test_job_stop_keeps_work's _fake_job does), the permission reader (answers each test chooses), the operation log
  (rows held in a list), and the capture (a spy that notes it was called: AR's copy-back into the experiment tree is
  not under test here). These tests build their own fabric, permission and workflow context; test_job_stop_keeps_work's
  _seam gives only the route and the job wiring.
- Stand-ins in the SANDBOX test: the permission reader and the capture spy as above. The CLI is that file's stand-in
  script, run as a real child in the real job sandbox through AR's real job runner and AR's real diff step. The Stop
  is a real signal object (an Event that says who pressed it).
- The workflow test: a real durable workflow (journal, controller, supervisor, lease broker, AR's recovery planner) on
  stand-in routes. Step wa's own-tools job is a function that raises the error a job ends with; run_worker itself does
  not run there (that is test_died_job_retries_same_route's seam).
No test opens or reads a login file: the stand-in CLI writes its own stand-in file in the job's private home.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import model_call_watch
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.mediated_tool_contracts import MediatedToolPermissionDenied
from agent_rocko.model_failure_steps import next_step
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.provider_failure_receipts import capture_provider_failure, restore_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from .test_died_job_retries_same_route import _dies, _workflow
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    POSIX, _area, _fake_job, _fresh_lock_proof, _markers, _runs, _seam, _until, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_killed_job_reads_as_killed import app_log  # noqa: F401  (the fixture is used by name)
from .test_restart_reruns_step import WORKFLOW, _failed_record

ORIGINAL = {"origin": "stand-in"}  # The workflow's original request, as the step passes it to the permission reader.
ACTIVE = {"state": "active", "options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}}
WORDS = {"revoked": "the task's permission to change the project was revoked",
         "expired": "the task's permission to change the project has expired"}
PRIVATE = "Project execution grant revoked: private words"
# What a permission reader can answer or raise that is not "active", the reason the row gives for it, and how many
# times it is read. The first is the Full auto reader's own refusal (a RuntimeError, not a ValueError): it must close
# the run like the others do. An error is read again (GRANT_READS times in all, auditor N1); an answer never is.
UNCONFIRMED = [
    pytest.param(MediatedToolPermissionDenied(PRIVATE), "refused", 1, id="full_auto_refused"),
    pytest.param(KeyError("missing"), "unconfirmed_KeyError", fab.GRANT_READS, id="KeyError"),
    pytest.param(OSError("store gone"), "unconfirmed_OSError", fab.GRANT_READS, id="OSError"),
    pytest.param(ValueError("bad row"), "unconfirmed_ValueError", fab.GRANT_READS, id="ValueError"),
    pytest.param(None, "not_assigned", 1, id="copy_no_longer_assigned"),
    pytest.param({**ACTIVE, "state": "pending"}, "not_active", 1, id="not_active"),
]
# The refusal row's message, by stage (auditor N2): before the start no job ran.
MESSAGES = {"before_start": "An own-tools job was not started",
            "before_capture": "An own-tools job's work was not taken into the project"}


class _Log:
    """AR's operation log, as record_step reaches it: the rows written, nothing on disk."""

    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)
        return row

    def refused(self):
        return [row for row in self.rows if row["event_type"] == "cli_job.write_back_refused"]


@pytest.fixture
def log(monkeypatch):
    stand_in_log = _Log()
    monkeypatch.setattr(model_call_watch, "_log", stand_in_log)
    return stand_in_log


class _Stop(threading.Event):
    """A Stop signal that says who pressed it, as AR's cancellation signals do (cancellation_cause reads `reason`).
    With no cause it says only that it was cancelled."""

    def __init__(self, cause=None):
        super().__init__()
        self.reason = cause


def _grants(*answers):
    """A permission reader that gives each answer in turn (the last one again after that); an exception is raised."""
    seen = []

    def read(capsule_id, original):
        answer = answers[min(len(seen), len(answers) - 1)]
        seen.append((capsule_id, original))
        if isinstance(answer, BaseException):
            raise answer
        return answer
    read.seen = seen
    return read


def _spy(setter, taken):
    """fab.capture in place of AR's copy-back into the experiment tree: it notes that it was called."""
    setter(fab, "capture", lambda fabric, **values: taken.append(values) or {"included": [
        {"path": "app.py", "change": "modified"}], "outside": []})


def _run(cli, grant, taken, *, cancellation=None, original=ORIGINAL, step="edit", prompt="Do it."):
    """run_worker on this route with this permission reader (None: the fabric has no way to read one) and this Stop.
    Returns (the result, or the error the step stopped with, and the capture spy's calls)."""
    fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=(
        None if grant is None else SimpleNamespace(assignment_context=grant)))
    context = {"workflow_id": "wf-1", **({} if original is None else {"original_request": original})}
    try:
        result = fab.run_worker(fabric, executor=cli, capsule_id="w1", spec={"workload_id": step},
                                request=SimpleNamespace(request_id="r"), prompt=prompt,
                                workspace_task={"options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}},
                                workflow_context=context, cancellation=cancellation)
    except (fab.OwnToolsError, ModelExecutionCancelled) as error:
        return error, taken
    return result, taken


def _step(root, setter, grant, *, job=None, cancellation=None, after_job=None, original=ORIGINAL):
    """run_worker on the stand-in route of test_job_stop_keeps_work, with a stand-in CLI job (one that edits app.py,
    unless `job` is given). `after_job` runs when the job has returned and before AR's own steps after it (a Stop that
    comes then)."""
    taken = []
    _, cli = _seam(root, setter, job=job or _fake_job(edit="print('two')\n"))
    _spy(setter, taken)
    if after_job is not None:
        inner = cli.run_job

        def run_job(job, *, cancellation=None):
            outcome = inner(job, cancellation=cancellation)
            after_job()
            return outcome
        cli.run_job = run_job
    return _run(cli, grant, taken, cancellation=cancellation, original=original)


def _real(stand_in, monkeypatch, grant, *, step, prompt, cancellation):
    """run_worker with AR's real job runner and the stand-in CLI as a real child (the way test_job_stop_keeps_work's
    _real does it), but with this permission reader and a spy in place of the capture."""
    taken = []
    _, cli = _seam(stand_in.root, monkeypatch.setattr, adapter=stand_in.adapter,
                   limits=JobLimits(no_progress_seconds=60.0))
    _spy(monkeypatch.setattr, taken)
    return _run(cli, grant, taken, cancellation=cancellation, step=step, prompt=prompt)


def _rows_of_runs(root, step="edit"):
    """The step's run rows; none when AR has written no record for the step at all."""
    path = _area(root, step) / "state.json"
    return json.loads(path.read_text())["runs"] if path.exists() else []


def _no_work_made(root, step="edit"):
    area = _area(root, step)
    made = sorted(path.name for path in area.iterdir()
                  if path.name.startswith(("copy-", "run-", "prepare-"))) if area.is_dir() else []
    assert made == [], "no copy and no job folder were made"


def _no_job_started(root, code):
    """The step could not start: one closed row that says no job ran, no marker, no copy."""
    row, = _runs(root)
    assert (row["not_started"], row["no_job_ran"], row["ended"], row["ok"], row["code"]) == (
        True, True, True, False, code)
    assert not _markers(root)
    _no_work_made(root)
    return row


def _closed_with_patch(root, code, step="edit"):
    """The run row a refusal after the job leaves: closed, the job's patch kept, no marker, no capture begun."""
    row, = _runs(root, step)
    assert row["ended"] is True and row["ok"] is False and row["code"] == code
    assert row["patch"] and Path(row["patch"]).stat().st_size > 0, "the job's work is kept as a patch"
    assert not _markers(root), "no run row is left open: its marker is gone"
    records = Path(row["records"])
    assert not (records / fab.CAPTURE_STARTED).exists(), "the note that a capture began was never written"
    assert not (records / fab.CAPTURE_RECORD).exists() and "captured" not in row, "nothing was taken"
    return row


def _the_refusal(log, *, step="edit", **details):
    """The one refusal row in the log: its typed details, its place in the log and the IDs of the step."""
    said, = log.refused()
    assert said["details"] == details
    assert said["message"] == MESSAGES[details["stage"]]
    assert said["outcome"] == "refused" and said["component"] == "harness.cli-job"
    assert said["correlation"]["workflow_id"] == "wf-1" and said["correlation"]["workload_id"] == step
    return said


def _nothing_private(answer, *shown):
    """A refusal's own message never reaches a row or the step's error."""
    if isinstance(answer, BaseException):
        private = str(answer.args[0])
        assert all(private not in str(item) for item in shown)


def _the_lead_reads(root, since_ns, step="edit"):
    """The stopped runs of the step as the lead's job report lists them (jobs_seen reads AR's own record)."""
    fabric = SimpleNamespace(workspace_experiments=SimpleNamespace(
        database_path=root / "state" / "workspaces" / "experiments.sqlite3"))
    stops, no_end, unread = fab.jobs_seen(fabric, [(step, "exp-1")], since_ns)
    assert no_end == [] and unread == []
    return stops


# --- Before the job starts -------------------------------------------------------------------------------------------

@POSIX
@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_a_grant_gone_before_the_step_starts_starts_no_job(project_area, monkeypatch, log, state):
    ran = []
    grant = _grants({**ACTIVE, "state": state})
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=lambda adapter, **values: ran.append(1))
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE
    assert str(error) == "The own-tools job was not started: " + WORDS[state] + "."
    assert not ran and not taken, "no job ran and nothing was taken"
    assert grant.seen == [("w1", ORIGINAL)], "read once, for this copy and this request"
    row = _no_job_started(project_area, fab.GRANT_GONE)
    _the_refusal(log, stage="before_start", code=fab.GRANT_GONE, reason=state, reads=1)
    said = fab.stop_said(row)
    assert row["stop_said"] == WORDS[state] and said["reason"] == WORDS[state], "the job report says it in its words"
    assert said["kept"] == "no job ran, so there is nothing to keep"
    assert capture_provider_failure(error)["code"] == fab.GRANT_GONE


@POSIX
@pytest.mark.parametrize("answer, reason, reads", UNCONFIRMED)
def test_a_grant_that_cannot_be_confirmed_before_the_step_starts_starts_no_job(project_area, monkeypatch, log,
                                                                               answer, reason, reads):
    ran = []
    grant = _grants(answer)
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=lambda adapter, **values: ran.append(1))
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE
    assert not ran and not taken and len(grant.seen) == reads
    _no_job_started(project_area, fab.GRANT_GONE)
    said = _the_refusal(log, stage="before_start", code=fab.GRANT_GONE, reason=reason, reads=reads)
    _nothing_private(answer, repr(said), str(error))


@POSIX
@pytest.mark.parametrize("missing", ["no_authority", "no_original_request"])
def test_a_step_with_no_way_to_read_its_grant_is_not_confirmed_and_starts_no_job(project_area, monkeypatch, log,
                                                                                 missing):
    """No permission reader on the fabric, or no original request to read it for: an unconfirmed grant is no pass."""
    ran = []
    grant = None if missing == "no_authority" else _grants(ACTIVE)
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=lambda adapter, **values: ran.append(1),
                         original=None if missing == "no_original_request" else ORIGINAL)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE and not ran and not taken
    assert grant is None or grant.seen == [], "nothing to read it with"
    _no_job_started(project_area, fab.GRANT_GONE)
    _the_refusal(log, stage="before_start", code=fab.GRANT_GONE, reason="unconfirmed_no_authority", reads=0)


@POSIX
@pytest.mark.parametrize("cause, grant_state", [(None, "active"), ("user_cancelled", "active"), (None, "revoked")],
                         ids=["plain_cancel", "person_pressed_stop", "stop_beats_a_revoked_grant"])
def test_a_stop_before_the_step_starts_cancels_it_with_no_copy_no_job_and_no_run_row(project_area, monkeypatch, log,
                                                                                    cause, grant_state):
    ran = []
    stop = _Stop(cause)
    stop.set()
    grant = _grants({**ACTIVE, "state": grant_state})
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=lambda adapter, **values: ran.append(1),
                         cancellation=stop)
    # A cancelled step, as one cancelled when its copy is continued is: not an own-tools failure another route retries.
    assert isinstance(error, ModelExecutionCancelled) and not isinstance(error, fab.OwnToolsError)
    assert error.code == "cancelled" and capture_provider_failure(error)["category"] == "cancelled"
    assert not ran and not taken, "no job ran and nothing was taken"
    assert grant.seen == [], "the Stop is read before the grant: only the Stop decides"
    # run_worker's own except catches only OwnToolsError, so no "step that could not start" row is written either.
    assert _rows_of_runs(project_area) == [] and not _markers(project_area)
    _no_work_made(project_area)
    _the_refusal(log, stage="before_start", code="cancelled", reason=cause or "cancelled", reads=0)


# --- The stop table and the words ----------------------------------------------------------------------------------------

def test_the_new_code_stops_the_step_and_keeps_its_name():
    assert next_step(fab.GRANT_GONE) is None, "another route would be refused the same way"
    assert next_step("cancelled") is None
    facts = capture_provider_failure(fab.OwnToolsError(fab.GRANT_GONE, "x"))
    assert facts["code"] == fab.GRANT_GONE and facts["category"] == "provider", "not renamed provider_failed"
    assert restore_provider_failure(facts).code == fab.GRANT_GONE
    assert failure_action(facts) is None, "the recovery table's stop line is reached"


def test_the_grant_words_are_the_plain_ones():
    assert fab._GRANT_WORDS["expired"] == WORDS["expired"] and fab._GRANT_WORDS["revoked"] == WORDS["revoked"]
    assert all(isinstance(words, str) and words for words in fab._GRANT_WORDS.values())


# --- While the job runs: read again before its changes are taken ----------------------------------------------------------

@POSIX
@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_a_grant_gone_while_the_job_runs_takes_nothing_and_keeps_the_patch(project_area, monkeypatch, log, state):
    grant = _grants(ACTIVE, {**ACTIVE, "state": state})
    error, taken = _step(project_area, monkeypatch.setattr, grant)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE and error.recorded is True
    assert not taken, "the experiment tree is unchanged: capture never ran"
    assert len(grant.seen) == 2, "read at the start and again before the capture"
    row = _closed_with_patch(project_area, fab.GRANT_GONE)
    assert row["stopped_by"] is None and row["stop_said"] == WORDS[state]
    assert WORDS[state] in str(error) and "kept as a patch" in str(error)
    _the_refusal(log, stage="before_capture", code=fab.GRANT_GONE, reason=state, reads=1, run=1)


@POSIX
@pytest.mark.parametrize("answer, reason, reads", UNCONFIRMED)
def test_a_grant_that_cannot_be_confirmed_when_read_again_takes_nothing_and_keeps_the_patch(project_area, monkeypatch,
                                                                                            log, answer, reason, reads):
    grant = _grants(ACTIVE, answer)
    error, taken = _step(project_area, monkeypatch.setattr, grant)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE and error.recorded is True
    assert not taken
    _closed_with_patch(project_area, fab.GRANT_GONE)
    assert len(grant.seen) == 1 + reads, "read at the start, then again before the capture"
    said = _the_refusal(log, stage="before_capture", code=fab.GRANT_GONE, reason=reason, reads=reads, run=1)
    _nothing_private(answer, repr(said), str(error))


@POSIX
@pytest.mark.parametrize("state", ["revoked", "expired"])
def test_the_job_report_says_the_grant_words_and_that_the_patch_is_kept(project_area, monkeypatch, log, state):
    before = time.time_ns()
    error, taken = _step(project_area, monkeypatch.setattr, _grants(ACTIVE, {**ACTIVE, "state": state}))
    row = _closed_with_patch(project_area, fab.GRANT_GONE)
    said = fab.stop_said(row)
    assert said["code"] == fab.GRANT_GONE and said["reason"] == WORDS[state]
    assert "kept as a patch" in said["kept"]
    assert said["line"].startswith(f"The worker job on codex for step edit stopped: {WORDS[state]}. "
                                   "Kept: its changes so far are kept as a patch")
    # And as the lead's job report lists it, from AR's own record.
    assert [stop["line"] for stop in _the_lead_reads(project_area, before)] == [said["line"]]


# --- Auditor N1: a read that raises is read again before it counts ---------------------------------------------------------

@POSIX
@pytest.mark.parametrize("stage", ["before_start", "before_capture"])
def test_a_re_read_that_raises_once_and_then_answers_active_lets_the_job_go_on_and_write_back(project_area, monkeypatch,
                                                                                             log, stage):
    """One busy moment of the store the grant is read from: the next read, about half a second later, says active."""
    busy = OSError("database is locked")
    grant = _grants(busy, ACTIVE) if stage == "before_start" else _grants(ACTIVE, busy, ACTIVE)
    started = time.monotonic()
    result, taken = _step(project_area, monkeypatch.setattr, grant)
    assert not isinstance(result, Exception) and len(taken) == 1, "the job ran and its work was taken"
    assert len(grant.seen) == 3 and not log.refused()
    assert time.monotonic() - started >= fab.GRANT_READ_GAP_SECONDS, "the read after the error came after the gap"
    row, = _runs(project_area)
    assert row["ok"] is True and row["captured"]["included"]


@POSIX
def test_a_re_read_that_raises_every_time_is_refused_after_its_reads_and_keeps_the_patch(project_area, monkeypatch,
                                                                                        log):
    grant = _grants(ACTIVE, OSError("database is locked"))
    error, taken = _step(project_area, monkeypatch.setattr, grant)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE and not taken
    assert len(grant.seen) == 1 + fab.GRANT_READS
    _closed_with_patch(project_area, fab.GRANT_GONE)
    _the_refusal(log, stage="before_capture", code=fab.GRANT_GONE, reason="unconfirmed_OSError",
                 reads=fab.GRANT_READS, run=1)


@POSIX
def test_a_stop_while_a_re_read_waits_ends_the_wait_at_once_as_a_stop(project_area, monkeypatch, log):
    """The read raises and the person presses Stop: the step does not wait out the gap or read again."""
    stop, seen, pressed = _Stop("user_cancelled"), [], []

    def busy_then_stop(capsule_id, original):
        seen.append(capsule_id)
        if len(seen) == 1:
            return ACTIVE
        pressed.append(time.monotonic())  # The clock starts at the Stop, not at the step's set-up and job.
        stop.set()
        raise OSError("database is locked")
    error, taken = _step(project_area, monkeypatch.setattr, busy_then_stop, cancellation=stop)
    assert pressed and time.monotonic() - pressed[0] < fab.GRANT_READ_GAP_SECONDS, "no wait after the Stop"
    assert isinstance(error, fab.OwnToolsError) and error.code == "cancelled" and not taken
    assert len(seen) == 2, "read at the start, then once more: never again after the Stop"
    row = _closed_with_patch(project_area, "cancelled")
    assert row["stopped_by"] == "user_cancelled"
    _the_refusal(log, stage="before_capture", code="cancelled", reason="user_cancelled", reads=1, run=1)


# --- F2: a Stop that can't be read is not "not stopped" ---------------------------------------------------------------------

class _Unreadable:
    """A Stop signal that reads "not set" until `broken` is set; from then on it can't be read `fails` more times
    (None: never again), as a signal that reads the workflow's journal may not be."""

    def __init__(self, fails=None, broken=False):
        self.fails, self.broken, self.failed = fails, broken, 0

    def is_set(self):
        if self.broken and (self.fails is None or self.failed < self.fails):
            self.failed += 1
            raise RuntimeError("journal busy")
        return False


@POSIX
def test_a_stop_that_cannot_be_read_after_the_job_is_refused_after_its_reads_and_keeps_the_patch(project_area,
                                                                                                monkeypatch, log):
    """Read well at the start; after the job it can't be read at all. The work is not taken: never "not stopped"."""
    signal, inner = _Unreadable(), _fake_job(edit="print('two')\n")

    def job(adapter, **values):
        outcome = inner(adapter, **values)
        signal.broken = True
        return outcome
    grant = _grants(ACTIVE)
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=job, cancellation=signal)
    assert isinstance(error, fab.OwnToolsError) and error.code == fab.GRANT_GONE and not taken
    assert signal.failed == fab.GRANT_READS
    assert len(grant.seen) == 1, "the grant was read at the start only: the Stop is read first"
    row = _closed_with_patch(project_area, fab.GRANT_GONE)
    assert row["stop_said"] == "AR could not read whether the workflow was stopped"
    _the_refusal(log, stage="before_capture", code=fab.GRANT_GONE, reason="stop_unconfirmed_RuntimeError",
                 reads=fab.GRANT_READS, run=1)


@POSIX
def test_a_stop_that_cannot_be_read_once_and_then_reads_not_set_lets_the_job_go_on(project_area, monkeypatch, log):
    signal = _Unreadable(fails=1, broken=True)
    result, taken = _step(project_area, monkeypatch.setattr, _grants(ACTIVE), cancellation=signal)
    assert not isinstance(result, Exception) and len(taken) == 1 and not log.refused()
    assert signal.failed == 1


# --- A Stop after the CLI has exited ----------------------------------------------------------------------------------------

@POSIX
@pytest.mark.parametrize("when", ["during_the_diff", "between_diff_and_capture"])
@pytest.mark.parametrize("second", [ACTIVE, {**ACTIVE, "state": "revoked"}], ids=["grant_active", "grant_revoked_too"])
def test_a_stop_after_the_cli_exited_takes_nothing_and_keeps_the_patch(project_area, monkeypatch, log, when, second):
    """During the diff: the stand-in job (CLI and diff in one) sees the Stop come before it returns, and returns as a
    finished job does after a shortened diff. Between: the Stop comes after the job has returned. Either way the Stop
    is read first, so a grant that is revoked too is never asked about."""
    stop = _Stop()
    job = _fake_job(edit="print('two')\n")
    if when == "during_the_diff":
        def job(adapter, _inner=job, **values):
            outcome = _inner(adapter, **values)
            stop.set()
            return outcome
    grant = _grants(ACTIVE, second)
    error, taken = _step(project_area, monkeypatch.setattr, grant, job=job, cancellation=stop,
                         after_job=None if when == "during_the_diff" else stop.set)
    assert isinstance(error, fab.OwnToolsError) and error.code == "cancelled" and error.recorded is True and not taken
    assert len(grant.seen) == 1, "the Stop is read before the grant: only the Stop decides"
    row = _closed_with_patch(project_area, "cancelled")
    assert row["stopped_by"] == "cancelled"
    assert next_step("cancelled") is None
    _the_refusal(log, stage="before_capture", code="cancelled", reason="cancelled", reads=0, run=1)


@POSIX
@pytest.mark.parametrize("cause, words", [(None, "it was cancelled"), ("user_cancelled", "the person pressed Stop")],
                         ids=["plain_cancel", "person_pressed_stop"])
def test_the_job_report_says_a_stop_in_its_cause_s_words_and_that_the_patch_is_kept(project_area, monkeypatch, log,
                                                                                    cause, words):
    """The words a Stop in the middle of a job is given (its run's stopped_by is the cause), not a permission's."""
    stop, before = _Stop(cause), time.time_ns()
    error, taken = _step(project_area, monkeypatch.setattr, _grants(ACTIVE), cancellation=stop, after_job=stop.set)
    assert isinstance(error, fab.OwnToolsError) and error.code == "cancelled" and not taken
    row = _closed_with_patch(project_area, "cancelled")
    assert row["stopped_by"] == (cause or "cancelled") and "stop_said" not in row
    said = fab.stop_said(row)
    assert said["code"] == "cancelled" and said["reason"] == words
    assert "kept as a patch" in said["kept"]
    assert said["line"].startswith(f"The worker job on codex for step edit stopped: {words}. "
                                   "Kept: its changes so far are kept as a patch")
    assert [stop_row["line"] for stop_row in _the_lead_reads(project_area, before)] == [said["line"]]


@POSIX
@pytest.mark.parametrize("what", ["grant_revoked", "stop"])
def test_a_job_whose_changes_cannot_be_read_is_reported_as_that_before_the_grant_or_a_stop_is_looked_at(
        project_area, monkeypatch, log, what):
    """The second look comes right after AR has read what the job changed. A job whose changes can't be read is a
    failed capture, as before; neither a revoked grant nor a Stop turns it into another failure."""
    detail = "the step that reads the job's changes did not finish: it made no progress for 60 seconds and was stopped"
    stop = _Stop()
    grant = _grants(ACTIVE, {**ACTIVE, "state": "revoked"})
    error, taken = _step(project_area, monkeypatch.setattr, grant,
                         job=_fake_job(diff={"error": "diff_stalled", "detail": detail}),
                         cancellation=stop if what == "stop" else None, after_job=stop.set if what == "stop" else None)
    assert isinstance(error, fab.OwnToolsError) and error.code == "cli_job_capture_failed" and not taken
    assert detail in str(error)
    assert len(grant.seen) == 1 and not log.refused()


# --- An active grant captures as before ---------------------------------------------------------------------------------------

@POSIX
def test_an_active_grant_still_captures(project_area, monkeypatch, log):
    grant = _grants(ACTIVE)
    result, taken = _step(project_area, monkeypatch.setattr, grant)
    assert not isinstance(result, Exception) and len(taken) == 1
    assert grant.seen == [("w1", ORIGINAL)] * 2, "read at the start and again just before the capture"
    row, = _runs(project_area)
    assert row["ok"] is True and row["ended"] is True and row["captured"]["included"]
    assert (Path(row["records"]) / fab.CAPTURE_STARTED).exists(), "the note that the capture began was written"
    assert not log.refused() and not _markers(project_area)


def test_no_route_or_cli_is_a_special_case():
    """One rule for every route: the refusal reads only the fabric, the workflow and the Stop."""
    import inspect
    source = inspect.getsource(fab._write_back_refusal)
    for name in ("codex", "claude", "grok", "provider", "route"):
        assert name not in source.lower()


# --- Through a real workflow: no recovery round, no other route -----------------------------------------------------------------

def _logged(root, event_type):
    """The rows of one kind in the app log (none when nothing was written)."""
    path = root / "operations.jsonl"
    if not path.exists():
        return []
    return [row for row in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
            if row["event_type"] == event_type]


@pytest.mark.parametrize("code", [fab.GRANT_GONE])
def test_in_a_real_workflow_a_step_whose_job_ends_with_the_grant_gone_is_not_recovered(
        tmp_path, monkeypatch, app_log, code):
    """Step wa's own-tools job fails with the code once (a stand-in error: the stop table's path only). Recovery does
    not plan a round, no other route is called, and the one row that says recovery was not attempted names the
    workflow and why. The refusal itself, and a real Stop, go through a real workflow in
    test_job_write_back_workflow_339a."""
    lines = []

    def listen(scenario):
        # The fabric's own log, listened to (as test_restart_reruns_step does).
        operation_log = scenario.fabric.operation_log
        emit = operation_log.emit
        monkeypatch.setattr(operation_log, "emit", lambda **line: lines.append(line) or emit(**line))
    done = _workflow(tmp_path, monkeypatch, _dies(1, code), prepare=listen)
    result = done.result
    seen = (result["status"], result["reason"], done.decisions, len(done.tries))
    assert done.decisions == [], seen
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa"), seen
    assert len(done.tries) == 1 and len(result["rounds"]) == 1, "the step ran once and no round followed it"
    assert not done.scenario.backup.requests, "no other route was called"
    assert done.asked == [], "the step was not even weighed as a job that died with no name"
    failed = _failed_record(done.scenario, result["rounds"][0]["operation_id"])
    assert (failed["own_tools_job"], failed["error_code"], failed["provider_failure"]["code"]) == (True, code, code)
    assert _logged(app_log, "workflow.recovery.round") == [], "recovery planned no round"
    attempts = [row for row in _logged(app_log, "ids.linked") if row["details"]["link"] == "step_attempt"
                and row["correlation"].get("workload_id") == "wa"]
    assert len(attempts) == 1, "the app log was live: the one attempt of wa is in it"
    not_tried, = [line for line in lines if line["event_type"] == "workflow.recovery.not_attempted"]
    assert not_tried["correlation"]["workflow_id"] == WORKFLOW
    # (e) And the round's operation, as the round row has.
    assert not_tried["correlation"]["operation_id"] == result["rounds"][0]["operation_id"]
    assert not_tried["details"]["reason"] == "failure_not_recoverable"


# --- A real child: a Stop while AR's diff step runs, and a Stop in the middle of a job ------------------------------------------

def _job_is_working(root, step):
    """The run's row once the stand-in CLI is in the middle of its job: its stand-in login file is in the job's private
    home and its edit is in the job's copy."""
    try:
        state = _area(root, step) / "state.json"
        if not state.exists():
            return None
        rows = json.loads(state.read_text())["runs"]
        if not rows or not (Path(rows[0]["job_root"]) / "home" / ".codex" / "stand-in.json").exists():
            return None
        return rows[0] if (Path(rows[0]["copy"]) / "app.py").read_text() == "print('two')\n" else None
    except (OSError, ValueError):
        return None


class _StopWhenWorking(threading.Thread):
    """Presses Stop (sets the signal) once the stand-in CLI is really in the middle of its job. If that never comes,
    it presses it anyway after 90 seconds, so the test ends, and `failed` says so."""

    def __init__(self, root, step, stop):
        super().__init__(daemon=True)
        self.root, self.step, self.stop, self.row, self.failed = root, step, stop, None, None

    def run(self):
        try:
            self.row = _until(lambda: _job_is_working(self.root, self.step), 90,
                              "the job to be in the middle of its work")
        except BaseException as error:  # noqa: BLE001  (reported by the test)
            self.failed = error
        finally:
            self.stop.set()


def _stopped_row(root, step, cause):
    """The run row of a job a Stop ended, or whose work a Stop kept out: closed, the job's patch kept, no capture."""
    row, = _runs(root, step)
    assert (row["ended"], row["ok"], row["code"], row["stopped_by"]) == (True, False, "cancelled", cause)
    assert b"print('two')" in Path(row["patch"]).read_bytes() and row["patch_files"] == 1
    records = Path(row["records"])
    assert not (records / fab.CAPTURE_STARTED).exists() and not (records / fab.CAPTURE_RECORD).exists()
    return row


@SANDBOX
def test_real_child_a_stop_while_the_diff_step_runs_ends_the_step_as_a_stop_in_the_middle_of_a_job_does(
        stand_in, monkeypatch, log):
    """Step "late": a real stand-in CLI finishes its edit well; the Stop comes as AR's real diff step begins (the
    wrapper sets it and then runs the real diff). Step "mid": the Stop comes while a real job is working (a timer
    thread sets it once the edit is in the copy). The permission is active in both, so only the Stop decides."""
    real_diff, before_diff = cli_job_runner.job_diff, []
    late = _Stop("user_cancelled")

    def diff_under_stop(*args, **kwargs):
        if kwargs.get("cancellation") is late:
            before_diff.append(late.is_set())
            late.set()
        return real_diff(*args, **kwargs)
    monkeypatch.setattr(cli_job_runner, "job_diff", diff_under_stop)
    grant_late = _grants(ACTIVE)
    late_error, took_late = _real(stand_in, monkeypatch, grant_late, step="late", prompt="new_steps:1",
                                  cancellation=late)
    assert before_diff == [False], "the Stop came as AR's diff step began, not before"

    mid = _Stop("user_cancelled")
    grant_mid = _grants(ACTIVE)
    presser = _StopWhenWorking(stand_in.root, "mid", mid)
    presser.start()
    try:
        mid_error, took_mid = _real(stand_in, monkeypatch, grant_mid, step="mid", prompt="new_steps:60",
                                    cancellation=mid)
    finally:
        presser.join(30)
    assert presser.failed is None and presser.row is not None, presser.failed

    # Both ended as a recorded stop with the code "cancelled"; capture never ran for either.
    for error in (late_error, mid_error):
        assert isinstance(error, fab.OwnToolsError) and error.code == "cancelled" and error.recorded is True
    assert took_late == [] and took_mid == [], "capture never ran"
    assert len(grant_late.seen) == 1 and len(grant_mid.seen) == 1, "only the start looked at the grant"
    assert not _markers(stand_in.root)

    # Both rows: closed, the patch kept, the same cause.
    late_row = _stopped_row(stand_in.root, "late", "user_cancelled")
    mid_row = _stopped_row(stand_in.root, "mid", "user_cancelled")
    assert json.loads((Path(late_row["records"]) / "job.json").read_text())["ok"] is True, (
        "the late job's CLI had finished well; only AR's own step after it met the Stop")
    assert json.loads((Path(mid_row["records"]) / "job.json").read_text())["ok"] is False
    # The refusal row is the late step's alone: a Stop in the middle of a job has its own record and wrote none.
    _the_refusal(log, step="late", stage="before_capture", code="cancelled", reason="user_cancelled", reads=0, run=1)

    # The same words in the job report, and the same failure facts for recovery.
    assert fab.stop_said(late_row)["reason"] == fab.stop_said(mid_row)["reason"] == "the person pressed Stop"
    assert "kept as a patch" in fab.stop_said(late_row)["kept"] and "kept as a patch" in fab.stop_said(mid_row)["kept"]
    assert capture_provider_failure(late_error) == capture_provider_failure(mid_error)
    assert capture_provider_failure(late_error)["code"] == "cancelled"
