"""Source291: each live check on real processes in the real job sandbox (bwrap, proxy, pid namespace).

A small stand-in CLI prints Codex-shaped event lines and starts real child processes. The sandbox, proxy, kernel
and watch are AR's own. Each check must fire from its signal within seconds, not at a clock. Linux with bwrap only.

Source320a: the window for new ground, on real processes and through a real record. The route's window is learned
from five finished jobs written to a real call record, read back by the job itself, and the job's own row is written
at its end. A working command longer than the window is not stopped; the same steps round and round, an open step
whose process does nothing, and an open step beside a busy process an earlier step left behind are all stopped one
window after the last new step, with the work kept. (The first of these found a real fault while this was built: a
step that finished and the next that started arrived in one batch of lines, and the next step's command was taken
for a left-behind process.)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.cli_job_runner import JobSettings, make_job_copy, run_cli_job
from agent_rocko.cli_job_sandbox import JobSandbox
from agent_rocko.cli_job_watch import JobLimits

pytestmark = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                                reason="the job sandbox needs Linux, bwrap and AR's root service user")

FAKE_CLI = r'''#!{python} -I
import json, os, socket, subprocess, sys, time
scenario = sys.stdin.read().strip()
def out(**doc):
    print(json.dumps(doc), flush=True)
def cmd(kind, command, output="", code=0, ident="c1"):
    out(type=kind, item={{"id": ident, "type": "command_execution", "command": command,
                         "aggregated_output": output, "exit_code": code}})
out(type="thread.started")
if scenario == "ok_job":
    out(type="item.completed", item={{"id": "r", "type": "reasoning", "text": "x"}})
    open("committed.txt", "w").write("kept\n")
    subprocess.run(["git", "add", "-A"], check=True)
    subprocess.run(["git", "-c", "user.name=j", "-c", "user.email=j@j.invalid", "commit", "-qm", "job"], check=True)
    seen = [os.path.exists(p) for p in ("/mnt/e", "/var/lib/agent-rocko", "/root")]
    open("made-by-job.txt", "w").write(f"hello {{os.getuid()}} {{seen}}\n")
    print("x" * (2 * 1024 * 1024))
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done"}})
    sys.exit(0)
if scenario == "hostile_git":
    # The job owns its copy's git config and attributes: a filter that marks where it ran, if it ever runs as AR.
    marker = os.path.join(os.path.dirname(os.path.dirname(os.getcwd())), "hostile-marker")
    with open(".git/config", "a") as config:
        # No ";" in a value: git config starts a comment there.
        config.write(f"[filter \"x\"]\n\tclean = touch {{marker}} && cat\n"
                     f"[diff \"x\"]\n\ttextconv = touch {{marker}}.diff && cat\n")
    open(".gitattributes", "w").write("* filter=x diff=x\n")
    open("new.txt", "w").write("new\n")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "done"}})
    sys.exit(0)
if scenario == "flat_tool":
    cmd("item.started", "sleep 600")
    subprocess.run(["sleep", "600"])
elif scenario == "busy_tool":
    cmd("item.started", "busy")
    subprocess.run([sys.executable, "-c", "import time\nend=time.time()+75\nwhile time.time()<end: pass"])
    cmd("item.completed", "busy")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "busy done"}})
    sys.exit(0)
elif scenario == "terminal_input":
    master, slave = os.openpty()
    cmd("item.started", "read a key")
    subprocess.Popen(["head", "-c1"], stdin=slave, stdout=subprocess.DEVNULL).wait()
elif scenario == "connection_gone":
    sock = socket.create_connection(("127.0.0.1", 3128))
    sock.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
    sock.recv(100)
    out(type="item.completed", item={{"id": "r", "type": "reasoning", "text": "x"}})
    time.sleep(3)
    sock.close()
elif scenario == "retries":
    for n in (1, 2, 3):
        out(type="error", message=f"Reconnecting... {{n}}/5 (stream disconnected before completion)")
elif scenario == "rate_limit":
    out(type="error", message="Rate limit exceeded, please try again later")
elif scenario == "approval":
    out(type="exec_approval_request", command="rm -rf /")
elif scenario == "looping":
    for n in range(5):
        cmd("item.started", "cat missing.txt", ident=f"c{{n}}")
        cmd("item.completed", "cat missing.txt", "No such file", 1, ident=f"c{{n}}")
elif scenario == "long_working_command":
    cmd("item.started", "cat a.txt", ident="a")
    cmd("item.completed", "cat a.txt", "one", ident="a")
    cmd("item.started", "run the tests", ident="t")
    subprocess.run([sys.executable, "-c", "import time\nend=time.time()+85\nwhile time.time()<end: pass"])
    cmd("item.completed", "run the tests", "ok", ident="t")
    out(type="item.completed", item={{"id": "m", "type": "agent_message", "text": "tests done"}})
    sys.exit(0)
elif scenario == "round_and_round":
    open("work.txt", "w").write("kept\n")
    n = 0
    while True:
        out(type="item.completed", item={{"id": f"r{{n}}", "type": "reasoning", "text": "x"}})
        name = "cat a.txt" if n % 2 == 0 else "cat b.txt"
        cmd("item.started", name, ident=f"s{{n}}")
        cmd("item.completed", name, name, ident=f"s{{n}}")
        n += 1
        time.sleep(2)
elif scenario in ("flat_open_command", "left_behind"):
    if scenario == "left_behind":
        cmd("item.started", "start the server", ident="s")
        subprocess.Popen([sys.executable, "-c", "import time\nend=time.time()+300\nwhile time.time()<end: pass"],
                         start_new_session=True)
        time.sleep(5)
        cmd("item.completed", "start the server", "started", ident="s")
        time.sleep(6)  # the server is seen alive with no step open, at two samples
    cmd("item.started", "sleep 600", ident="t")
    subprocess.Popen(["sleep", "600"])
    n = 0
    while True:
        out(type="item.completed", item={{"id": f"r{{n}}", "type": "reasoning", "text": "x"}})
        n += 1
        time.sleep(2)
elif scenario == "context_full":
    out(type="turn.failed", error={{"message": "Your input exceeds the context window: maximum context length"}})
time.sleep(600)
'''


@pytest.fixture
def area():
    root = Path("/var/tmp/ar-p1-watch-tests") / uuid.uuid4().hex[:12]
    (root / "prog" / "bin").mkdir(parents=True)
    fake = root / "prog" / "bin" / "fakecli"
    fake.write_text(FAKE_CLI.format(python=sys.executable))
    fake.chmod(0o755)
    project = root / "project"
    project.mkdir()
    (project / "README.md").write_text("project\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
    yield SimpleNamespace(root=root, fake=fake, project=project)
    shutil.rmtree(root, ignore_errors=True)


def adapter(executable: Path):
    return SimpleNamespace(provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
                           reasoning_effort=None, service_tier=None, executable=str(executable), environment={},
                           route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))


def run(area, scenario, **limits):
    states = []
    copy = make_job_copy(area.project, area.root / scenario / "copy")
    started = time.monotonic()
    outcome = run_cli_job(adapter(area.fake), copy=copy, prompt=scenario, job_root=area.root / scenario / "job",
                          settings=JobSettings(limits=JobLimits(**{"no_progress_seconds": 60.0, **limits})),
                          on_state=states.append)
    return outcome, time.monotonic() - started, states


def test_a_finished_job_keeps_its_diff_and_survives_an_over_long_line(area):
    outcome, seconds, _ = run(area, "ok_job")
    assert outcome.ok and outcome.code is None, outcome
    assert outcome.final_text == "done"
    # The job's own commit and its uncommitted file are both in the diff, against the start commit.
    assert "made-by-job.txt" in outcome.diff["stat_tail"] and "committed.txt" in outcome.diff["stat_tail"]
    assert outcome.diff["commits_by_job"] == "1"
    patch = (Path(outcome.records) / "diff.patch").read_bytes()
    assert patch.count(b"+kept") == 1
    # It really ran in the sandbox: AR's job user, and no Windows drive, AR state or root home.
    assert patch.count(b"+hello 1000 [False, False, False]") == 1, patch[-400:]
    assert seconds < 30


def test_a_job_s_own_git_config_and_attributes_never_run_as_ar(area):
    outcome, _, _ = run(area, "hostile_git")
    assert outcome.ok, outcome
    assert not (area.root / "hostile-marker").exists() and not (area.root / "hostile-marker.diff").exists()
    assert "new.txt" in outcome.diff["stat_tail"] and outcome.diff["patch_bytes"] > 0


@pytest.mark.parametrize("scenario,code,reason", [
    ("retries", "provider_unavailable", "retrying"),
    ("rate_limit", "provider_rate_limited", "rate_limited"),
    ("approval", "job_waiting_input", "approval_requested"),
    ("looping", "job_looping", "looping"),
    ("context_full", "context_budget_exhausted", "context_full"),
])
def test_a_wrong_event_stops_the_job_at_once(area, scenario, code, reason):
    outcome, seconds, _ = run(area, scenario)
    assert (outcome.code, outcome.stopped_by) == (code, reason), outcome
    assert seconds < 10  # Its own signal, not a clock.


def test_a_process_blocked_on_a_terminal_stops_the_job(area):
    outcome, seconds, states = run(area, "terminal_input")
    assert (outcome.code, outcome.stopped_by) == ("job_waiting_input", "waiting_for_input"), outcome
    assert seconds < 20
    assert any(row["state"] == "waiting_for_input" for row in states)


def test_a_closed_model_connection_with_nothing_else_happening_stops_the_job(area):
    outcome, seconds, _ = run(area, "connection_gone")
    if outcome.proxy["opened_total"] == 0:
        pytest.skip("example.com was not reachable from this distro")
    assert (outcome.code, outcome.stopped_by) == ("provider_unavailable", "connection_gone"), outcome
    assert seconds < 25


def test_a_cli_that_never_connects_stops_at_its_own_limit(area):
    outcome, seconds, _ = run(area, "never_connected_wait", never_connected_seconds=6.0)
    assert (outcome.code, outcome.stopped_by) == ("provider_unavailable", "never_connected"), outcome
    assert seconds < 20


def test_a_flat_tool_shows_looks_stuck_then_stops_at_no_progress(area):
    outcome, seconds, states = run(area, "flat_tool", tool_flat_seconds=6.0)
    assert any(row["note"] == "command looks stuck" for row in states), states
    assert (outcome.code, outcome.stopped_by) == ("timeout", "no_progress"), outcome
    assert 60 <= seconds < 75


def test_a_working_tool_counts_as_progress_past_the_no_progress_limit(area):
    outcome, seconds, _ = run(area, "busy_tool")
    assert outcome.ok, outcome
    assert seconds >= 75 and outcome.final_text == "busy done"


# --- Source320a: the window for new ground --------------------------------------------------------------------------

def _five_jobs(kept, route="test.fake-cli", model="configured-default"):
    for _ in range(5):
        record.note_job(route=route, transport="codex", model=model, effort="cli-default",
                        outcome=SimpleNamespace(ok=True, stopped_by=None, code=None, watch={
                            "seconds": 20.0, "longest_model_gap_s": 2.0, "longest_tool_run_s": 0.0,
                            "longest_quiet_s": 0.0, "longest_no_new_s": 5.0}))
    assert kept.flush()


@pytest.fixture
def learned(tmp_path, monkeypatch):
    """A real call record in which this route has five finished jobs whose longest stretch without new ground was 5
    seconds. Three times that is under the job's alive limit (60 s here), so the window that comes back is 60 s."""
    kept = record.CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", kept)
    _five_jobs(kept)
    return kept


