"""Source339a (auditor F4): through a real workflow, the refusal itself ends the step, not a canned failure.

test_job_write_back_needs_grant's workflow test makes step wa raise the error a refused job ends with (_dies). It passes
with the refusal removed, and its "stop" case shows the code "cancelled" with no Stop set, ending as blocked. These
tests let AR's real worker step (run_worker) meet a real refusal inside a real workflow:
- (i) the task's permission is revoked while the job runs. Nothing is taken, the job's patch is kept, the run's row is
  closed with the code cli_job_grant_gone and the permission's own words, the app log has the one refusal row, recovery
  plans no round and calls no other route. The workflow ends where it ends for any step that stops with a stop code:
  failure_action says None for the code (workflow_failure_recovery, _safe_failure), recovery is "not attempted", the
  step's failure stands and the workflow ends blocked with "workload_execution_failed:wa" (orchestration_workflow,
  _assess).
- (ii) the workflow's own Stop (its journal's control event, the one the person's Cancel sets: controller.control)
  lands after the CLI has exited, as AR's diff step begins. The same workflow is run a second time with the same Stop
  pressed in the middle of the job. Both end states are collected, put side by side (printed, and written to
  end-states.json under tmp_path) and compared: the workflow's status and reason, the lead's completion notice and the
  job report's words for the stopped job, the job's run row and the attempt's failed record.
  The journal already says "cancelled / user_cancelled" the moment the Cancel event is written (the control event in
  orchestration_workflow_journal), so for a person's Cancel the workflow's own status and reason cannot tell a step
  that took the job's work from one that did not. What can is the step: no capture, the closed run row, the kept
  patch and the job report's words. Those are asserted too.

Each test fails with the refusal in _worker_job removed:
- (i) capture runs (the spy is called), the step returns its result, the run row says ok and the workflow goes on to
  be accepted;
- (ii) the late Stop is in the journal either way, so the workflow still reads "cancelled", but capture runs, the run
  row is ok with no "cancelled" code, there is no refusal row, no stop line in the job report and no failed record.

What is real and what is a stand-in:
- Real: the durable workflow (journal, controller, supervisor, lease broker, AR's recovery planner, the runtime's
  completion step), AR's worker step (run_worker: its area, run record, copies, markers, the refusal, the job report's
  words), AR's real job runner and AR's real diff step in the real sandbox, the stand-in CLI as a real child process
  (test_job_stop_keeps_work's script: "new_steps:N" makes its edit at once and then works for N seconds), the workflow's
  own cancellation signal (the one its steps are given) and the app log.
- Stand-ins: the routes and their plain answers (test_orchestration_workflow's scenario), the task's permission
  reader (an object that answers active until the test revokes it), the capture (a spy: AR's copy-back into the
  experiment tree is not under test here), and where the step's job record sits (fixed by the wiring below).
No test opens or reads a login file: the stand-in CLI writes its own stand-in file in the job's private home.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko.cli_job_runner import JobSettings
from agent_rocko.cli_job_watch import JobLimits
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    _adapter, _fresh_lock_proof, _markers, _until, project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_job_write_back_needs_grant import MESSAGES, ORIGINAL, WORDS
from .test_killed_job_reads_as_killed import app_log  # noqa: F401  (the fixture is used by name)
from .test_restart_reruns_step import _failed_record, _open, _policy

# AR's own worker step and step chooser, taken before any test puts a stand-in in their place. (A test that runs two
# workflows must not wrap the first one's wiring.)
_RUN_WORKER, _OWN_TOOLS_STEP = fab.run_worker, fab.own_tools_step

STOP_WORDS = ("The worker job on codex for step wa stopped: the person pressed Stop. Kept: its changes so far are kept "
              "as a patch")
GRANT_WORDS = ("The worker job on codex for step wa stopped: " + WORDS["revoked"] + ". Kept: its changes so far are "
               "kept as a patch")


# --- The wiring: step wa runs AR's real worker step, with the workflow's own signal and a permission reader --------------

class _Grant:
    """The task's permission as AR reads it again (the fabric's assignment_context): active until revoke()."""

    def __init__(self):
        self.state, self.reads = "active", []

    def revoke(self):
        self.state = "revoked"

    def read(self, capsule_id, original):
        self.reads.append((capsule_id, original, self.state))
        return {"state": self.state, "options": {"experiment_id": "stand-in", "editable_paths": ["app.py"]}}


def _wire(stand_in, setter, *, experiment, grant, taken):
    """AR's real worker step for workflow step wa, on a stand-in route whose CLI is the stand-in script as a real child
    (a copy of test_restart_reruns_step's _job_seam, with a permission reader of the test's own, the workflow's own
    cancellation signal and workflow_id handed on, and a capture spy that notes each call). Returns
    run(request, scenario_text, cancellation, workflow_id)."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    root = stand_in.root
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row = SimpleNamespace(root=root / "state"), {"id": "codex"}
    cli.adapter = _adapter(stand_in.fake)
    cli.adapter.host_only_exchange = False
    cli.run_job = lambda run_job, *, cancellation=None: run_job(cli.adapter, cancellation)
    setter(fab, "_project_source", lambda authority, experiment_id: (root / "project", "git"))
    setter(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    setter(fab, "_job_settings", lambda _cli: JobSettings(limits=JobLimits(no_progress_seconds=60.0)))

    def capture(fabric, **values):
        taken.append(values["experiment_id"])
        return {"included": [{"path": name, "change": "modified"} for _, name in fab._changed_names(values["records"])],
                "outside": []}
    setter(fab, "capture", capture)
    setter(fab, "_result", lambda cli, request, content, started_ns, outcome, events: SimpleNamespace(
        content=content, outcome=outcome))
    # Where this workflow's step keeps its job record, and which copy it is under.
    setter(fab, "jobs_root_of", lambda fabric: root / "state" / "cli-jobs")
    setter(fab, "step_experiment", lambda fabric, spec, context, by_id: (
        experiment if spec["workload_id"] == "wa" else None))

    def run(request, scenario_text, cancellation, workflow_id):
        fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
            assignment_context=grant.read))
        return _RUN_WORKER(fabric, executor=cli, capsule_id="workflow-wa", spec={"workload_id": "wa"},
                           request=request, prompt=scenario_text,
                           workspace_task={"options": {"experiment_id": experiment, "editable_paths": ["app.py"]}},
                           workflow_context={"workflow_id": workflow_id, "original_request": ORIGINAL},
                           cancellation=cancellation)
    return run


