"""Source327a, the review's fixes F1 to F8 (shadow-auditor-7c, 2026-11-12). Each test here fails on the first
Source327a build.

F1  The count of files the project ignores took files that were there from the start (a project that is not a git
    repository is copied whole) for files the job made.
F2  A job that could not run was given the host's code; what failed there can be one route's own.
F3  The watch's stops for a model that could not be reached counted against a login whatever the host's network did.
F4  A record that could not be written at a run's start left its marker held; one that could not be written at the
    end made a failed step of a job whose work AR had already taken.
F5  The start scan could take a part file between its making and its locking; with no hard links, a rename could
    replace another job's marker.
F6  Only the first 64 scratch folders by name were ever tried.
F7  Lines dropped during the reader's last drain were told to nobody.
F8  A job that had finished, whose work AR had already taken into the project when AR's process ended, was run
    again from a fresh copy plus its own patch.

The "real_child" tests run AR's real worker step and job runner with a stand-in CLI as a real child in the real
sandbox. F8 runs a whole AR process over a real workflow and ends it with SIGKILL; AR's own capture() is the real
one, writing into a folder through stand-ins of the project store's two calls that keep its rule (a write names the
content it replaces, and is refused when that is not what is there). No login file is opened or read: the private
home's stand-in is a file the stand-in CLI writes itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner
from agent_rocko import model_route_cooling as cooling
from agent_rocko import native_cli_provider
from agent_rocko.workflow_failure_recovery import failure_action
from agent_rocko.provider_failure_receipts import capture_provider_failure
from . import test_restart_reruns_step as restarts
from .test_cli_route_spread import CODEX
from .test_job_record_whole_bounded_and_truthful import IGNORING
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, POSIX, _area, _fake_job, _fresh_lock_proof, _job_processes, _markers, _real, _runs, _seam, _until,
    project_area, stand_in)
from .test_job_vouched_limit import SANDBOX
from .test_last_line_before_exit_is_read import _hold_reader
from .test_restart_reruns_step import WORKFLOW, _create, _job_seam, _open, _own_tools, _rows, _start_again

REAL_CAPTURE = fab.capture  # AR's own, taken before any test's seam stands in for it.


# --- F1: only the ignored files the job added -----------------------------------------------------------------------------

@pytest.fixture
def plain_folder(stand_in):
    """The project as a folder that is not a git repository, with files its own .gitignore names already in it."""
    stand_in.fake.write_text(IGNORING.replace(
        'if scenario in ("ignored_only", "ignored_and_edit"):',
        'if scenario == "plain":\n    sys.exit(3)\nif scenario in ("ignored_only", "ignored_and_edit"):').format(
        python=sys.executable))
    shutil.rmtree(stand_in.project / ".git")
    (stand_in.project / ".gitignore").write_text("cache/\nbuild/\n*.log\n")
    (stand_in.project / "cache").mkdir()
    for name in ("a.bin", "b.bin"):
        (stand_in.project / "cache" / name).write_text("there from the start")
    return stand_in


@SANDBOX
@pytest.mark.parametrize("scenario, added, kept", [
    ("plain", None, "its changes so far are kept as a patch (1 file changed)"),
    ("ignored_and_edit", 1, "its changes so far are kept as a patch (1 file changed); 1 file it made that the "
                            "project ignores was not kept"),
])
def test_real_child_f1_ignored_files_that_were_there_from_the_start_are_not_called_the_job_s(
        plain_folder, monkeypatch, scenario, added, kept):
    run, seen = _real(plain_folder, monkeypatch)
    with pytest.raises(fab.OwnToolsError):
        run(prompt=scenario)
    row, = _runs(plain_folder.root)
    assert cli_job_runner.read_job_copy_record(seen[0]["copy"])["ignored"] == 2, "counted when the copy was made"
    # First build: 2 (plain) and 3 (ignored_and_edit): the two files of the start were "files it made".
    assert (row.get("ignored_files"), fab.stop_said(row)["kept"]) == (added, kept)


def test_f1_a_count_that_is_not_known_at_either_end_is_not_said(project_area, monkeypatch):
    copy = cli_job_runner.make_job_copy(project_area / "project", project_area / "c1")
    record = cli_job_runner.job_copy_record(copy)
    assert json.loads(record.read_text())["ignored"] == 0, "a clone starts with none"
    assert cli_job_runner._ignored_added(copy, "3") == 3 and cli_job_runner._ignored_added(copy, "0") == 0
    assert cli_job_runner._ignored_added(copy, "?") is None and cli_job_runner._ignored_added(copy, "") is None
    # The count of the start: more than now reads as none added; missing or not a count is "not known".
    for start, now, said in ((5, "3", 0), (None, "3", None), ("2", "3", None), (-1, "3", None), (True, "3", None)):
        record.write_text(json.dumps({**json.loads(record.read_text()), "ignored": start}))
        assert cli_job_runner._ignored_added(copy, now) == said, (start, now)
    old = json.loads(record.read_text())
    del old["ignored"]  # A copy made before this build.
    record.write_text(json.dumps(old))
    assert cli_job_runner._ignored_added(copy, "3") is None
    assert cli_job_runner._ignored_added(project_area / "no-such-copy", "3") is None
    # A count git cannot take is None and fails nothing: the copy is still made, its record still read.
    monkeypatch.setattr(cli_job_runner, "_ignored_count", lambda copy: None)
    made = cli_job_runner.make_job_copy(project_area / "project", project_area / "c2")
    assert cli_job_runner.read_job_copy_record(made)["ignored"] is None
    assert cli_job_runner._ignored_added(made, "3") is None


def test_f1_the_count_is_taken_again_when_a_continued_copy_is_ready(project_area):
    copy = cli_job_runner.make_job_copy(project_area / "project", project_area / "c1")
    (copy / ".gitignore").write_text("*.o\n")  # What an earlier job's patch can bring: a rule, and files it names.
    (copy / "x.o").write_text("o")
    before = cli_job_runner.read_job_copy_record(copy)
    cli_job_runner._note_ignored(copy)
    after = cli_job_runner.read_job_copy_record(copy)
    assert (before["ignored"], after["ignored"]) == (0, 1) and {**after, "ignored": 0} == before
    assert not cli_job_runner.job_copy_record(copy).with_name(cli_job_runner.job_copy_record(copy).name
                                                             + ".part").exists()


@SANDBOX
def test_real_f1_a_continued_copy_s_count_is_the_one_after_the_earlier_patch_went_in(project_area):
    """AR's real continue_copy (git in the real sandbox). The folder is not a git repository and ignores cache/,
    which holds two files; the earlier job's patch drops that rule, so in the continued copy nothing is ignored."""
    project = project_area / "project"
    shutil.rmtree(project / ".git")
    (project / ".gitignore").write_text("cache/\n")
    (project / "cache").mkdir()
    for name in ("a.bin", "b.bin"):
        (project / "cache" / name).write_text("there from the start")
    first = cli_job_runner.make_job_copy(project, project_area / "c1")
    assert cli_job_runner.read_job_copy_record(first)["ignored"] == 2
    (first / ".gitignore").write_text("other/\n")
    patch = project_area / "earlier.patch"
    patch.write_bytes(subprocess.run(["git", "-C", str(first), "diff", "--binary", "HEAD", "--", ".gitignore"],
                                     check=True, capture_output=True).stdout)
    second = cli_job_runner.continue_copy(project, project_area / "c2", patch=patch, provider="codex",
                                          job_root=project_area / "prepare-2")
    assert (second / ".gitignore").read_text() == "other/\n"
    assert cli_job_runner.read_job_copy_record(second)["ignored"] == 0


