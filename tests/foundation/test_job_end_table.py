"""Source321a (baby step 5, build 4): every way an own-tools job ends other than "ok", in one table, each proven.

TABLE below is the list. It is checked against the code (every reason word the watch, the parsers, the cancel causes
and the fabric can give has a row, and every row's word exists there), and each row names the test that proves it.
A row proven here is proven with the stand-in CLI as a real child process in the real job sandbox, through AR's own
worker step (run_worker: its area, record, copy, the job runner, the watch, the diff step), and asserts the same five
things: the reason word, the lead's plain words, the work kept (the patch holds the file the job wrote before the
stop), the private folder gone, the row written. What the workflow does next is read from the real error through the
one table every step uses (failure_action).

The second part is the leftover private folder: one that could not be removed is tried again at AR's next start.
Every "login" here is a stand-in file a test writes itself. No test opens or reads a real login file.
"""
from __future__ import annotations

import ast
import contextlib
import errno
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_rocko import cli_job_fabric as fab
from agent_rocko import cli_job_runner, cli_job_watch, model_cancellation, native_cli_provider, step_lease
from agent_rocko import model_call_record as record
from agent_rocko.cli_job_runner import JobSettings
from agent_rocko.cli_job_sandbox import LOGIN_FILES
from agent_rocko.cli_job_watch import JobLimits
from agent_rocko.provider_failure_receipts import capture_provider_failure
from agent_rocko.workflow_failure_recovery import failure_action
from .test_cli_job_live_checks import _five_jobs
from .test_job_stop_keeps_work import (  # noqa: F401  (the fixtures are used by name)
    CLI, POSIX, _adapter, _fake_job, _fresh_lock_proof, _markers, _runs, _seam, project_area)
from .test_job_vouched_limit import SANDBOX
from .test_login_back_after_restart import (  # noqa: F401
    MEANWHILE, REFRESHED, _kill_mid_job, _login_route, copied)

PATCH = "its changes so far are kept as a patch (1 file changed)"
NO_CHANGE = "nothing to keep (it had changed no file)"
NO_JOB = "no job ran, so there is nothing to keep"
HERE = "tests/foundation/test_job_end_table.py"
KEEPS = "tests/foundation/test_job_stop_keeps_work.py"
NEW = "tests/foundation/test_host_fault_stops_and_report_counts.py"
REC = "tests/foundation/test_job_record_whole_bounded_and_truthful.py"
REAL = HERE + "::test_real_child_each_ending_says_why_keeps_the_work_and_leaves_no_private_folder"
TOOLS = HERE + "::test_a_job_that_refuses_its_tool_settings_or_leaves_its_tool_boundary_ends_with_its_own_stop"


def _line(**document):
    return json.dumps(document)


RECONNECT = "||".join(_line(type="error", message=f"Reconnecting... {n}/5 (stream disconnected before completion)")
                      for n in (1, 2, 3))