def _own_tools_for_wa(run, calls, scenario_text, workflow_id, setter):
    """Step wa runs as an own-tools job through the fabric's own seam (a copy of test_restart_reruns_step's
    _own_tools): the fabric is told "own" for that step, so the harness hands it the own-tools call. The job gets the
    cancellation signal the harness gives the step, which _own_tools does not pass on. If the job returns (no refusal),
    the step's answer is the route's plain one, so the workflow goes on as it would."""
    def own_tools_step(fabric, executor, *, capsule_id, role, spec, workspace_task=None, reviews_edit=False,
                       author_job=False):  # way2-2: way 2's step passes author_job
        if spec["workload_id"] == "wa":
            return "own", executor
        return _OWN_TOOLS_STEP(fabric, executor, capsule_id=capsule_id, role=role, spec=spec,
                               workspace_task=workspace_task, reviews_edit=reviews_edit, author_job=author_job)

    def run_worker(fabric, *, executor, capsule_id, spec, request, prompt, workspace_task, workflow_context,
                   cancellation=None, on_stream_event=None, job_context=None):  # Road line 4: the step's context.
        assert spec["workload_id"] == "wa"
        calls.append(request.request_id)
        run(request, scenario_text, cancellation, workflow_id)
        return executor.execute(request, cancellation=cancellation, on_stream_event=on_stream_event)
    setter(fab, "own_tools_step", own_tools_step)
    setter(fab, "run_worker", run_worker)


def _flow(tmp, stand_in, monkeypatch, *, workflow_id, experiment, scenario_text, grant=None, lines=None):
    """A real workflow (a copy of test_died_job_retries_same_route's _workflow, not yet run) whose step wa is the real
    own-tools job of the stand-in CLI `scenario_text` ("new_steps:N": the edit, then N seconds of work), on a route
    that is not host-only, with a second route connected that no step names. `lines`: the fabric's own log, listened
    to. flow.run() runs it."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    tmp.mkdir(parents=True, exist_ok=True)
    scenario = _open(tmp, create=True, host_only=False, backup=True)
    runtime = BoundedWorkflowRuntime(scenario.controller)  # Composes the completion delivery; never started.
    if lines is not None:
        operation_log = scenario.fabric.operation_log
        emit = operation_log.emit
        monkeypatch.setattr(operation_log, "emit", lambda **line: lines.append(line) or emit(**line))
    grant = _Grant() if grant is None else grant
    taken, calls = [], []
    run = _wire(stand_in, monkeypatch.setattr, experiment=experiment, grant=grant, taken=taken)
    _own_tools_for_wa(run, calls, scenario_text, workflow_id, monkeypatch.setattr)
    # Which steps the job report looks at, and where (the real fabric has no project-copy authority here).
    monkeypatch.setattr(scenario.controller, "_job_steps", lambda config: [("wa", experiment)])
    scenario.controller.create(
        workflow_id=workflow_id, owner_capsule_id="rocko", workloads=scenario.workloads, policy=_policy(),
        command_id="create-workflow", _continuation={"origin": {"kind": "manual_workflow", "command_id": "user-task"}})
    return SimpleNamespace(
        scenario=scenario, runtime=runtime, controller=scenario.controller, workflow_id=workflow_id,
        experiment=experiment, root=stand_in.root, grant=grant, taken=taken, calls=calls,
        run=lambda: scenario.controller.run(workflow_id=workflow_id, run_id="test-run"))


# --- Reading what a workflow left -----------------------------------------------------------------------------------------

def _area_of(root, experiment):
    return Path(root) / "state" / "cli-jobs" / fab._token(experiment) / fab._token("workload-wa")


def _rows_of(root, experiment):
    """The step's run rows; none when there is no record yet or it cannot be read this moment."""
    try:
        return json.loads((_area_of(root, experiment) / "state.json").read_text())["runs"]
    except (OSError, ValueError, KeyError):
        return []