# --- F2: a job that could not run is never the host's fault -----------------------------------------------------------------

def test_f2_a_job_that_could_not_run_keeps_the_route_s_code_and_moves_on(project_area, monkeypatch):
    import errno

    def no_room(adapter, **values):
        raise OSError(errno.ENOSPC, "No space left on device")  # This route's own program folder, for one.
    run, _ = _seam(project_area, monkeypatch.setattr, job=no_room)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    # First build: "cli_job_host_failed", and the step stopped with no other route tried.
    assert stopped.value.code == "cli_job_failed"
    assert failure_action(capture_provider_failure(stopped.value)) == "fallback"


# --- F3: connection stops count only while the host's network is up ---------------------------------------------------------

@pytest.fixture
def record(monkeypatch):
    monkeypatch.setattr(cooling, "_rows", {})
    monkeypatch.setattr(cooling, "_last_failure", {})
    monkeypatch.setattr(cooling, "_path", None)


def _end(code, stopped_by=None):
    return NS(ok=False, code=code, stopped_by=stopped_by, cancel_reason=None)


@pytest.mark.parametrize("word", ["never_connected", "connection_gone", "retrying"])
def test_f3_a_stop_for_a_model_that_could_not_be_reached_counts_only_when_the_network_is_up(record, word):
    gone = _end("provider_unavailable", word)
    for answer in (lambda: False, lambda: None, None):  # Down, not known, nobody to ask.
        for _ in range(2):
            cooling.note_job(CODEX, gone, started_at=time.time(), network_up=answer)
        # First build: the second one cooled the login ("repeated_failures") whatever the network did.
        assert cooling._rows == {} and cooling._last_failure == {}, answer
    for _ in range(2):
        cooling.note_job(CODEX, gone, started_at=time.time(), network_up=lambda: True)
    assert cooling._rows[CODEX]["reason"] == "repeated_failures"