# word: the reason word in the run's row (stopped_by, or the code when a stop has no word of its own).
# next: what the step does after it: "retry" the same route, "fallback" the next route, "stop".
# real: how the stand-in CLI is made to end that way here (prompt, limits, setup); None when `proof` is elsewhere.
TABLE = [
    # --- the watch's own stops (cli_job_watch.py) -------------------------------------------------------------------
    dict(word="looping", code="job_looping", words="it repeated the same step with the same result", kept=PATCH,
         next="fallback", proof=REAL, real=dict(prompt="loops")),
    dict(word="waiting_for_input", code="job_waiting_input", words="it was waiting for input nobody could give",
         kept=PATCH, next="fallback", proof=REAL, real=dict(prompt="asks")),
    dict(word="retrying", code="provider_unavailable", words="it could not reach its model", kept=PATCH,
         next="fallback", proof=REAL, real=dict(prompt="says:" + RECONNECT)),
    dict(word="never_connected", code="provider_unavailable", words="it never connected to its model", kept=PATCH,
         next="fallback", proof=REAL, real=dict(prompt="waits", limits=dict(never_connected_seconds=6.0))),
    dict(word="connection_gone", code="provider_unavailable", words="its connection to its model was gone",
         kept=PATCH, next="fallback", proof=REAL, real=dict(prompt="gone", setup="local_upstream")),
    dict(word="no_progress", code="timeout", words="it made no progress", kept=PATCH, next="retry", proof=REAL,
         real=dict(prompt="flat")),
    dict(word="nothing_new", code="timeout",
         words="it was busy but did nothing new for 60 seconds (this route's window from its first jobs)",
         kept=PATCH, next="retry", proof=REAL, real=dict(prompt="thinks", setup="learned")),
    dict(word="long_command", code="timeout",
         words="its commands kept working for 30 seconds without one new result", kept=PATCH, next="retry",
         proof=REAL, real=dict(prompt="busy", limits=dict(command_seconds=30.0))),
    # Source327a (item 2): a job that is alive renews its ceiling, outside a step as inside one, so a real child that
    # thinks no longer ends here (the window ends it: the row above). The ceiling ends only a job that had gone quiet
    # for the whole no-progress limit when it fell due; that is proven on the watch itself.
    dict(word="job_ceiling", code="timeout", words="it reached the job's time ceiling", kept=PATCH, next="retry",
         proof="tests/foundation/test_job_vouched_limit.py"
               "::test_a_job_that_went_quiet_at_its_ceiling_is_stopped_for_the_ceiling_not_as_nothing_new", real=None),
    dict(word="lease_end", code="timeout", words="its resource lease could not be extended", kept=PATCH,
         next="retry", proof=REAL, real=dict(prompt="thinks", setup="lease")),
    dict(word="learned_quiet", code="timeout", words="its model went quiet for longer than this route's learned limit",
         kept=PATCH, next="retry", proof=HERE + "::test_the_learned_quiet_stop_never_runs_on_the_live_path",
         real=None),
    # --- what the CLI itself reported (the parsers in cli_job_runner.py) -------------------------------------------
    dict(word="rate_limited", code="provider_rate_limited", words="its provider said the rate limit was reached",
         kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="error", code="rate_limit_exceeded"))),
    dict(word="signed_out", code="provider_account_unavailable",
         words="its CLI was not signed in, or its sign-in was refused", kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="error", code="invalid_api_key"))),
    dict(word="quota", code="provider_account_unavailable", words="its provider reported a billing or quota problem",
         kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="error", code="insufficient_quota"))),
    dict(word="context_full", code="context_budget_exhausted",
         words="its conversation no longer fit the model's context window", kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="turn.failed", error={
             "message": "Your input exceeds the context window: maximum context length"}))),
    dict(word="model_unavailable", code="provider_failed", words="its provider did not have the model it asked for",
         kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="error", code="model_not_found"))),
    dict(word="provider_failed", code="provider_failed", words="its provider reported a failed turn", kept=PATCH,
         next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="turn.failed", error={"message": "the turn did not finish"}))),
    dict(word="approval_requested", code="job_waiting_input", words="it asked for an approval nobody could give",
         kept=PATCH, next="fallback", proof=REAL,
         real=dict(prompt="says:" + _line(type="exec_approval_request", command="rm -rf /"))),
    dict(word="model_access_refused", code="provider_failed",
         words="its provider refused it access to the model it asked for", kept=PATCH, next="fallback",
         proof="tests/foundation/test_cli_job_parsers.py"
               "::test_provider_only_confirms_access_refusal_with_model_specific_evidence", real=None),
    # --- the CLI's own tools and AR's tool server in a job (60588d5 / 06ccab4) -----------------------------------------
    dict(word="config_refused", code="cli_job_failed", words="its CLI refused the job's tool settings", kept=PATCH,
         next="fallback", proof=TOOLS, real=None),
    dict(word="disallowed_tool", code="cli_tool_boundary",
         words="its CLI used a tool or did something this job does not allow", kept=PATCH, next="fallback",
         proof=TOOLS, real=None),
    dict(word="second_agent", code="cli_tool_boundary", words="it tried to start a second agent, which a job may not do",
         kept=PATCH, next="fallback",
         proof="tests/foundation/test_cli_job_watch_second_agent.py::test_second_claude_cli_fails_closed_with_second_agent",
         real=None),
    dict(word="bridge_refused", code="cli_tool_bridge_unavailable", words="its CLI refused AR's tool server",
         kept=PATCH, next="fallback",
         proof="tests/foundation/test_worker_startup.py::test_discovery_clock_spans_cold_import_then_bounds_vendor",
         real=None),
    dict(word="response_before_list", code="cli_tool_bridge_unavailable",
         words="its CLI began answering before AR had given it its tools", kept=PATCH, next="fallback",
         proof="tests/foundation/test_account_toolsets.py"
               "::test_cli_that_ignores_the_server_falls_back_on_its_own_route", real=None),
    # --- a signal ended it (model_cancellation.CANCEL_CAUSES) -------------------------------------------------------
    dict(word="user_cancelled", code="cancelled", words="the person pressed Stop", kept=PATCH, next="stop",
         proof=REAL, real=dict(prompt="thinks", setup="signal")),
    dict(word="workflow_deadline", code="cancelled", words="the workflow's time limit ended it", kept=PATCH,
         next="stop", proof=REAL, real=dict(prompt="thinks", setup="signal")),
    dict(word="application_deadline", code="cancelled", words="the request's time limit ended it", kept=PATCH,
         next="stop", proof=REAL, real=dict(prompt="thinks", setup="signal")),
    dict(word="host_stopping", code="cancelled", words="AR was stopping", kept=PATCH, next="stop", proof=REAL,
         real=dict(prompt="thinks", setup="signal")),
    dict(word="caller_cancelled", code="cancelled", words="its caller was cancelled", kept=PATCH, next="stop",
         proof=REAL, real=dict(prompt="thinks", setup="signal")),
    # Any other signal: one whose cause is none of the named ones.
    dict(word="cancelled", code="cancelled", words="it was cancelled", kept=PATCH, next="stop", proof=REAL,
         real=dict(prompt="thinks", setup="signal")),
    # --- the CLI's process ---------------------------------------------------------------------------------------------
    dict(word="cli_exit_error", code="cli_exit_error", words="the CLI ended with an error", kept=PATCH,
         next="fallback", proof=REAL, real=dict(prompt="exits")),
    dict(word="cli_io_failed", code="cli_io_failed", words="AR could not pass the CLI its input or read its output",
         kept=PATCH, next="fallback", proof=None, real=None),
    *[dict(word=code, code=code, words=words, kept=NO_CHANGE, next=nxt,
           proof=HERE + "::test_a_cli_whose_process_cannot_be_started_ends_the_run_with_its_own_words", real=None)
      for code, words, nxt in (("cli_not_found", "the CLI's program was not found", "fallback"),
                               ("cli_permission_denied", "AR was not allowed to start the CLI", "fallback"),
                               ("cli_start_busy", "the system was too busy to start the CLI", "retry"),
                               ("cli_start_failed", "the CLI could not be started", "retry"))],
    # --- AR's own ends (cli_job_fabric.py, cli_job_runner.py) -------------------------------------------------------
    dict(word="cli_job_capture_failed", code="cli_job_capture_failed",
         words="it finished, but AR could not take what it changed into the project",
         kept="nothing was kept: the step that reads the job's changes failed", next="fallback", proof=REAL,
         real=dict(prompt="breaks_git")),
    dict(word="cli_job_copy_failed", code="cli_job_copy_failed", words="AR could not prepare its copy of the project",
         kept=NO_JOB, next="fallback",
         proof=KEEPS + "::test_a_step_that_stops_before_a_job_runs_keeps_its_name_and_is_said", real=None),
    dict(word="cli_job_failed", code="cli_job_failed", words="the CLI job could not run", kept=NO_JOB,
         next="fallback", proof=KEEPS + "::test_a_step_that_stops_before_a_job_runs_keeps_its_name_and_is_said",
         real=None),
    dict(word="cli_job_project_changed", code="cli_job_project_changed",
         words="the project changed since the first job, so its work could not be carried on", kept=NO_JOB,
         next="stop",
         proof=KEEPS + "::test_real_child_in_a_workflow_a_changed_project_takes_the_kept_work_and_the_step_finishes",
         real=None),
    dict(word="cli_sandbox_unavailable", code="cli_sandbox_unavailable",
         words="it could not be contained here, so it was not run", kept=NO_JOB, next="fallback",
         proof=KEEPS + "::test_in_a_workflow_a_job_one_route_cannot_contain_keeps_its_name_and_moves_to_the_next_route",
         real=None),
    dict(word="end_failed", code="cli_job_failed", words="it ran, but AR could not finish the job's end", kept=PATCH,
         next="fallback",
         proof=KEEPS + "::test_real_child_a_failure_in_ar_after_the_cli_ran_keeps_the_run_and_the_work", real=None),
    dict(word="end_not_recorded", code="cli_job_failed", words="AR could not record how it ended", kept=PATCH,
         next="fallback",
         proof=KEEPS + "::test_a_finished_job_whose_end_could_not_be_written_is_never_taken_for_an_interrupted_one",
         real=None),
    dict(word="ar_restarted", code="cli_job_interrupted", words="AR restarted while it was running", kept=PATCH,
         next="retry",
         proof=KEEPS + "::test_real_child_ar_s_process_is_killed_mid_job_and_the_next_start_recovers_the_run",
         real=None),
    # Source327a (item 11): the job had finished; AR's process ended before the step's result was saved.
    dict(word="result_not_saved", code="cli_job_interrupted",
         words="it had finished, but AR restarted before its step's result was saved", kept=PATCH, next="retry",
         proof=REC + "::test_real_child_a_job_that_had_finished_when_ar_was_killed_is_not_recorded_as_interrupted"
                     "_while_running", real=None),
    # Source327a (item 9): a fault proven to be AR's own machine's (a full disk or a like one).
    dict(word="cli_job_host_failed", code="cli_job_host_failed",
         words="AR's own machine could not do its part (a full disk or a like fault), so no other route was tried",
         kept=NO_JOB, next="stop",
         proof=NEW + "::test_a_full_disk_does_not_send_the_step_through_the_backup_routes", real=None),
    dict(word="review_contract_invalid", code="review_contract_invalid",
         words="its judgment could not be read, twice", kept="nothing to keep (a review changes no file)",
         next="fallback", proof=HERE + "::test_real_child_a_review_that_stops_keeps_nothing_and_leaves_no_folder",
         real=None),
    # way2-2 fix 3: the host refused a self-build author job's finished work; the step stops, no other route.
    dict(word="self_build_job_refused", code="self_build_job_refused",
         words="AR did not take the self-build author's work, so no candidate was sealed and no other route was tried",
         kept="nothing to keep (it had changed no file)", next="stop",
         proof="tests/foundation/test_way2_step2_author.py::test_a_new_capability_id_is_a_gap_and_an_implemented_one_is_"
               "refused_by_the_graph_alone", real=None),    # sbfix1 (1): the self-build author's job ended well but changed no file; the next login may take the step.
    dict(word="author_no_change", code="author_no_change",
         words="the self-build author's job changed no file of AR's source, so there was nothing to seal; another "
               "login may take the step",
         kept=NO_CHANGE, next="fallback",
         proof="tests/foundation/test_sbfix1_author_limits.py::test_an_author_job_that_changed_nothing_ends_not_ok_with_its_code_and_another_login_"
               "may_take_it", real=None),
    # sbfix1 (3): the request's self-build candidate limit is used up; every route would be refused the same way.
    dict(word="candidate_limit_reached", code="candidate_limit_reached",
         words="this request's self-build candidate limit is used up, so no candidate was sealed",
         kept=NO_CHANGE, next="stop",
         proof="tests/foundation/test_sbfix1_author_limits.py::test_the_limit_has_its_own_code_its_setting_s_name_and_the_number", real=None),
]
BY_WORD = {row["word"]: row for row in TABLE}