def _working(root, experiment):
    """The run's row once the stand-in CLI is in the middle of its job: its stand-in login file is in the job's private
    home and its edit is in the job's copy."""
    rows = _rows_of(root, experiment)
    try:
        if not rows or not (Path(rows[0]["job_root"]) / "home" / ".codex" / "stand-in.json").exists():
            return None
        return rows[0] if (Path(rows[0]["copy"]) / "app.py").read_text() == "print('two')\n" else None
    except (OSError, KeyError):
        return None


def _the_closed_run(root, experiment):
    """The step's one run row, once it is closed (the workflow can answer before the job's last record is written)."""
    _until(lambda: (rows := _rows_of(root, experiment)) and rows[-1].get("ended") is True, 60,
           "the job's run to be closed")
    row, = _rows_of(root, experiment)
    return row


def _kept_and_not_taken(root, row, code):
    """A refused job's run row: closed with `code`, its work kept as a patch, no capture begun, no marker left."""
    assert (row["ended"], row["ok"], row["code"]) == (True, False, code), (row["ended"], row["ok"], row["code"])
    assert row["patch"] and b"print('two')" in Path(row["patch"]).read_bytes() and row["patch_files"] == 1, (
        "the job's work is kept as a patch")
    assert not _markers(root), "no run row is left open: its marker is gone"
    records = Path(row["records"])
    assert not (records / fab.CAPTURE_STARTED).exists(), "the note that a capture began was never written"
    assert not (records / fab.CAPTURE_RECORD).exists() and "captured" not in row, "nothing was taken"


def _read(controller, workflow_id):
    try:
        return controller.read(workflow_id)
    except Exception:  # A busy record is read again by the poll that asked.
        return None


def _logged(root, event_type, workflow_id):
    """The rows of one kind in the app log that name this workflow (none when nothing was written)."""
    path = Path(root) / "operations.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:  # A row being written as the file is read: the next look has it.
            continue
        if row["event_type"] == event_type and row["correlation"].get("workflow_id") == workflow_id:
            rows.append(row)
    return rows


def _notice(flow):
    """The lead's completion notice, as the runtime's own step writes it. (A person's Cancel has no finish, so this
    step is also what saves the job report then: test_job_stop_keeps_work's _recovering_workflow takes it the same way.)
    Its job report is the one the workflow saved."""
    journal = flow.controller._journal(flow.workflow_id)
    notice = _until(lambda: (flow.runtime._complete(journal), flow.runtime.completion_notice(flow.workflow_id))[1], 60,
                    "the workflow's completion notice")
    document = json.loads(notice.content)
    assert document.get("job_report") is not None, "the lead's notice carries a job report"
    assert document["job_report"] == flow.controller.job_report(flow.workflow_id)
    return document


def _failed_facts(flow, operation_id):
    """What the attempt's failed record says of the step's end (None: there is not exactly one such record)."""
    try:
        failed = _failed_record(flow.scenario, operation_id)
    except ValueError:
        return None
    return {"error_code": failed.get("error_code"),
            "provider_failure_code": (failed.get("provider_failure") or {}).get("code"),
            "own_tools_job": failed.get("own_tools_job")}


class _When(threading.Thread):
    """Does `then` once `ready` answers (the stand-in CLI is really in the middle of its job). If that never comes it
    does it anyway after 90 seconds, so the test ends, and `failed` says so."""

    def __init__(self, ready, then):
        super().__init__(daemon=True)
        self.ready, self.then, self.found, self.failed = ready, then, None, None

    def run(self):
        try:
            self.found = _until(self.ready, 90, "the job to be in the middle of its work")
        except BaseException as error:  # noqa: BLE001  (reported by the test)
            self.failed = error
        try:
            self.then()
        except BaseException as error:  # noqa: BLE001  (reported by the test)
            self.failed = self.failed or error