def test_f3_the_network_is_asked_only_for_those_stops_and_two_deaths_still_cool(record):
    def asked():
        raise AssertionError("the network check is not for this end")
    died = _end("cli_exit_error")
    cooling.note_job(CODEX, died, started_at=time.time(), network_up=asked)
    assert CODEX not in cooling._rows
    cooling.note_job(CODEX, died, started_at=time.time(), network_up=asked)
    assert cooling._rows[CODEX]["reason"] == "repeated_failures", "the call path's rule, unchanged"
    cooling.clear(CODEX)
    cooling.note_job(CODEX, _end("provider_rate_limited", "rate_limited"), network_up=asked)
    assert cooling._rows[CODEX]["reason"] == "rate_limited"
    cooling.clear(CODEX)
    cooling.note_job(CODEX, NS(ok=True, code=None, stopped_by=None, cancel_reason=None), network_up=asked)


@pytest.mark.parametrize("origin, up, cooled", [
    ("https://api.example.com/v1", True, True), ("https://api.example.com/v1", False, False),
    (None, True, False), ("http://127.0.0.1:8000", True, False),
])
def test_f3_the_route_s_real_run_job_asks_ar_s_own_network_check(record, monkeypatch, origin, up, cooled):
    from agent_rocko import host_network_wait
    from agent_rocko.gateway_cli_routes import _CliExecutor
    probed = []
    monkeypatch.setattr(host_network_wait, "reachable", lambda host, *more, **values: probed.append(host) or up)
    cli = object.__new__(_CliExecutor)
    cli.adapter, cli.route = NS(provider_name="codex"), NS(provider_id=CODEX, endpoint_origin=origin)
    cli._invoke = lambda call, request, *, cancellation=None, **_extra: call(request, cancellation=cancellation)
    for _ in range(2):
        cli.run_job(lambda adapter, cancellation: _end("provider_unavailable", "connection_gone"))
    assert (CODEX in cooling._rows) is cooled
    assert probed == (["api.example.com"] * 2 if origin and "example" in origin else []), "no host to ask: not asked"
    probed.clear()
    cli.run_job(lambda adapter, cancellation: _end("cli_exit_error"))
    assert probed == [], "a death is not a connection stop"


# --- F4: the record cannot be written -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("error", [ValueError("too large to read back"), OSError(28, "No space left on device")],
                         ids=["too_large", "disk"])
def test_f4_a_record_that_cannot_be_written_at_the_start_leaves_no_marker(project_area, monkeypatch, error):
    ran = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=lambda adapter, **values: ran.append(1))
    real = fab._write_state

    def refuses(area, state):
        if state["runs"] and state["runs"][-1].get("ended") is False:
            raise error
        return real(area, state)
    monkeypatch.setattr(fab, "_write_state", refuses)
    with pytest.raises(type(error)):
        run()
    # First build: the marker stayed, held by this process for as long as it lived.
    assert _markers(project_area) == [] and ran == []
    monkeypatch.setattr(fab, "_write_state", real)
    assert fab._read_state(_area(project_area))["runs"] == [], "no run is in the record"