def _stretches(kept):
    """This route's rows for the window, oldest first: (how the job ended, censored, its longest stretch)."""
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        return db.execute("SELECT outcome, censored, longest_gap_s FROM call WHERE route = 'test.fake-cli' "
                          "AND kind = 'job_new_gap' ORDER BY id").fetchall()


def test_without_a_record_the_window_is_the_ceiling_and_the_job_says_so(area):
    outcome, _, _ = run(area, "ok_job")
    assert outcome.ok and (outcome.watch["window_s"], outcome.watch["window_basis"]) == (3600.0, "start")
    assert outcome.watch["stop_said"] is None and 0 < outcome.watch["longest_no_new_s"] < 30


def test_a_working_command_longer_than_the_route_s_window_is_not_stopped(area, learned):
    outcome, seconds, _ = run(area, "long_working_command")
    assert outcome.ok and outcome.final_text == "tests done", outcome
    assert (outcome.watch["window_s"], outcome.watch["window_basis"]) == (60.0, "early")
    # 85 seconds under one command, 25 more than the window: its clock stood still while the command worked.
    assert seconds >= 85 and outcome.watch["longest_tool_run_s"] >= 85 and outcome.watch["longest_no_new_s"] < 30
    rows = _stretches(learned)
    assert len(rows) == 6 and rows[-1][:2] == ("completed", 0) and rows[-1][2] == outcome.watch["longest_no_new_s"]