def _press_stop(flow, answered):
    """The person's Cancel as the workflow receives it: the controller's control event, the journal's own record that
    the workflow is to stop (what the Cancel button reaches; test_job_vouched_limit's Stop test presses it the same
    way). From then on the workflow's cancellation signal reads as set, with the cause "user_cancelled"."""
    try:
        answered["status"] = flow.controller.control(workflow_id=flow.workflow_id, action="cancel",
                                                     command_id="control-cancel-" + flow.workflow_id)["status"]
    except BaseException as error:  # noqa: BLE001  (reported by the test)
        answered["error"] = error


def _stop_at_the_diff(flow, seen):
    """The hook for AR's diff step (job_diff): at its first call, when the CLI has exited, the workflow's own Stop is
    pressed, and the real diff runs once the step's signal shows it. The journal's control event reaches the signal
    through a poll that looks at most four times a second (WorkflowControlPoll), so the hook waits for the signal to
    say so instead of racing that poll: the Stop is then in the signal the diff step and the refusal are given."""
    def hook(cancellation):
        try:
            seen["before"] = cancellation.is_set()
            presser = threading.Thread(target=_press_stop, args=(flow, seen), daemon=True)
            presser.start()
            presser.join(30)
            seen["pressed"] = not presser.is_alive()
            ends = time.monotonic() + 15
            while not cancellation.is_set() and time.monotonic() < ends:
                time.sleep(0.05)
            seen["after"] = cancellation.is_set()
        except BaseException as error:  # noqa: BLE001  (reported by the test)
            seen["hook_error"] = repr(error)[:500]
            raise
        finally:
            seen["done_at"] = time.monotonic()
    return hook


def _end_state(flow, answered):
    """A stopped workflow's end, as the person and the lead meet it, once it has settled. Returns (the state as plain
    values, the step's run row). `answered` is what flow.run() returned at once (it may still say "stopping")."""
    def ended():
        public = _read(flow.controller, flow.workflow_id)
        return public if public is not None and public["status"] == "cancelled" else None
    settled = _until(ended, 60, "the workflow to read as cancelled")
    row = _the_closed_run(flow.root, flow.experiment)
    notice = _notice(flow)
    state = {
        "run_answered": {"status": answered["status"], "reason": answered["reason"]},
        "workflow": {"status": settled["status"], "reason": settled["reason"]},
        "completion": {"status": notice["completion"]["status"], "reason": notice["completion"]["reason"]},
        "card_words": [stop["line"] for stop in notice["job_report"]["stops"]],
        "stop_said": fab.stop_said(row)["line"],
        "run_row": {"code": row["code"], "stopped_by": row["stopped_by"], "ok": row["ok"], "ended": row["ended"],
                    "patch_files": row.get("patch_files")},
        "run_row_returncode": row.get("returncode"),
        "failed_record": _failed_facts(flow, answered["rounds"][0]["operation_id"]),
        "rounds": len(settled["rounds"]),
        "capture_calls": len(flow.taken),
        "calls_to_the_other_route": len(flow.scenario.backup.requests),
    }
    return state, row


# --- (i) The permission is revoked while the job runs ------------------------------------------------------------------------