@pytest.mark.parametrize("error", [ValueError("too large to read back"), OSError(28, "No space left on device")],
                         ids=["too_large", "disk"])
def test_f4_a_finished_job_whose_end_cannot_be_written_keeps_its_result(project_area, monkeypatch, error):
    seen = []
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(seen=seen))
    real = fab._write_state

    def refuses(area, state):
        if state["runs"] and state["runs"][-1].get("ended") is True:
            raise error
        return real(area, state)
    with monkeypatch.context() as failing:
        failing.setattr(fab, "_write_state", refuses)
        result = run()  # First build: the error went up, a failed step, though AR had taken the job's work.
    assert "Files AR took into the project copy" in result.content
    row, = _runs(project_area)
    assert row["ended"] is False and _markers(project_area) == [], "no end in the record, and nobody holds the run"
    assert "included" in json.loads((Path(row["records"]) / fab.CAPTURE_RECORD).read_text())
    # The step's next start closes the row, and carries on like after a finished job: sw24 (B), on a fresh copy.
    run()
    old, new = _runs(project_area)
    assert (old["ended"], old["stopped_by"], old.get("work_in_project")) == (True, fab.END_UNRECORDED, True)
    assert new["ok"] is True and seen[1]["copy"] != seen[0]["copy"]


def test_f4_a_capture_list_that_cannot_be_written_does_not_fail_the_step(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    monkeypatch.setattr(fab, "CAPTURE_RECORD", "no-such-folder/capture.json")
    result = run()  # First build: FileNotFoundError out of the step, after the work was taken.
    row, = _runs(project_area)
    assert "Files AR took" in result.content and row["ok"] is True and row["ended"] is True


# --- F5: markers ----------------------------------------------------------------------------------------------------------------

def _running(root):
    folder = root / "state" / "cli-jobs" / "running"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@POSIX
def test_f5_the_start_scan_never_takes_a_part_file_between_its_making_and_its_locking(project_area, monkeypatch):
    folder = _running(project_area)
    marker = folder / "aaaa-bbbb-run-1-12345678.json"
    made, scanned, real_flock, got = threading.Event(), threading.Event(), fab._flock, []

    def slow_flock(handle):
        if threading.current_thread().name == "job-start" and not made.is_set():
            # The job's start, after its part file is made and written and before it is locked. The file is made
            # to look old, so the 60 seconds are no guard here.
            old = time.time() - 2 * fab.PART_GRACE_SECONDS
            os.utime(handle.name, (old, old))
            made.set()
            scanned.wait(1.5)
        return real_flock(handle)
    monkeypatch.setattr(fab, "_flock", slow_flock)
    released, real_release = [], fab._release
    monkeypatch.setattr(fab, "_release", lambda path, claim: released.append(Path(path).name) or real_release(
        path, claim))

    def start():
        try:
            got.append(fab._whole_marker(marker, json.dumps({"area": str(project_area / "x" / "y")})))
        except BaseException as error:
            got.append(error)
    job = threading.Thread(target=start, name="job-start")
    job.start()
    assert made.wait(10)
    fab.recover_interrupted_jobs(folder.parent)  # AR's start scan, on its own thread in AR.
    scanned.set()
    job.join(10)
    # First build: the scan took the part file's lock and removed it, and the job's start failed.
    assert got and not isinstance(got[0], BaseException) and got[0] is not None, got
    assert marker.exists() and [path.name for path in folder.iterdir() if path.name.endswith(".part")] == []
    # And the scan never touched the file the job was making (without the lock it removes it, and the job's start
    # is saved only by its fallback).
    assert released == [], released
    got[0].close()


@POSIX
def test_f5_with_no_hard_links_a_marker_another_job_made_is_never_replaced(project_area, monkeypatch):
    folder = _running(project_area)
    marker = folder / "aaaa-bbbb-run-1-12345678.json"

    def no_links(source, target):
        # Hard links are refused here; and at this very moment another job makes its marker under that name.
        Path(target).write_text('{"area": "/the/other/job"}')
        raise PermissionError("no hard links on this filesystem")
    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os.path, "lexists", lambda path: False)  # A look that is already out of date.
    assert fab._whole_marker(marker, '{"area": "/this/job"}') is None
    # First build: the rename put this job's marker in the other's place.
    assert marker.read_text() == '{"area": "/the/other/job"}'
    assert [path.name for path in folder.iterdir()] == [marker.name]