END_CLI = CLI + r'''
if scenario == "says":            # Prints the lines it was given, as its CLI would, then waits.
    for line in count.split("||"):
        print(line, flush=True)
    time.sleep(600)
if scenario == "waits":           # Alive and silent: not one line, not one connection.
    time.sleep(600)
if scenario in ("flat", "busy"):  # One open step whose command does nothing (flat) or works (busy), for ever.
    out(type="item.started", item={{"id": "t", "type": "command_execution", "command": scenario}})
    subprocess.run(["sleep", "600"] if scenario == "flat" else [sys.executable, "-I", "-c", "while True: pass"])
if scenario == "gone":            # Reaches the proxy, then its connection closes and nothing else happens.
    import socket
    sock = socket.create_connection(("127.0.0.1", 3128))
    sock.sendall(b"CONNECT {UPSTREAM}:443 HTTP/1.1\r\nHost: {UPSTREAM}:443\r\n\r\n")
    sock.recv(100)
    think()
    time.sleep(3)
    sock.close()
    time.sleep(600)
if scenario == "exits":           # Its process ends with an error and no word of why.
    sys.exit(3)
if scenario == "loud":            # More on its error output than AR keeps of it.
    for n in range(40):
        sys.stderr.write(f"{{n:02d}}" + "x" * (64 * 1024 - 3) + "\n")
        sys.stderr.flush()
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done, loudly"}})
    sys.exit(0)
if scenario == "breaks_git":      # Finishes, and leaves a repository AR's own step cannot read.
    open(".git/HEAD", "w").write("nothing git can read\n")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done"}})
    sys.exit(0)
'''


@pytest.fixture
def ends(project_area):
    (project_area / "prog" / "bin").mkdir(parents=True)
    fake = project_area / "prog" / "bin" / "fakecli"
    fake.write_text(END_CLI.format(python=sys.executable, UPSTREAM=UPSTREAM))
    fake.chmod(0o755)
    return SimpleNamespace(root=project_area, fake=fake, adapter=_adapter(fake))


# delfix1: the connection_gone row's model. A public-looking address (the job proxy refuses loopback and private ones)
# that exists only in a network namespace of this test's own: the listener can bind it only there, so nothing here
# can reach a real host, on the mirror or anywhere.
UPSTREAM = "1.2.3.4"


@contextlib.contextmanager
def _own_network():
    """Moves this thread (and the threads it starts: the job's proxy) into a new network namespace with `lo` up and
    UPSTREAM on it as an alias, serves port 443 there (it takes a connection and holds it until the other side
    closes), and moves back to the namespace it came from at the end. Root only, as the job sandbox already is.
    Where the Linux pieces are missing it skips (fcntl is imported here, so the module still collects on Windows)."""
    try:
        import fcntl
    except ImportError:
        pytest.skip("a network namespace of the test's own needs Linux (fcntl)")
    if not (hasattr(os, "unshare") and hasattr(os, "setns") and hasattr(os, "CLONE_NEWNET")
            and os.path.exists("/proc/thread-self/ns/net")):
        pytest.skip("a network namespace of the test's own needs Linux (os.unshare, os.setns)")
    before = os.open("/proc/thread-self/ns/net", os.O_RDONLY)
    os.unshare(os.CLONE_NEWNET)
    listener, server, model = None, None, None
    try:
        control = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        with control:
            # SIOCSIFADDR on the alias lo:1 (127.0.0.1 stays), then SIOCSIFFLAGS: up, loopback, running.
            fcntl.ioctl(control, 0x8916, struct.pack("16sHH4s16s", b"lo:1", socket.AF_INET, 0,
                                                     socket.inet_aton(UPSTREAM), b""))
            fcntl.ioctl(control, 0x8914, struct.pack("16sH22s", b"lo", 0x1 | 0x8 | 0x40, b""))
        listener = socket.create_server((UPSTREAM, 443))
        model = SimpleNamespace(accepted=0, connection=None)

        def serve():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                model.accepted += 1
                model.connection = connection
                with connection:
                    with contextlib.suppress(OSError):
                        while connection.recv(4096):
                            pass
        server = threading.Thread(target=serve, daemon=True)
        server.start()
        yield model
    finally:
        # delfix1 (Codex 2): the server thread ends before the namespace is left: the open connection and the
        # listener are shut (each wakes its blocked call), then the thread is joined.
        if listener is not None:
            for held in (model.connection if model is not None else None, listener):
                if held is not None:
                    with contextlib.suppress(OSError):
                        held.shutdown(socket.SHUT_RDWR)
            listener.close()
        if server is not None:
            server.join(10)
        os.setns(before, os.CLONE_NEWNET)  # Always back, even if the join timed out.
        os.close(before)
    assert server is None or not server.is_alive(), "the upstream's thread did not end"


def _limits(command_seconds=None, **values):
    limits = JobLimits(**{"no_progress_seconds": 60.0, **values})
    if command_seconds is not None:  # Under the setting's own lowest value (10 minutes), to keep the test short.
        object.__setattr__(limits, "command_seconds", command_seconds)
    return limits