@SANDBOX
def test_real_child_in_a_workflow_a_grant_revoked_while_the_job_runs_takes_nothing_and_stops_the_step(
        tmp_path, stand_in, monkeypatch, app_log):
    """Step wa's real job works for six seconds. As its edit is in the job's copy the permission is revoked. The CLI
    finishes well; AR's own look just before the capture refuses. With the refusal removed the capture runs and the
    workflow is accepted, so the first assertion below already fails."""
    lines, grant = [], _Grant()
    flow = _flow(tmp_path / "grant", stand_in, monkeypatch, workflow_id="wf-grant", experiment="exp-grant",
                 scenario_text="new_steps:6", grant=grant, lines=lines)
    presser = _When(lambda: _working(stand_in.root, "exp-grant"), grant.revoke)
    presser.start()
    try:
        result = flow.run()
    finally:
        presser.join(30)
    assert presser.failed is None and presser.found is not None, presser.failed
    # Nothing was taken, and the permission was read at the start and again before the capture, in that order.
    assert flow.taken == [], "the capture never ran (with the refusal removed the job's edit is taken)"
    assert [state for *_, state in grant.reads] == ["active", "revoked"], grant.reads
    assert [(capsule, original) for capsule, original, _ in grant.reads] == [("workflow-wa", ORIGINAL)] * 2, (
        "read for this step's agent and this request, both times")
    assert len(flow.calls) == 1, "the step's job ran once"

    # AR's record: closed with the permission's code and words, the work kept; the CLI itself had finished well.
    row = _the_closed_run(stand_in.root, "exp-grant")
    _kept_and_not_taken(stand_in.root, row, fab.GRANT_GONE)
    assert row["stopped_by"] is None and row["stop_said"] == WORDS["revoked"], (row["stopped_by"], row["stop_said"])
    job = json.loads((Path(row["records"]) / "job.json").read_text())
    assert job["ok"] is True and job["returncode"] == 0, "the stand-in CLI finished its job well"

    # The workflow: the step's failure stands (a stop code: recovery is not attempted), no round, no other route.
    seen = (result["status"], result["reason"], len(result["rounds"]))
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa"), seen
    assert len(result["rounds"]) == 1 and not flow.scenario.backup.requests, "no round followed, no other route ran"
    assert _logged(app_log, "workflow.recovery.round", "wf-grant") == [], "recovery planned no round"
    not_tried, = [line for line in lines if line["event_type"] == "workflow.recovery.not_attempted"]
    assert not_tried["correlation"]["workflow_id"] == "wf-grant"
    assert not_tried["details"]["reason"] == "failure_not_recoverable"
    operation_id = result["rounds"][0]["operation_id"]
    assert not_tried["correlation"]["operation_id"] == operation_id, "(e) the round's operation, as the round row has"
    assert _failed_facts(flow, operation_id) == {"error_code": fab.GRANT_GONE, "provider_failure_code": fab.GRANT_GONE,
                                                 "own_tools_job": True}

    # AR's log: the one refusal row, with the workflow's and the step's IDs and typed fields only.
    rows = _until(lambda: _logged(app_log, "cli_job.write_back_refused", "wf-grant"), 15, "the refusal's row")
    assert len(rows) == 1, rows
    said = rows[0]
    assert said["details"] == {"stage": "before_capture", "code": fab.GRANT_GONE, "reason": "revoked", "reads": 1,
                               "run": 1}, said["details"]
    assert said["message"] == MESSAGES["before_capture"]
    assert said["outcome"] == "refused" and said["component"] == "harness.cli-job"
    ids = said["correlation"]
    assert (ids["workflow_id"], ids["workload_id"], ids.get("operation_id"), ids.get("attempt")) == (
        "wf-grant", "wa", operation_id, 1), ids

    # The lead's notice: the stopped job in the permission's words, the patch kept.
    notice = _notice(flow)
    assert (notice["completion"]["status"], notice["completion"]["reason"]) == (
        "blocked", "workload_execution_failed:wa")
    line, = [stop["line"] for stop in notice["job_report"]["stops"]]
    assert line.startswith(GRANT_WORDS) and line == fab.stop_said(row)["line"], line


# --- (ii) The workflow's own Stop: during AR's diff step, and in the middle of a job -----------------------------------------