@POSIX
def test_f5_with_no_hard_links_a_free_name_is_still_taken_whole_and_locked(project_area, monkeypatch):
    folder = _running(project_area)
    marker = folder / "aaaa-bbbb-run-2-12345678.json"

    def no_links(source, target):
        raise PermissionError("no hard links on this filesystem")
    monkeypatch.setattr(os, "link", no_links)
    claim = fab._whole_marker(marker, '{"area": "/this/job"}')
    assert claim is not None and marker.read_text() == '{"area": "/this/job"}'
    assert fab._claim(marker, create=False) is None, "this process's start holds it"
    assert fab._whole_marker(marker, '{"area": "/a/third"}') is None
    claim.close()
    assert [path.name for path in folder.iterdir()] == [marker.name]


# --- F6: scratch folders ----------------------------------------------------------------------------------------------------------

def test_f6_scratch_folders_that_cannot_be_removed_do_not_hide_the_others(project_area, monkeypatch):
    area = _area(project_area)
    area.mkdir(parents=True)
    names = [f"recover-3-{n:08x}" for n in range(70)]
    for name in names:
        (area / name).mkdir()
    stuck, real = set(names[:64]), shutil.rmtree
    monkeypatch.setattr(shutil, "rmtree", lambda path, *more, **values: None if Path(path).name in stuck else real(
        path, *more, **values))
    fab._remove_old_scratch(area, 3)
    # First build: all 70 were still there: only the first 64 by name were ever tried.
    assert sorted(path.name for path in area.iterdir()) == sorted(stuck)


def test_f6_the_work_is_bounded_by_time(project_area, monkeypatch):
    area = _area(project_area)
    area.mkdir(parents=True)
    for n in range(30):
        (area / f"recover-3-{n:08x}").mkdir()
    monkeypatch.setattr(fab, "SCRATCH_REMOVAL_SECONDS", 0.0)
    fab._remove_old_scratch(area, 3)
    assert len(list(area.iterdir())) == 30, "no time: nothing is tried, and the rest waits for the next recovery"


# --- F7: lines dropped during the reader's last drain -------------------------------------------------------------------------------

FLOOD = 400
FLOODING = CLI + r'''
if scenario == "flood_then_exit":   # One line, then more lines than AR's capture holds, then an error exit.
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "hold this line"}})
    for n in range(''' + str(FLOOD) + r'''):
        out(type="flood", n=n, pad="x" * 80)
    sys.exit(3)
'''


@SANDBOX
def test_real_child_f7_lines_dropped_in_the_reader_s_last_drain_are_told_after_an_error_exit(stand_in, monkeypatch):
    stand_in.fake.write_text(FLOODING.format(python=sys.executable))
    monkeypatch.setattr(native_cli_provider, "MAX_NATIVE_CLI_STDOUT_BYTES", 4096)
    # The reader is held on the first line, so the flood is read after the process loop's last look.
    held = _hold_reader(monkeypatch, b"hold this line")
    codex, flood, told, first = cli_job_runner.PARSERS["codex"], [], [], []

    def parser(document, watch, steps):
        if "hold this line" in json.dumps(document):
            first.append(1)
        if document.get("type") == "flood":
            flood.append(document["n"])
        if document.get("type") == "ar.line_dropped":
            told.append(document.get("count"))
        return codex(document, watch, steps)
    monkeypatch.setitem(cli_job_runner.PARSERS, "codex", parser)
    run, _ = _real(stand_in, monkeypatch)
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="flood_then_exit")
    assert stopped.value.code == "cli_exit_error" and len(held) == 1
    # First build: no "lines dropped" line at all; the lines that went were told to nobody.
    assert told and all(type(count) is int and count > 0 for count in told), told
    # Every line that went is in the count: the flood's lines that were not handed over, and the held line itself
    # when it went with them.
    assert 0 < len(flood) < FLOOD and sum(told) == FLOOD - len(flood) + (0 if first else 1), (len(flood), told, first)
    assert flood == list(range(FLOOD - len(flood), FLOOD)), "the newest lines are the ones kept, in order"