class _Signal:
    """A step's signal as the job reads it: set or not, and why."""

    def __init__(self, reason):
        self.reason, self._set = reason, threading.Event()

    def is_set(self):
        return self._set.is_set()


def _set_when_working(root, signal):
    """Sets `signal` once the job has made its edit and its private home (a thread; the job runs on the caller's)."""
    def wait():
        ends_at = time.monotonic() + 60
        while time.monotonic() < ends_at:
            try:
                row = _runs(root)[-1]
                if ((Path(row["copy"]) / "app.py").read_text() == "print('two')\n"
                        and (Path(row["job_root"]) / "home" / ".codex" / "stand-in.json").exists()):
                    time.sleep(3)  # A few lines of its thinking arrive first.
                    signal._set.set()
                    return
            except (OSError, ValueError, IndexError, KeyError):
                pass
            time.sleep(0.2)
    threading.Thread(target=wait, daemon=True).start()


class _RefusingBroker:
    """A lease broker that never renews and has nothing to show: the job runs as far as its lease reaches."""

    def renew(self, **values):
        raise RuntimeError("refused")

    def lease_view(self, lease_id):
        raise RuntimeError("gone")


def _five_things(error, row, expected):
    """What every ending must show. Returns the lead's line."""
    job_root = Path(row["job_root"])
    said = fab.stop_said(row)
    word = expected["word"]
    # 1. The reason word, in the error the step raises and in the run's row.
    assert (error.code, row["code"]) == (expected["code"], expected["code"]), (error.code, row["code"], str(error))
    assert (row["stopped_by"] or row["code"]) == word, row
    # 2. The lead's plain words.
    assert said["reason"] == expected["words"], said
    # 3. The work kept: the patch holds the file the job wrote before the stop.
    assert said["kept"] == expected["kept"], said
    if expected["kept"] == PATCH:
        assert b"print('two')" in Path(row["patch"]).read_bytes()
    # 4. The private folder gone: only the records are left, and nothing says a folder was left.
    assert sorted(path.name for path in job_root.iterdir()) == ["records"], sorted(job_root.iterdir())
    assert not row.get("private_folder_left") and _markers(job_root.parents[4]) == []
    # 5. The row written: ended, with its code, and the job's own record beside it.
    assert (row["ended"], row["ok"]) == (True, False) and type(row["ended_at_ns"]) is int
    assert json.loads((job_root / "records" / "job.json").read_text())["ok"] is (word == "cli_job_capture_failed")
    return said["line"]


def _next(error):
    return {None: "stop"}.get(failure_action(capture_provider_failure(error)),
                              failure_action(capture_provider_failure(error)))


@SANDBOX
@pytest.mark.parametrize("word", [row["word"] for row in TABLE if row["real"]])
def test_real_child_each_ending_says_why_keeps_the_work_and_leaves_no_private_folder(ends, monkeypatch, tmp_path,
                                                                                    word):
    expected = BY_WORD[word]
    real = expected["real"]
    more, setup = {}, real.get("setup")
    if setup == "learned":  # Five finished jobs of this route in a real record: its window is the alive limit, 60 s.
        kept = record.CallRecord(tmp_path / "model-call-record.sqlite3")
        monkeypatch.setattr(record, "_record", kept)
        _five_jobs(kept)
    if setup == "signal":
        more["cancellation"] = _Signal(None if word == "cancelled" else word)
        _set_when_working(ends.root, more["cancellation"])
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits(**real.get("limits", {})))
    upstream = _own_network() if setup == "local_upstream" else contextlib.nullcontext()
    started = time.monotonic()
    with upstream as model, pytest.raises(fab.OwnToolsError) as stopped:
        if setup == "lease":  # The step's lease closes 12 s from now and its broker refuses to renew it.
            lease = step_lease.StepLease(_RefusingBroker(), lease_id="lease-1", fencing_token=1,
                                         owner_instance_id="owner-1",
                                         expires_at_ns=time.time_ns() + step_lease.LEASE_CLOSE_NS + 12 * 10 ** 9)
            with step_lease.bound(lease):
                run(prompt=real["prompt"])
        else:
            run(prompt=real["prompt"], **more)
    assert time.monotonic() - started < 150, "it ended at its own signal, not at a far clock"
    if model is not None:  # delfix1: the proxy really opened the model connection, then it was gone.
        assert model.accepted == 1, model.accepted
    row, = _runs(ends.root)
    line = _five_things(stopped.value, row, expected)
    assert line == (f"The worker job on codex for step edit stopped: {expected['words']}. "
                    f"Kept: {expected['kept']}.")
    assert _next(stopped.value) == expected["next"]
    if word in ("nothing_new", "long_command"):
        assert row["stop_said"] == expected["words"], "the watch worded this stop itself"


# --- the table against the code ------------------------------------------------------------------------------------------

def _source(module):
    return Path(module.__file__).read_text(encoding="utf-8")


def test_the_table_has_a_row_for_every_ending_the_code_can_give_and_no_row_the_code_cannot():
    watch_stops = set(re.findall(r'_stop\("([a-z_]+)",\s*"([a-z_]+)"', _source(cli_job_watch)))
    assert len(watch_stops) == 11, sorted(watch_stops)
    runner = _source(cli_job_runner)
    parser_stops = set(re.findall(r'watch\.failure\("([a-z_]+)",\s*"([a-z_]+)"', runner))
    parser_stops |= set(cli_job_runner.IMMEDIATE.values()) | set(cli_job_runner.CLAUDE_ERRORS.values())
    cancels = {("cancelled", cause) for cause in (*model_cancellation.CANCEL_CAUSES, "cancelled")}
    fabric = _source(fab)
    own = {(code, code) for code in re.findall(r'OwnToolsError\("([a-z_]+)"', fabric)}
    # sbfix1: the self-build author's refusals choose their code (_author_refused's own, or one of two named ones).
    assert 'code: str = "self_build_job_refused"' in fabric
    own |= {(code, code) for code in ("self_build_job_refused", fab.AUTHOR_NO_CHANGE, fab.CANDIDATE_LIMIT_REACHED)}
    own |= {("cli_job_failed", fab.END_FAILED), ("cli_job_failed", fab.END_UNRECORDED),
            (fab.INTERRUPTED, fab.AR_RESTARTED), ("cli_exit_error", "cli_exit_error")}
    # Source327a (items 9, 11): two sites (the copy, the capture) now choose between the machine's code and their
    # own, so their codes are no longer literals in OwnToolsError("..."); each is still named in the fabric's source.
    chosen = {"cli_job_copy_failed", "cli_job_capture_failed"}
    assert all(f'HOST_FAILED if _host_fault(error) else "{code}"' in fabric for code in chosen)
    own |= {(code, code) for code in chosen} | {(fab.HOST_FAILED, fab.HOST_FAILED),
                                                (fab.INTERRUPTED, fab.RESULT_UNSAVED)}
    # What the CLI's process can end with while a job runs (native_cli_provider._run_bounded_process).
    process = {(code, code) for code in ("cli_not_found", "cli_permission_denied", "cli_start_busy",
                                         "cli_start_failed", "cli_io_failed")}
    assert all(f'"{code}"' in _source(native_cli_provider) for code, _ in process)
    in_code = watch_stops | parser_stops | cancels | own | process
    in_table = {(row["code"], row["word"]) for row in TABLE}
    assert in_table == in_code, (sorted(in_code - in_table), sorted(in_table - in_code))
    assert len(TABLE) == len(in_table) == len(BY_WORD), "one row for each"