def test_the_same_steps_round_and_round_stop_one_window_after_the_last_new_one_with_the_work_kept(area, learned):
    outcome, seconds, _ = run(area, "round_and_round")
    assert (outcome.code, outcome.stopped_by) == ("timeout", "nothing_new"), outcome
    assert 60 <= seconds < 80
    assert outcome.message == ("The job was busy for 60 seconds without one new step result "
                               "(this route's window from its first jobs)")
    assert outcome.watch["stop_said"] == ("it was busy but did nothing new for 60 seconds "
                                          "(this route's window from its first jobs)")
    assert outcome.watch["new_steps"] == 2 and outcome.watch["steps"] > 20
    # Build 2's path: the stop keeps the work.
    assert "work.txt" in outcome.diff["stat_tail"] and outcome.diff["patch_bytes"] > 0
    assert (Path(outcome.records) / "diff.patch").read_bytes().count(b"+kept") == 1
    # The stopped job's stretch is in the record as "at least this long".
    rows = _stretches(learned)
    assert len(rows) == 6 and rows[-1][:2] == ("stopped:nothing_new", 1) and rows[-1][2] >= 60


def test_an_open_step_whose_process_does_nothing_lets_the_window_run(area, learned):
    outcome, seconds, _ = run(area, "flat_open_command")
    assert (outcome.code, outcome.stopped_by) == ("timeout", "nothing_new"), outcome
    assert 60 <= seconds < 80