# --- F8: a finished job whose work was already in the project ------------------------------------------------------------------------

def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _real_capture_into(root, setter, source):
    """AR's own capture(), writing into root/tree through stand-ins of the project store's two calls that keep its
    rule: a write names the content it replaces and is refused when that is not what is there. Each write is noted
    in root/writes.jsonl. `source`: "project_copy" makes the job's copy from that same tree (AR's own project copy);
    "git" from the person's repository, root/project."""
    from agent_rocko import workspace_file_edits
    tree = Path(root) / "tree"

    def read_file(authority, fabric, experiment_id, path, *, principal_id):
        target = tree / path
        if not target.is_file():
            return {"exists": False, "sha256": None, "content": None}
        text = target.read_text(encoding="utf-8")
        return {"exists": True, "sha256": _sha(text), "content": text}

    def write_file(authority, fabric, experiment_id, path, *, principal_id, expected_sha256, content):
        if read_file(authority, fabric, experiment_id, path, principal_id=principal_id)["sha256"] != expected_sha256:
            raise RuntimeError("WorkspaceExperimentConflict: the file is not what the write expected")
        with open(Path(root) / "writes.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps({"path": path, "content": content}) + "\n")
        if content is None:
            (tree / path).unlink()
            return {"sha256": None}
        (tree / path).write_text(content, encoding="utf-8")
        return {"sha256": _sha(content)}
    setter(workspace_file_edits, "read_file", read_file)
    setter(workspace_file_edits, "write_file", write_file)
    setter(fab, "capture", REAL_CAPTURE)
    # sw24: the stand-in store's project copy is `tree`, and every job copy's base holds it.
    setter(fab, "_project_lay", lambda *args: cli_job_runner.ProjectLay(root=tree, known=frozenset({"app.py"})))
    if source == "project_copy":
        setter(fab, "_project_source", lambda authority, experiment_id: (tree, "project_copy"))


OPEN_TASK = {"open": True, "options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}}


def _f9_capture(case):
    """F9: AR's real capture of an open task (every file the job changed is taken), which hangs at one point:
    "before_any": after the "capture started" note and before any file; "after_all": after every file and before
    capture.json is written; None: nowhere. ("after_some" hangs in the store's second write: child_main.)"""
    def capture(fabric, **values):
        if case == "before_any":
            time.sleep(3600)
        taken = REAL_CAPTURE(fabric, **{**values, "workspace_task": OPEN_TASK})
        if case == "after_all":
            time.sleep(3600)
        return taken
    return capture


def child_main(tmp, root, fake, source, case="end_not_written"):
    """The AR process of the F8 and F9 tests: a real workflow under the runtime's own dispatcher, step wa an
    own-tools job with the stand-in CLI as a real child. The job finishes, AR's real capture takes its work into
    the project, and AR hangs: before it writes the run's end (F8), or at one point of the capture (F9). It never
    returns: the test ends it with SIGKILL."""
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    scenario = _open(tmp, create=True, host_only=True)
    runtime = BoundedWorkflowRuntime(scenario.controller, max_active=1)

    def setter(target, name, value):
        setattr(target, name, value)
    run, _ = _job_seam(root, fake, setter)
    _real_capture_into(root, setter, source)
    scenario.controller._job_steps = lambda config: [("wa", "exp-1")]
    fab._end_run = lambda *values, **more: time.sleep(3600)
    if case != "end_not_written":
        from agent_rocko import workspace_file_edits
        fab.capture = _f9_capture(case)
        if case == "after_some":
            real_write, written = workspace_file_edits.write_file, []

            def second_write_hangs(*values, **more):
                if written:
                    time.sleep(3600)
                written.append(1)
                return real_write(*values, **more)
            workspace_file_edits.write_file = second_write_hangs

    def wa(request):
        run(request, "new_steps:1" if case == "end_not_written" else "two_files")
        time.sleep(3600)
    _own_tools(scenario, wa, setter)
    _create(scenario)
    runtime.start()
    runtime.submit(WORKFLOW, "run-one")
    time.sleep(3600)


def _captured_row(stand_in):
    state = stand_in.root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-wa") / "state.json"
    if not state.exists():
        return None
    rows = json.loads(state.read_text())["runs"]
    # Its work is in the project (the store's stand-in noted the write), and its row has no end.
    if not rows or rows[0]["ended"] is not False or not (stand_in.root / "writes.jsonl").exists():
        return None
    return rows[0]


@SANDBOX
@pytest.mark.parametrize("source", ["project_copy", "git"])
def test_real_child_f8_a_finished_job_whose_work_ar_had_taken_runs_again_without_applying_it_twice(
        tmp_path, stand_in, monkeypatch, source):
    tree = stand_in.root / "tree"
    tree.mkdir()
    (tree / "app.py").write_text("print('one')\n")
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_step5_audit_review_fixes import child_main; "
            "child_main(*sys.argv[1:])" % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(stand_in.root), str(stand_in.fake), source],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        def check():
            if ar.poll() is not None:
                raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
            return _captured_row(stand_in)
        row = _until(check, 120, "the job to have finished and its work to be in the project")
        time.sleep(0.5)
        os.kill(ar.pid, signal.SIGKILL)
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "no job process to be left")
    assert (tree / "app.py").read_text() == "print('two')\n", "AR had taken the job's work before it ended"
    assert row["ended"] is False and len(_markers(stand_in.root)) == 1
    # A new AR start over the same stores, with the same real capture.
    real_seam = restarts._job_seam

    def seam(root, fake, setter, host_only=True):
        made = real_seam(root, fake, setter, host_only=host_only)
        _real_capture_into(root, setter, source)
        return made
    monkeypatch.setattr(restarts, "_job_seam", seam)
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"), "job")
    # First build, project_copy: ("blocked", ...): the kept patch was put on a fresh copy of a project that already
    # held it, the project had "changed since the first job", and the step stopped.
    assert again.result["status"] == "accepted", again.result["reason"]
    old, new = _rows(stand_in)
    assert (old["code"], old["stopped_by"], old.get("work_in_project")) == (
        "cli_job_interrupted", "result_not_saved", True)
    given, = again.seen
    assert given["copy"] != Path(old["copy"]), "sw24 (B): a fresh copy of the project, which holds the taken work"
    assert new["ok"] is True and "started with: print('two')" in new["handoff"]
    # The same project content, and nothing applied twice: each write replaced the whole of app.py with the same
    # text, and the second one named that text as what it replaced (it was not refused).
    assert (tree / "app.py").read_text() == "print('two')\n" and sorted(path.name for path in tree.iterdir()) == [
        "app.py"]
    writes = [json.loads(line) for line in (stand_in.root / "writes.jsonl").read_text().splitlines()]
    assert writes == [{"path": "app.py", "content": "print('two')\n"}] * len(writes) and 1 <= len(writes) <= 2
    assert _markers(stand_in.root) == []