def test_every_row_has_plain_words_a_known_code_and_a_proof_that_exists():
    from agent_rocko.provider_failure_receipts import PROVIDER_FAILURE_CODES
    root = Path(__file__).resolve().parents[2]
    unproven = []
    for row in TABLE:
        # The words are the fixed ones the lead reads, or (two stops) the watch's own with the real length.
        fixed = fab._REASON_WORDS.get(row["word"])
        assert fixed is not None and not re.fullmatch(r"[a-z_]+", fixed), row["word"]
        if row["word"] not in ("nothing_new", "long_command"):
            assert fab.stop_said({"code": row["code"], "stopped_by": row["word"]})["reason"] == row["words"] == fixed
        assert row["code"] in PROVIDER_FAILURE_CODES, "a code nobody named would be renamed provider_failed"
        assert row["next"] in ("retry", "fallback", "stop")
        if row["proof"] is None:
            unproven.append(row["word"])
            continue
        path, _, name = row["proof"].partition("::")
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        assert name in {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}, row["proof"]
    assert unproven == ["cli_io_failed"], "the one ending with no proof: AR's own pipe to the CLI failing"


def test_what_the_step_does_next_is_the_one_table_s_answer_for_each_row():
    """For the rows proven elsewhere or by no child: the same question the real-child rows ask of their real error."""
    for row in TABLE:
        error = fab.OwnToolsError(row["code"], "x")
        assert _next(error) == row["next"], row["word"]


def _job_on_lines(tmp_path, monkeypatch, line, *, served):
    """run_cli_job itself (its line handler, watch and end) on a Codex job whose process prints `line`. Only the
    sandbox, the proxy and the process are stand-ins. `served`: AR's tool server had already answered a call."""
    job_root = tmp_path / "job"
    (job_root / "tmp").mkdir(parents=True)
    sandbox = Mock()
    sandbox.available.return_value = True
    sandbox.return_value.login_copy_record.return_value = None
    sandbox.return_value.environment.return_value = {}
    sandbox.return_value.bridge_evidence.return_value = {}
    proxy = Mock()
    proxy.signal.return_value = {}
    proxy.hosts, proxy.refusal_counts = {}, {}
    monkeypatch.setattr(cli_job_runner, "JobSandbox", sandbox)
    monkeypatch.setattr(cli_job_runner, "JobProxy", lambda *args, **kwargs: proxy)
    monkeypatch.setattr(cli_job_runner, "proxy_socket_fits", lambda path: True)
    monkeypatch.setattr(cli_job_runner, "read_job_copy_record", lambda copy: {"base": None})
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: "/usr/bin/python3")

    def process(command, *, on_stdout_line, watch=None, **kwargs):
        on_stdout_line(json.dumps(line).encode())
        if watch is not None:
            watch.check()
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"")
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", process)
    adapter = SimpleNamespace(provider_name="codex", executable="/opt/cli", reasoning_effort="medium",
                              service_tier=None, route=SimpleNamespace(model="m", provider_id="codex"),
                              process_group_recovery_supported=True, login_environment_name=None, environment={},
                              note_answering_model=Mock())
    server = Mock()
    server.counts = {"calls": 1}
    return cli_job_runner.run_cli_job(adapter, copy=tmp_path, prompt="hi", job_root=job_root,
                                      settings=JobSettings(internet=False),
                                      job_tools=Mock(return_value=server) if served else None)


@pytest.mark.parametrize("line, word", [
    ({"type": "turn.failed", "error": {"code": "cli_config_refused"}}, "config_refused"),
    ({"type": "turn.failed", "error": {"code": "cli_tool_boundary"}}, "disallowed_tool"),
    ({"type": "item.started", "item": {"id": "c", "type": "collab_tool_call"}}, "disallowed_tool"),
], ids=["config_refused", "boundary_reported", "second_agent_tool"])
def test_a_job_that_refuses_its_tool_settings_or_leaves_its_tool_boundary_ends_with_its_own_stop(
        tmp_path, monkeypatch, line, word):
    expected = BY_WORD[word]
    outcome = _job_on_lines(tmp_path, monkeypatch, line, served=True)
    assert (outcome.ok, outcome.code, outcome.stopped_by) == (False, expected["code"], word)
    assert fab.stop_said({"code": outcome.code, "stopped_by": outcome.stopped_by})["reason"] == expected["words"]
    assert _next(fab.OwnToolsError(outcome.code, "x")) == expected["next"]
    if word == "config_refused":
        # Before AR's tools served anything the same refusal is a tool discovery refusal (the step falls back to
        # AR's own tools), not a job's ending.
        from agent_rocko.cli_job_sandbox import ToolDiscoveryRefused
        with pytest.raises(ToolDiscoveryRefused) as refused:
            _job_on_lines(tmp_path / "unserved", monkeypatch, line, served=False)
        assert refused.value.check == "config_refused"


def test_the_learned_quiet_stop_never_runs_on_the_live_path():
    """Its limit reaches a job only as run_cli_job's `learned`, and nothing in AR passes that: the fabric's four calls
    (the worker's, the reviewer's, way2-2's self-build author's and a read-only step's, run_read_only_step) do not,
    and nothing calls learned_job_gaps, which would read it."""
    calls = [node for node in ast.walk(ast.parse(_source(fab))) if isinstance(node, ast.Call)
             and getattr(node.func, "id", getattr(node.func, "attr", None)) == "run_cli_job"]
    assert len(calls) == 4 and all("learned" not in {keyword.arg for keyword in call.keywords} for call in calls)
    package = Path(fab.__file__).resolve().parent
    callers = [path.name for path in package.glob("*.py")
               if re.search(r"(?<!def )learned_job_gaps\(", path.read_text(encoding="utf-8"))]
    assert callers == [], callers


# An ending somebody could expect that no own-tools job can have, with the test that holds it. Not in TABLE: the code
# has no word for it, because the signal that would give it is never in a job's chain.
NEVER_A_JOB_S_ENDING = [
    dict(word="deadline_exhausted", what="a step's own deadline (the step budget of a mediated turn)",
         why="an own-tools step runs under the workflow's signal, AR's stop and the route owner's stop only; the "
             "step budget is built for the mediated turn's own runner, and the own-tools job is handed the step's "
             "signal, never the budget's",
         proof=HERE + "::test_a_step_s_own_deadline_is_never_in_the_signal_an_own_tools_job_runs_under"),
]