@SANDBOX
def test_real_child_a_workflow_stop_during_the_diff_ends_it_as_a_stop_in_the_middle_of_a_job_does(
        tmp_path, stand_in, monkeypatch, app_log):
    """Workflow "late": the real stand-in CLI finishes its edit well and exits; the workflow's Stop is pressed as AR's
    real diff step begins (a wrapper presses it and then runs the real diff). Workflow "mid": the same Stop is pressed
    while the real job is working (a thread presses it once the edit is in the job's copy). The permission is active
    in both, so only the Stop decides. Both end states are collected and compared.
    With the refusal removed, "late" takes the job's work (the capture spy is called) and its run row is ok."""
    real_diff, hooks, diff_seen = cli_job_runner.job_diff, {}, {}

    def diff_after_the_stop(*args, **kwargs):
        hook = hooks.pop("at_the_diff", None)
        if hook is not None:
            hook(kwargs.get("cancellation"))
        return real_diff(*args, **kwargs)
    monkeypatch.setattr(cli_job_runner, "job_diff", diff_after_the_stop)

    # Workflow "late": the Stop comes as the diff step begins.
    late = _flow(tmp_path / "late", stand_in, monkeypatch, workflow_id="wf-late", experiment="exp-late",
                 scenario_text="new_steps:1")
    hooks["at_the_diff"] = _stop_at_the_diff(late, diff_seen)
    late_answered = late.run()
    assert "at_the_diff" not in hooks, "AR's diff step ran and met the hook"
    # The workflow answers as soon as it reads the Stop; the step's own thread may still be in AR's diff step.
    _until(lambda: "done_at" in diff_seen, 60, "AR's diff step to be past the Stop")
    assert diff_seen.get("error") is None and "hook_error" not in diff_seen, diff_seen
    assert (diff_seen["before"], diff_seen["after"]) == (False, True), (
        "the Stop came as AR's diff step began, not before, and the step's signal showed it")
    assert late.taken == [], "the capture never ran (with the refusal removed the job's edit is taken)"
    late_state, late_row = _end_state(late, late_answered)
    _kept_and_not_taken(stand_in.root, late_row, "cancelled")
    late_job = json.loads((Path(late_row["records"]) / "job.json").read_text())
    assert late_job["ok"] is True and late_job["returncode"] == 0, (
        "the late job's CLI had finished well; only AR's own step after it met the Stop")
    assert len(late.grant.reads) == 1, "only the start looked at the permission: the Stop is read first"
    refused = _until(lambda: _logged(app_log, "cli_job.write_back_refused", "wf-late"), 15, "the refusal's row")
    assert [row["details"] for row in refused] == [
        {"stage": "before_capture", "code": "cancelled", "reason": "user_cancelled", "reads": 0, "run": 1}], refused

    # Workflow "mid": the same Stop, pressed in the middle of a job.
    mid = _flow(tmp_path / "mid", stand_in, monkeypatch, workflow_id="wf-mid", experiment="exp-mid",
                scenario_text="new_steps:60")
    mid_pressed = {}
    presser = _When(lambda: _working(stand_in.root, "exp-mid"), lambda: _press_stop(mid, mid_pressed))
    presser.start()
    try:
        mid_answered = mid.run()
    finally:
        presser.join(30)
    assert presser.failed is None and presser.found is not None, presser.failed
    assert mid_pressed.get("error") is None, mid_pressed.get("error")
    mid_state, mid_row = _end_state(mid, mid_answered)
    _kept_and_not_taken(stand_in.root, mid_row, "cancelled")
    mid_job = json.loads((Path(mid_row["records"]) / "job.json").read_text())
    assert mid_job["ok"] is False, "the mid job was ended by the Stop"
    assert len(mid.grant.reads) == 1
    assert _logged(app_log, "cli_job.write_back_refused", "wf-mid") == [], (
        "a Stop in the middle of a job has its own record and wrote no refusal row")

    # Both end states, side by side.
    text = json.dumps({"1_stop_pressed_as_the_diff_began": late_state, "2_stop_pressed_in_the_middle_of_the_job":
                       mid_state}, indent=1, sort_keys=True, default=str)
    (tmp_path / "end-states.json").write_text(text, encoding="utf-8")
    print("\n" + text)
    for name, state in (("late", late_state), ("mid", mid_state)):
        assert state["workflow"] == {"status": "cancelled", "reason": "user_cancelled"}, (name, text)
        assert state["completion"] == {"status": "cancelled", "reason": "user_cancelled"}, (name, text)
        line, = state["card_words"]
        assert line.startswith(STOP_WORDS) and line == state["stop_said"], (name, line)
        assert state["run_row"] == {"code": "cancelled", "stopped_by": "user_cancelled", "ok": False, "ended": True,
                                    "patch_files": 1}, (name, text)
        assert state["failed_record"] == {"error_code": "cancelled", "provider_failure_code": "cancelled",
                                          "own_tools_job": True}, (name, text)
        assert (state["rounds"], state["capture_calls"], state["calls_to_the_other_route"]) == (1, 0, 0), (name, text)
    # The order's comparison: the same status, the same reason, the same words. (run_answered and the exit code are
    # in the printout only: what run() answered at once may say "stopping" in one and "cancelled" in the other.)
    for key in ("workflow", "completion", "card_words", "stop_said", "run_row", "failed_record"):
        assert late_state[key] == mid_state[key], (
            f"{key} differs between a Stop pressed as the diff began and a Stop pressed mid-job:\n" + text)


# --- F5: the two looks at the door ask the workflow's journal at once ---------------------------------------------------
# The workflow's ordinary Stop poll (WorkflowControlPoll.is_cancelled) reads the journal at most four times a second and
# answers "not stopped" in between, and while the journal is busy after a first good read. The looks before a job's
# copy and before its capture (_write_back_refusal) ask the signal for a fresh answer instead (is_set_now: the journal
# read at once, or raise). These tests run the real workflow, its real journal and its real signal; the stand-ins are
# those of the tests above, plus a counter (and, in one test, a lock) on that journal's own read during each look.

def _workflow_signal(cancellation):
    """The workflow's own Stop signal (the one with the control poll) inside the signal a step is given: the harness
    hands it on inside combined signals."""
    if cancellation is None:
        return None
    if hasattr(cancellation, "control_poll"):
        return cancellation
    for signal in getattr(cancellation, "_signals", None) or ():
        found = _workflow_signal(signal)
        if found is not None:
            return found
    return None


def _busy_error():
    """What a journal read raises while another writer holds the store (SQLite's BUSY, "database is locked")."""
    error = sqlite3.OperationalError("database is locked")
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
    return error