# --- F9: AR's process ended during the capture ----------------------------------------------------------------------------------

TWO_FILES = CLI + r'''
if scenario == "two_files":       # app.py is changed above; a second file is made, and the job ends well.
    open("b.py", "w").write("print('b')\n")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "two files done"}})
    sys.exit(0)
'''


def _writes(stand_in):
    path = stand_in.root / "writes.jsonl"
    return [json.loads(line)["path"] for line in path.read_text().splitlines()] if path.exists() else []


@SANDBOX
@pytest.mark.parametrize("case, taken", [("before_any", []), ("after_some", ["app.py"]),
                                         ("after_all", ["app.py", "b.py"])])
def test_real_child_f9_ar_ended_during_the_capture_and_the_rerun_finishes_it_and_starts_from_the_project(
        tmp_path, stand_in, monkeypatch, case, taken):
    stand_in.fake.write_text(TWO_FILES.format(python=sys.executable))
    tree = stand_in.root / "tree"
    tree.mkdir()
    (tree / "app.py").write_text("print('one')\n")
    here = Path(__file__).resolve()
    code = ("import sys; sys.path[:0] = [%r, %r]; "
            "from tests.foundation.test_step5_audit_review_fixes import child_main; "
            "child_main(*sys.argv[1:])" % (str(here.parents[2]), str(Path(fab.__file__).resolve().parents[1])))
    ar = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(stand_in.root), str(stand_in.fake),
                           "project_copy", case], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def at_the_point():
        if ar.poll() is not None:
            raise AssertionError("the AR process ended early: " + ar.stderr.read().decode()[-3000:])
        state = stand_in.root / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-wa") / "state.json"
        rows = json.loads(state.read_text())["runs"] if state.exists() else []
        if not rows or not (Path(rows[0]["records"]) / "job.json").exists() or _writes(stand_in) != taken:
            return None
        return rows[0]
    try:
        row = _until(at_the_point, 120, "the capture to reach its point")
        time.sleep(1.0)  # Whatever comes right after that point (the note, a write's own end) is done.
        os.kill(ar.pid, signal.SIGKILL)
        ar.wait()
    finally:
        if ar.poll() is None:
            ar.kill()
    _until(lambda: not _job_processes(stand_in.fake), 15, "no job process to be left")
    records = Path(row["records"])
    assert row["ended"] is False and _writes(stand_in) == taken
    # Before F9: no capture.json at any of the three points, so nothing told the next start about the capture.
    assert not (records / "capture.json").exists() and (records / fab.CAPTURE_STARTED).exists()
    real_seam = restarts._job_seam

    def seam(root, fake, setter, host_only=True):
        made = real_seam(root, fake, setter, host_only=host_only)
        _real_capture_into(root, setter, "project_copy")
        setter(fab, "capture", _f9_capture(None))
        return made
    monkeypatch.setattr(restarts, "_job_seam", seam)
    again = _start_again(tmp_path, stand_in, monkeypatch, lambda run, request: run(request, "report"), "job")
    # Before F9, after_some and after_all: "blocked" (the project had "changed since the first job").
    assert again.result["status"] == "accepted", again.result["reason"]
    old, new = _rows(stand_in)
    assert (old["stopped_by"], old.get("work_in_project")) == ("result_not_saved", True)
    given, = again.seen
    # sw24: the cut-short capture is finished from the kept copy, then a fresh copy holds the whole of it.
    assert given["copy"] != Path(old["copy"]) and new["ok"] is True
    assert (Path(old["records"]) / fab.CAPTURE_RECORD).exists()
    assert {path.name: path.read_text() for path in tree.iterdir()} == {
        "app.py": "print('two')\n", "b.py": "print('b')\n"}, "the same project content in each case"
    assert _markers(stand_in.root) == []


def test_f9_a_note_that_cannot_be_written_does_not_stop_the_capture(project_area, monkeypatch):
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    monkeypatch.setattr(fab, "CAPTURE_STARTED", "no-such-folder/capture-started.json")
    result = run()
    row, = _runs(project_area)
    assert "Files AR took" in result.content and row["ok"] is True and row["ended"] is True
    assert (Path(row["records"]) / fab.CAPTURE_RECORD).exists()


def test_f9_the_note_alone_says_the_work_may_be_in_the_project(tmp_path):
    records = tmp_path / "records"
    records.mkdir()
    assert fab._work_in_project({"records": str(records)}) is False
    (records / fab.CAPTURE_STARTED).write_text("{}")
    assert fab._work_in_project({"records": str(records)}) is True
    (records / fab.CAPTURE_STARTED).unlink()
    (records / fab.CAPTURE_STARTED).mkdir()  # Not a file: no note.
    assert fab._work_in_project({"records": str(records)}) is False and fab._work_in_project({}) is False