def test_a_step_s_own_deadline_is_never_in_the_signal_an_own_tools_job_runs_under():
    """Question 6 of the review. The step budget (_TaskBudget; its end is "deadline_exhausted") is built in one place,
    the mediated turn's runner. A workflow step's model call is execute_step; for an own-tools step it hands the
    mediated turn its own `native` function, which the mediated turn calls with the composition, the effects and the
    copy only (never a signal). `native` gives run_step_with_toolset and run_native the step's own signal, and
    run_native gives it, as it is, to the fabric's worker or reviewer. Nothing between there and the job (the fabric,
    the CLI route, the job runner) knows a step budget."""
    from agent_rocko import gateway_cli_routes, orchestrator_fabric
    package = Path(fab.__file__).resolve().parent
    built = sorted(path.name for path in package.glob("*.py")
                   if re.search(r"(?<!class )_TaskBudget\(", path.read_text(encoding="utf-8")))
    assert built == ["mediated_model_tools.py"], built
    tree = ast.parse(_source(orchestrator_fabric))

    def function(name, within=tree):
        found, = [node for node in ast.walk(within) if isinstance(node, ast.FunctionDef) and node.name == name]
        return found

    def calls(within, name):
        return [node for node in ast.walk(within) if isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", None)) == name]

    chosen = [keyword.value for node in calls(tree, "execute_borrowed_role")
              for keyword in node.keywords if keyword.arg == "model_execution"]
    assert len(chosen) == 1, "one place runs a workflow step's model call"
    choice, = chosen
    assert isinstance(choice, ast.IfExp) and ast.unparse(choice.test) == "mediated or tools_mode in ('own', 'none')"
    assert (ast.unparse(choice.body), ast.unparse(choice.orelse)) == ("execute_step", "None")
    step = function("execute_step")
    assert "cancellation" in {arg.arg for arg in step.args.kwonlyargs}
    assert not [node for node in ast.walk(step) if isinstance(node, ast.Name) and node.id == "cancellation"
                and isinstance(node.ctx, ast.Store)], "the step's signal is never replaced"
    handed = [keyword.value for node in calls(step, "_execute_mediated_recursive")
              for keyword in node.keywords if keyword.arg == "native_execution"]
    assert [ast.unparse(value) for value in handed] == ["native if tools_mode == 'own' else None"], \
        "an own-tools step hands the mediated turn its own function"
    native = function("native", within=step)
    toolset, = calls(native, "run_step_with_toolset")
    run, signal = toolset.args[5], toolset.args[6]
    assert isinstance(run, ast.Lambda) and ast.unparse(run.body) == (
        "run_native(request, binding, make, effects, cancellation, on_stream_event)")
    assert ast.unparse(signal) == "cancellation", "the toolset step gets the step's signal"
    mediated_turn = function("_execute_mediated_recursive")
    assert [ast.unparse(node) for node in calls(mediated_turn, "native_execution")] == [
        "native_execution(composition, effects, private_copy)"], "the step budget's signal is not handed to it"
    own = function("run_native")
    assert [arg.arg for arg in own.args.args].index("cancellation") == 4
    called = {getattr(node.func, "id", getattr(node.func, "attr", None)) for node in ast.walk(own)
              if isinstance(node, ast.Call)}
    assert {"run_worker", "run_reviewer"} <= called and "_execute_mediated_recursive" not in called
    passed = [ast.unparse(keyword.value) for node in ast.walk(own) if isinstance(node, ast.Call)
              and getattr(node.func, "id", None) in ("run_worker", "run_reviewer")
              for keyword in node.keywords if keyword.arg == "cancellation"]
    assert passed == ["cancellation", "cancellation"], "the signal it was handed, as it is"
    for module in (fab, cli_job_runner, gateway_cli_routes):
        assert not re.search(r"_TaskBudget|task_budget|deadline_exhausted", _source(module)), module.__name__
    assert "deadline_exhausted" not in model_cancellation.CANCEL_CAUSES and "deadline_exhausted" not in BY_WORD
    for row in NEVER_A_JOB_S_ENDING:
        assert row["proof"].rpartition("::")[2] in globals()


# --- found by this table: a job is not stopped for what its CLI printed in all ----------------------------------------

@SANDBOX
def test_real_child_a_job_whose_cli_prints_more_error_output_than_ar_keeps_finishes_with_the_newest_kept(
        ends, monkeypatch):
    """2.5 MB on the CLI's error output, against a bound of 1 MB: the job was stopped as "response_too_large"."""
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    result = run(prompt="loud")
    row, = _runs(ends.root)
    assert row["ok"] is True and row["code"] is None and "done, loudly" in result.content
    assert b"print('two')" in Path(row["patch"]).read_bytes()
    tail = (Path(row["records"]) / "stderr-tail.txt").read_bytes()
    assert len(tail) == 256 * 1024 and tail.endswith(b"x\n") and b"\n39x" in tail and b"\n35x" not in tail


def test_one_call_s_error_output_is_bounded_as_before_and_only_a_job_s_keeps_its_newest():
    import io
    one_call = native_cli_provider._PipeCapture(10)
    one_call.read(io.BytesIO(b"0123456789abcdef"))
    assert one_call.overflow.is_set()
    job = native_cli_provider._PipeCapture(10, rolling=True)
    job.read(io.BytesIO(b"0123456789" * 2000 + b"the end"))
    assert not job.overflow.is_set() and bytes(job.buffer) == b"789the end"
    lines = native_cli_provider._PipeCapture(10, lines=True, rolling=True)
    assert lines.rolling and not lines.keep_newest, "the standard output's rolling, by lines, is as it was"


# --- a CLI whose process cannot be started: no child, by nature ------------------------------------------------------

@SANDBOX
@pytest.mark.parametrize("number, code", [(errno.ENOENT, "cli_not_found"), (errno.EACCES, "cli_permission_denied"),
                                          (errno.EAGAIN, "cli_start_busy"), (errno.ENOMEM, "cli_start_failed")])
def test_a_cli_whose_process_cannot_be_started_ends_the_run_with_its_own_words(ends, monkeypatch, number, code):
    """The real runner, sandbox folders, record and diff step; only the start of the job's process is refused, the
    way the system refuses it."""
    real_popen = subprocess.Popen

    def refuse(command, *args, **kwargs):
        parts = [str(part) for part in command]
        # The job's own process: its launcher run as a program (the diff step only binds that file's path).
        if any(a == "-B" and b.endswith("native_cli_launch.py") for a, b in zip(parts, parts[1:])):
            raise OSError(number, os.strerror(number))
        return real_popen(command, *args, **kwargs)
    monkeypatch.setattr(native_cli_provider.subprocess, "Popen", refuse)
    monkeypatch.setattr(native_cli_provider.time, "sleep", lambda seconds: None)  # The busy start's short waits.
    run, _ = _seam(ends.root, monkeypatch.setattr, adapter=ends.adapter, limits=_limits())
    with pytest.raises(fab.OwnToolsError) as stopped:
        run(prompt="thinks")
    row, = _runs(ends.root)
    _five_things(stopped.value, row, BY_WORD[code])
    assert _next(stopped.value) == BY_WORD[code]["next"]


# --- a review that stops ---------------------------------------------------------------------------------------------------

def _real_review(ends, monkeypatch, prompt):
    """run_reviewer itself with AR's real job runner and the stand-in CLI as a real child; an empty candidate."""
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.row, cli.adapter = SimpleNamespace(root=ends.root / "state"), {"id": "codex"}, ends.adapter
    cli.run_job = lambda run_job, *, cancellation=None: run_job(cli.adapter, cancellation)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (ends.root / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: JobSettings(limits=_limits()))
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"", []))
    return fab.run_reviewer(SimpleNamespace(workspace_experiments=None), executor=cli, capsule_id="r1",
                            workload_id="review1", request=SimpleNamespace(request_id="r"), prompt=prompt,
                            worker_experiment_id="exp-1", plan_sha256="0" * 64, evidence_sha256=[],
                            worker_ids=["edit"], test_files={})