FAKE_SDK = r'''"""A stand-in for claude_agent_sdk: a Read step, then a Bash step that runs `python` as a job's own command
would (found on the job's PATH), then the result. The worker, the sandbox and the watch are AR's own."""
import asyncio
import os
from dataclasses import dataclass, field


class ClaudeAgentOptions:
    def __init__(self, **options):
        self.__dict__.update(options)


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict


@dataclass
class ToolResultBlock:
    tool_use_id: str
    content: object
    is_error: bool = False


@dataclass
class AssistantMessage:
    content: list
    error: object = None


@dataclass
class UserMessage:
    content: list


@dataclass
class SystemMessage:
    subtype: str = ""


@dataclass
class ResultMessage:
    result: str
    subtype: str = "success"
    is_error: bool = False
    terminal_reason: str = "completed"
    num_turns: int = 1
    usage: dict = field(default_factory=dict)


BUSY = "import time\nend = time.time() + 85\nwhile time.time() < end: pass"


async def query(*, prompt, options):
    yield AssistantMessage([ToolUseBlock("a", "Read", {"file_path": "README.md"})])
    yield UserMessage([ToolResultBlock("a", "project")])
    yield AssistantMessage([ToolUseBlock("t", "Bash", {"command": "python -m pytest"})])
    tool = await asyncio.create_subprocess_exec("python", "-I", "-c", BUSY)
    with open("tool-exe.txt", "w") as note:
        note.write(os.readlink(f"/proc/{tool.pid}/exe"))
    await tool.wait()
    yield UserMessage([ToolResultBlock("t", "3 passed")])
    yield ResultMessage("tests done")
'''