def _count_looks(monkeypatch, looks, *, busy_from_look=None, after_look=None):
    """Wraps AR's look at the door (_write_back_refusal) to note, for each look: its answer, and each read of the
    workflow's journal made by the look's own thread, with its time in seconds. `busy_from_look`: from that look on
    (1: the look before capture) the journal's read raises SQLite's BUSY for every caller while the look lasts.
    `after_look(signal)` runs after each look."""
    real = fab._write_back_refusal

    def look(fabric, **kwargs):
        signal = _workflow_signal(kwargs.get("cancellation"))
        entry = {"signal": signal is not None, "journal_reads": [], "busy": None}
        if signal is None:
            looks.append(entry)
            return real(fabric, **kwargs)
        journal, own = signal.journal, threading.get_ident()
        real_read = journal.cancellation_requested
        busy = busy_from_look is not None and len(looks) >= busy_from_look
        entry["busy"] = busy

        def read():
            started = time.perf_counter()
            try:
                if busy:
                    raise _busy_error()
                return real_read()
            finally:
                if threading.get_ident() == own:
                    entry["journal_reads"].append(time.perf_counter() - started)
        journal.cancellation_requested = read
        try:
            answer = real(fabric, **kwargs)
        finally:
            del journal.cancellation_requested
            entry["answer"] = locals().get("answer")
            looks.append(entry)
            if after_look is not None:
                after_look(signal)
        return answer
    monkeypatch.setattr(fab, "_write_back_refusal", look)


def _at_the_diff(monkeypatch, hook):
    """Runs `hook(cancellation)` once, as AR's real diff step begins (the CLI has exited), then the real diff."""
    real_diff, hooks = cli_job_runner.job_diff, [hook]

    def diff(*args, **kwargs):
        if hooks:
            hooks.pop()(kwargs.get("cancellation"))
        return real_diff(*args, **kwargs)
    monkeypatch.setattr(cli_job_runner, "job_diff", diff)
    return hooks


@SANDBOX
def test_real_child_f5_a_stop_written_inside_the_polls_pace_just_before_capture_is_seen_and_nothing_is_taken(
        tmp_path, stand_in, monkeypatch, app_log):
    """The real job finishes its edit and exits. As AR's diff step begins, the workflow's poll has just read the
    journal (is_set), and its pace is held for a minute so the ordinary answer is surely the old one (the real window
    is a quarter second; held, the test does not race it). Then the person's Cancel is written to the journal. The
    ordinary answer still says "not stopped"; the journal says "stopped". The look before capture reads the journal
    at once: the step is stopped, nothing is taken, the patch is kept.
    Without F5 the look takes the ordinary answer: the permission is read (active) and the capture runs."""
    seen, looks = {}, []
    flow = _flow(tmp_path / "pace", stand_in, monkeypatch, workflow_id="wf-pace", experiment="exp-pace",
                 scenario_text="new_steps:1")

    def hook(cancellation):
        try:
            signal = _workflow_signal(cancellation)
            seen["signal"] = signal is not None
            seen["before"] = signal.is_set()
            signal.control_poll.next_read = time.monotonic() + 60  # The poll's pace, held open.
            presser = threading.Thread(target=_press_stop, args=(flow, seen), daemon=True)
            presser.start()
            presser.join(30)
            seen["pressed"] = not presser.is_alive()
            seen["ordinary_after"] = signal.is_set()
            seen["journal_after"] = signal.journal.cancellation_requested()
        except BaseException as error:  # noqa: BLE001  (reported by the test)
            seen["hook_error"] = repr(error)[:500]
            raise
        finally:
            seen["done_at"] = time.monotonic()
    hooks = _at_the_diff(monkeypatch, hook)
    # After each look the poll's pace is back to its own, so a run without F5 ends as it would and the test reports.
    _count_looks(monkeypatch, looks, after_look=lambda signal: setattr(signal.control_poll, "next_read", 0.0))
    answered = flow.run()
    assert not hooks, "AR's diff step ran and met the hook"
    _until(lambda: "done_at" in seen, 60, "AR's diff step to be past the Stop")
    assert "hook_error" not in seen and seen.get("error") is None and seen["pressed"], seen
    assert seen["signal"] and seen["before"] is False, seen
    assert (seen["ordinary_after"], seen["journal_after"]) == (False, True), (
        "inside the poll's pace the ordinary answer is still 'not stopped' while the journal has the Cancel")

    assert flow.taken == [], "the capture never ran (without F5 the job's edit is taken)"
    _until(lambda: len(looks) == 2, 30, "both looks to be noted")
    start, capture = looks
    assert start["answer"] is None and capture["answer"][:2] == ("cancelled", "user_cancelled"), looks
    assert len(capture["journal_reads"]) == 1, ("the look read the journal once", looks)
    assert len(flow.grant.reads) == 1, "only the start looked at the permission: the Stop is read first"
    row = _the_closed_run(stand_in.root, "exp-pace")
    _kept_and_not_taken(stand_in.root, row, "cancelled")
    assert row["stopped_by"] == "user_cancelled", row["stopped_by"]
    refused = _until(lambda: _logged(app_log, "cli_job.write_back_refused", "wf-pace"), 15, "the refusal's row")
    assert [entry["details"] for entry in refused] == [
        {"stage": "before_capture", "code": "cancelled", "reason": "user_cancelled", "reads": 0, "run": 1}], refused
    state, _ = _end_state(flow, answered)
    assert state["workflow"] == {"status": "cancelled", "reason": "user_cancelled"}, state
    assert (state["capture_calls"], state["calls_to_the_other_route"]) == (0, 0), state