@SANDBOX
@pytest.mark.parametrize("prompt, code, word, rows", [
    ("report", "review_contract_invalid", "review_contract_invalid", 3),  # two reviews ran; the third row is the stop
    ("thinks", "cli_exit_error", "cli_exit_error", 1),  # the stand-in tries to write; the OS refuses; it crashes
], ids=["unreadable_twice", "its_process_failed"])
def test_real_child_a_review_that_stops_keeps_nothing_and_leaves_no_folder(ends, monkeypatch, prompt, code, word,
                                                                            rows):
    with pytest.raises(fab.OwnToolsError) as stopped:
        _real_review(ends, monkeypatch, prompt)
    assert stopped.value.code == code
    found = _runs(ends.root, "review1")
    assert len(found) == rows
    last = found[-1]
    said = fab.stop_said(last)
    assert (last["code"], last["ended"], last["ok"]) == (code, True, False)
    assert said["reason"] == BY_WORD[word]["words"]
    assert said["kept"] == "nothing to keep (a review changes no file)"
    for run in found:
        if "job_root" in run:
            assert sorted(path.name for path in Path(run["job_root"]).iterdir()) == ["records"]
    assert _markers(ends.root) == [] and (ends.root / "project" / "app.py").read_text() == "print('one')\n"
    assert _next(stopped.value) == BY_WORD[word]["next"]


# --- the leftover private folder -----------------------------------------------------------------------------------------

def _jobs_root(root):
    return root / "state" / "cli-jobs"


@POSIX
def test_a_job_s_own_end_that_leaves_its_private_folder_says_so_and_keeps_its_marker(project_area, monkeypatch):
    logged = []

    def job(adapter, *, job_root, **values):
        (Path(job_root) / "home" / ".codex").mkdir(parents=True)  # What a failed removal leaves behind.
        (Path(job_root) / "home" / ".codex" / "stand-in.json").write_text("a stand-in file, not a login")
        return _fake_job(edit="print('two')\n")(adapter, job_root=job_root, **values)
    run, cli = _seam(project_area, monkeypatch.setattr, job=job)
    cli.owner.operation_log = SimpleNamespace(emit=lambda **values: logged.append(values["event_type"]))
    run()
    row, = _runs(project_area)
    assert row["ok"] is True and row["ended"] is True and row["private_folder_left"] is True
    assert logged == ["cli_job.private_folder_left"]
    marker, = _markers(project_area)
    assert marker.name == Path(row["marker"]).name, "its marker file stays, held by nobody"
    # A run with nothing left behind keeps no marker and no flag, as before.
    run2, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job(edit="print('three')\n"))
    run2(step="other")
    other, = _runs(project_area, "other")
    assert "private_folder_left" not in other and _markers(project_area) == [marker]
    # AR's next start: the folder goes, the run says so, the marker goes, and the kept work is untouched.
    assert fab.recover_interrupted_jobs(_jobs_root(project_area),
                                        log=lambda kind, message, details: logged.append(kind)) == 0
    done, = _runs(project_area)
    assert done["private_folder_left"] is False and done["ok"] is True and done["patch"] == row["patch"]
    assert sorted(path.name for path in Path(row["job_root"]).iterdir()) == ["records"]
    assert _markers(project_area) == [] and logged[1:] == ["cli_job.private_folder_removed"]
    assert fab.recover_interrupted_jobs(_jobs_root(project_area)) == 0, "nothing is left to look at"


@POSIX
def test_only_an_ended_run_s_own_folder_inside_its_own_area_is_removed_again(project_area, monkeypatch):
    def job(adapter, *, job_root, **values):
        (Path(job_root) / "home").mkdir(parents=True)
        return _fake_job()(adapter, job_root=job_root, **values)
    run, _ = _seam(project_area, monkeypatch.setattr, job=job)
    run()
    area = project_area / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    state = fab._read_state(area)
    elsewhere = project_area / "elsewhere"
    (elsewhere / "home").mkdir(parents=True)
    real, logged = state["runs"][0]["job_root"], []

    def log(kind, message, details):
        logged.append((kind, details.get("run")))
    # A record that names a folder outside its own area: nothing can ever be removed by it. Nothing is removed, it is
    # said once by name, and it is not looked at again: the flag is cleared and the marker goes.
    state["runs"][0]["job_root"] = str(elsewhere)
    fab._write_state(area, state)
    assert fab.recover_interrupted_jobs(_jobs_root(project_area), log=log) == 0
    assert (elsewhere / "home").is_dir() and (Path(real) / "home").is_dir(), "nothing was removed"
    assert _runs(project_area)[0]["private_folder_left"] is False and _markers(project_area) == []
    assert logged == [("cli_job.private_folder_not_reachable", "elsewhere")]
    assert fab.recover_interrupted_jobs(_jobs_root(project_area), log=log) == 0 and len(logged) == 1, "said once"
    # The same for a path that climbs out of the area, and for a row with no provider.
    for change in (dict(job_root=str(area / ".." / ".." / ".." / "elsewhere")), dict(job_root=real, provider=None)):
        state = fab._read_state(area)
        state["runs"][0].update(private_folder_left=True, **change)
        fab._write_state(area, state)
        assert fab._remove_left_folders(area, state) == set()
        assert (elsewhere / "home").is_dir() and (Path(real) / "home").is_dir(), "nothing was removed"
        assert _runs(project_area)[0]["private_folder_left"] is False
    state = fab._read_state(area)
    state["runs"][0].update(job_root=real, provider="codex", private_folder_left=True, ended=False)
    fab._write_state(area, state)  # A run that has not ended is the recovery's, not this look's.
    left = fab._remove_left_folders(area, state)
    assert left == set() and (Path(real) / "home").is_dir() and _runs(project_area)[0]["private_folder_left"] is True


# --- the review's fixes ----------------------------------------------------------------------------------------------