def _claude_runtime(state):
    """AR's managed Claude SDK runtime as its installer lays it out: a Python made with `venv --copies` (so its
    python is a file of its own, not a link), the SDK in its site-packages, the CLI bundled inside the SDK."""
    release = state / "component-updates" / "runtimes" / "cli.claude" / ("release-" + uuid.uuid4().hex)
    release.parent.mkdir(parents=True)
    subprocess.run([sys.executable, "-m", "venv", "--copies", "--without-pip", str(release)], check=True)
    inside = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages/claude_agent_sdk"
    package = release / inside
    (package / "_bundled").mkdir(parents=True)
    (package / "__init__.py").write_text(FAKE_SDK)
    (package / "types.py").write_text("class StreamEvent:\n    pass\n")
    cli = package / "_bundled" / "claude"
    cli.write_bytes(b"stand-in for the bundled CLI\n")
    (release.parent / "active.json").write_text(json.dumps({"schema_version": 1, "previous": None, "current": {
        "directory": release.name, "sdk_version": "0.0.1", "cli_version": "0.0.1",
        "cli_path": inside + "/_bundled/claude", "cli_bytes": cli.stat().st_size,
        "cli_sha256": hashlib.sha256(cli.read_bytes()).hexdigest()}}))
    return release


def test_a_claude_job_s_own_python_is_a_tool_though_its_program_sits_in_the_runtime_the_job_was_given(area, learned):
    """Found in review: a Claude job's runtime is a Python made with copies, and the python a job's own commands find
    first on their PATH is that copy. Taken for the CLI, a job's test run was never a tool: its work was not
    progress and never held the window's clock. Here the real worker runs in the real sandbox on a stand-in SDK."""
    release = _claude_runtime(area.root / "state")
    _five_jobs(learned, route="test.fake-claude", model="stand-in")
    claude = SimpleNamespace(provider_name="claude-sdk", login_environment_name=None, reasoning_effort="medium",
                             process_group_recovery_supported=True, service_tier=None, environment={},
                             executable="/nonexistent/python", managed_sdk_state_root=area.root / "state",
                             route=SimpleNamespace(model="stand-in", provider_id="test.fake-claude"))
    copy = make_job_copy(area.project, area.root / "claude" / "copy")
    started = time.monotonic()
    outcome = run_cli_job(claude, copy=copy, prompt="Run the tests.", job_root=area.root / "claude" / "job",
                          settings=JobSettings(limits=JobLimits(no_progress_seconds=60.0)))
    seconds = time.monotonic() - started
    assert outcome.ok and outcome.final_text == "tests done", outcome
    # The command's program is the runtime's own python: inside a folder the job was given, and still a tool.
    assert (copy / "tool-exe.txt").read_text() == str(release / "bin" / "python")
    assert (outcome.watch["window_s"], outcome.watch["window_basis"]) == (60.0, "early")
    assert seconds >= 85 and outcome.watch["steps"] == 2 and outcome.watch["new_steps"] == 2
    # 85 seconds of work under one command, with no line from the worker: it was progress (the alive limit is 60 s)
    # and the window's clock stood still for it.
    assert outcome.watch["longest_tool_run_s"] >= 85 and outcome.watch["longest_no_new_s"] < 30


def test_a_busy_process_left_behind_by_a_finished_step_does_not_hold_the_window_under_a_later_step(area, learned):
    # A regression would hold the clock for as long as the left-behind process is busy: the ceiling then ends the job
    # under another name, after 150 seconds.
    outcome, seconds, _ = run(area, "left_behind", ceiling_seconds=150.0)
    assert (outcome.code, outcome.stopped_by) == ("timeout", "nothing_new"), outcome
    assert 65 <= seconds < 95 and outcome.watch["new_steps"] == 1