@SANDBOX
def test_real_child_f5_a_journal_that_cannot_be_read_at_the_door_refuses_after_the_re_reads_with_the_patch_kept(
        tmp_path, stand_in, monkeypatch, app_log):
    """The real job finishes its edit and exits, with no Stop. For the look before capture, the workflow's journal
    answers every read with SQLite's BUSY. The ordinary poll passes a busy journal as "not stopped" (after a first
    good read); the look does not: it reads again (GRANT_READS times, GRANT_READ_GAP_SECONDS apart) and then refuses
    as unconfirmed, with nothing taken and the patch kept.
    Without F5 the look takes the ordinary answer: the permission is read (active) and the capture runs."""
    looks, lines = [], []
    flow = _flow(tmp_path / "busy", stand_in, monkeypatch, workflow_id="wf-busy", experiment="exp-busy",
                 scenario_text="new_steps:1", lines=lines)
    _count_looks(monkeypatch, looks, busy_from_look=1)
    result = flow.run()

    assert flow.taken == [], "the capture never ran (without F5 the job's edit is taken)"
    _until(lambda: len(looks) == 2, 30, "both looks to be noted")
    start, capture = looks
    assert (start["busy"], start["answer"]) == (False, None), looks
    code, reason, words, reads = capture["answer"]
    assert (code, reason, reads) == (fab.GRANT_GONE, "stop_unconfirmed_OperationalError", fab.GRANT_READS), looks
    assert words == "AR could not read whether the workflow was stopped"
    assert len(capture["journal_reads"]) == fab.GRANT_READS, ("one read per try, each one raising", looks)
    assert len(flow.grant.reads) == 1, "the permission was not read at the door: the Stop could not be read first"
    row = _the_closed_run(stand_in.root, "exp-busy")
    _kept_and_not_taken(stand_in.root, row, fab.GRANT_GONE)
    refused = _until(lambda: _logged(app_log, "cli_job.write_back_refused", "wf-busy"), 15, "the refusal's row")
    assert [entry["details"] for entry in refused] == [
        {"stage": "before_capture", "code": fab.GRANT_GONE, "reason": "stop_unconfirmed_OperationalError",
         "reads": fab.GRANT_READS, "run": 1}], refused
    # The step's failure stands as for any stop code: no round, no other route.
    assert (result["status"], result["reason"]) == ("blocked", "workload_execution_failed:wa"), (
        result["status"], result["reason"])
    assert len(result["rounds"]) == 1 and not flow.scenario.backup.requests


@SANDBOX
def test_real_child_f5_a_readable_journal_with_no_stop_costs_one_read_per_look_and_the_work_is_taken(
        tmp_path, stand_in, monkeypatch, app_log):
    """The real job finishes its edit and exits; no Stop, the permission active. Each look at the door reads the
    workflow's journal once (the paced poll inside it does not read again), and the work is taken. Each read's time
    is written to fresh-reads.json under tmp_path and printed."""
    looks = []
    flow = _flow(tmp_path / "clear", stand_in, monkeypatch, workflow_id="wf-clear", experiment="exp-clear",
                 scenario_text="new_steps:1")
    _count_looks(monkeypatch, looks)
    result = flow.run()

    assert flow.taken == ["exp-clear"], "the work was taken"
    _until(lambda: len(looks) == 2, 30, "both looks to be noted")
    assert [entry["answer"] for entry in looks] == [None, None], looks
    assert [len(entry["journal_reads"]) for entry in looks] == [1, 1], ("one journal read per look", looks)
    assert len(flow.grant.reads) == 2, "the permission was read at the start and before the capture"
    row = _the_closed_run(stand_in.root, "exp-clear")
    assert (row["ended"], row["ok"]) == (True, True), row
    assert _logged(app_log, "cli_job.write_back_refused", "wf-clear") == []
    seconds = [read for entry in looks for read in entry["journal_reads"]]
    text = json.dumps({"fresh_read_seconds": seconds, "workflow_status": result["status"]}, indent=1)
    (tmp_path / "fresh-reads.json").write_text(text, encoding="utf-8")
    print("\n" + text)