def _leaves_a_folder(adapter, *, job_root, **values):
    (Path(job_root) / "home" / ".codex").mkdir(parents=True)  # What a failed removal leaves behind.
    (Path(job_root) / "home" / ".codex" / "stand-in.json").write_text("a stand-in file, not a login")
    return _fake_job(edit="print('two')\n")(adapter, job_root=job_root, **values)


@POSIX
def test_a_job_whose_end_could_not_be_written_gives_its_marker_up_even_with_a_folder_left(project_area, monkeypatch):
    """Review fix 1. The end is not in the record, so a kept marker would make the next start read a finished job as
    a crashed one and write "AR restarted" over what it did."""
    real_write, writes = fab._write_state, []

    def failing(area, state):
        writes.append(1)
        if len(writes) == 2:  # The run's start is written; its end is not.
            raise OSError(28, "No space left on device")
        return real_write(area, state)
    monkeypatch.setattr(fab, "_write_state", failing)
    run, _ = _seam(project_area, monkeypatch.setattr, job=_leaves_a_folder)
    # Source327a (review F4): the job's work was taken, so its result stands (before: OSError out of the step).
    run()
    monkeypatch.setattr(fab, "_write_state", real_write)
    row, = _runs(project_area)
    assert row["ended"] is False and "private_folder_left" not in row, "the record on disk has only the start"
    assert _markers(project_area) == [], "its marker went with its end"
    assert fab.recover_interrupted_jobs(_jobs_root(project_area)) == 0
    assert _runs(project_area)[0]["ended"] is False, "AR's start does not take it for an interrupted run"
    run, _ = _seam(project_area, monkeypatch.setattr, job=_fake_job())
    run()
    first, second = _runs(project_area)
    assert (first["code"], first["stopped_by"], first["patch_files"]) == ("cli_job_failed", "end_not_recorded", 1)
    assert second["ok"] is True


@POSIX
def test_a_run_with_a_folder_left_stays_in_the_record_past_the_trim_until_the_folder_is_gone(
        project_area, monkeypatch):
    """Review fix 2. The record keeps its last 50 runs; a trimmed row would leave a marker no row names, the start
    would delete that marker, and the folder would never be tried again."""
    run, _ = _seam(project_area, monkeypatch.setattr, job=_leaves_a_folder)
    run()
    area = project_area / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    state = fab._read_state(area)
    left = state["runs"][0]
    later = [{"run": number, "provider": "codex", "ended": True, "ok": True, "marker": f"m-{number}",
              "job_root": str(area / f"run-{number}")} for number in range(2, 62)]
    state["runs"].extend(later)
    fab._write_state(area, state)
    kept = fab._read_state(area)["runs"]
    assert len(kept) == fab.MAX_RUNS_KEPT + 1 and kept[0]["job_root"] == left["job_root"], "the left row is first"
    assert [row["run"] for row in kept[1:]] == list(range(12, 62)), "the rest is the last 50, in order"
    assert fab.recover_interrupted_jobs(_jobs_root(project_area)) == 0
    assert sorted(path.name for path in Path(left["job_root"]).iterdir()) == ["records"], "the start still found it"
    assert _markers(project_area) == []
    assert [row["run"] for row in fab._read_state(area)["runs"]] == list(range(12, 62)), "trimmed once it is gone"


@POSIX
def test_the_removal_settles_its_rows_on_the_record_as_it_is_after_the_slow_work(project_area, monkeypatch):
    """Review fix 4. A job's own start and end write the record outside the area's lock. A job of the same step that
    starts while the copy-back and the removal run must not be written away with a record read before them."""
    run, _ = _seam(project_area, monkeypatch.setattr, job=_leaves_a_folder)
    run()
    area = project_area / "state" / "cli-jobs" / fab._token("exp-1") / fab._token("workload-edit")
    began = {"run": 2, "provider": "codex", "ended": False, "marker": "another-process-holds-it",
             "job_root": str(area / "run-2-started-meanwhile")}

    def meanwhile(provider, job_root, roots):
        state = fab._read_state(area)  # Another job of this step starts, as its own start writes it.
        state["runs"].append(dict(began))
        fab._write_state(area, state)
        return "no_copy"
    monkeypatch.setattr(cli_job_runner, "login_back_after_restart", meanwhile)
    assert fab.recover_interrupted_jobs(_jobs_root(project_area)) == 0
    first, second = fab._read_state(area)["runs"]
    assert first["private_folder_left"] is False and second == began, "the row written meanwhile is still there"
    assert _markers(project_area) == []


@SANDBOX
def test_real_process_a_private_folder_that_could_not_be_removed_is_removed_at_the_next_start(
        ends, monkeypatch, copied):
    """AR is killed under a real job on a copied stand-in login that the job refreshed. At the next start the kernel
    refuses to delete the copy (the test marks it immutable, as root can), so the folder is left. At the start after
    that it can be deleted, and is. 319a's copy-back rule applies each time before the removal, unchanged: the first
    time the refreshed copy goes back; the second time the real file has changed since, so it is kept."""
    stand_in = SimpleNamespace(root=ends.root, fake=ends.fake)
    login_dir, real = _login_route(stand_in)
    row = _kill_mid_job(stand_in, login_dir)
    job_root, jobs_root, logged = Path(row["job_root"]), _jobs_root(ends.root), []
    copy = job_root / "home" / LOGIN_FILES["codex"]

    def log(kind, message, details):
        logged.append((kind, details.get("login")))
    subprocess.run(["chattr", "+i", str(copy)], check=True)
    try:
        assert fab.recover_interrupted_jobs(jobs_root, log=log) == 1
        first, = _runs(ends.root)
        assert (first["code"], first["stopped_by"], first["patch_files"]) == ("cli_job_interrupted", "ar_restarted", 1)
        assert first["login"] == "copied_back" and real.read_text() == REFRESHED, "319a's rule, before the removal"
        assert first["private_folder_left"] is True and copy.exists() and len(_markers(ends.root)) == 1
        assert [kind for kind, _ in logged] == ["cli_job.private_folder_left"]
        real.write_text(MEANWHILE)  # Something else refreshes the real login before the next start.
        # A start while it still cannot be removed: tried, still there, still marked.
        assert fab.recover_interrupted_jobs(jobs_root, log=log) == 0
        assert _runs(ends.root)[0]["private_folder_left"] is True and copy.exists() and len(_markers(ends.root)) == 1
    finally:
        subprocess.run(["chattr", "-i", str(copy)], check=False)
    assert fab.recover_interrupted_jobs(jobs_root, log=log) == 0
    done, = _runs(ends.root)
    assert done["private_folder_left"] is False and done["login"] == "copied_back"
    assert sorted(path.name for path in job_root.iterdir()) == ["records"], "the private folder is gone, whole"
    assert _markers(ends.root) == []
    assert real.read_text() == MEANWHILE, "the stale copy never went back over a login something else refreshed"
    assert logged[-1] == ("cli_job.private_folder_removed", "conflict_kept_real")
    assert b"print('two')" in Path(done["patch"]).read_bytes(), "the kept work is untouched"
