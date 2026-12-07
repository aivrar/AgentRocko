"""Source292 (auditor 172000): what a job starts from, what its sandbox may bind, what it leaves behind, and who may
use a CLI login while a job runs. Real git, real bwrap, real locks; the login files here are fake ones."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import pytest

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_proxy import JobProxy
from agent_rocko.cli_job_runner import JobSettings, OFF_HOSTS_SEED, make_job_copy
from agent_rocko.cli_job_sandbox import JOB_HOME, JobSandbox, SandboxUnavailable
from agent_rocko.cli_job_watch import JobLimits, JobWatch

posix_root = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                                reason="the job sandbox needs Linux, bwrap and AR's root service user")


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", "-C", str(cwd), *args],
                          capture_output=True, check=True).stdout


@pytest.fixture
def area():
    root = Path("/var/tmp/ar-p292-tests") / uuid.uuid4().hex[:12]
    root.mkdir(parents=True)
    yield root
    shutil.rmtree(root, ignore_errors=True)


# The working state a job starts from (item 5) ------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_job_starts_from_the_user_s_working_state_not_the_last_commit(area):
    project = area / "project"
    project.mkdir()
    (project / ".gitignore").write_text("ignored.log\n")
    for name, text in (("edited.txt", "old\n"), ("staged.txt", "old\n"), ("deleted.txt", "gone\n")):
        (project / name).write_text(text)
    (project / "blob.bin").write_bytes(bytes(range(256)))
    _git(project, "init", "-q")
    _git(project, "add", "-A")
    _git(project, "commit", "-qm", "base")
    _git(project, "remote", "add", "origin", "https://example.invalid/user/private.git")
    (project / "edited.txt").write_text("edited, not staged\n")
    (project / "staged.txt").write_text("staged\n")
    (project / "new-staged.txt").write_text("new and staged\n")
    _git(project, "add", "staged.txt", "new-staged.txt")
    (project / "deleted.txt").unlink()
    (project / "blob.bin").write_bytes(bytes(reversed(range(256))))
    (project / "sub").mkdir()
    (project / "sub" / "untracked.txt").write_text("untracked\n")
    os.symlink("edited.txt", project / "link-untracked")
    (project / "ignored.log").write_text("never copied\n")
    before = (_git(project, "status", "--porcelain"), _git(project, "rev-parse", "HEAD"),
              (project / ".git" / "index").read_bytes())

    copy = make_job_copy(project, area / "copy")

    assert (copy / "edited.txt").read_text() == "edited, not staged\n"
    assert (copy / "staged.txt").read_text() == "staged\n"
    assert (copy / "new-staged.txt").read_text() == "new and staged\n"
    assert not (copy / "deleted.txt").exists()
    assert (copy / "blob.bin").read_bytes() == bytes(reversed(range(256)))
    assert (copy / "sub" / "untracked.txt").read_text() == "untracked\n"
    assert os.readlink(copy / "link-untracked") == "edited.txt"
    assert not (copy / "ignored.log").exists()
    # The base commit holds all of it, so the job's diff is only what the job did; nothing names the real remote.
    assert _git(copy, "status", "--porcelain") == b""
    assert _git(copy, "log", "-1", "--format=%s").strip() == b"AR job base: the user's uncommitted work"
    assert _git(copy, "remote") == b""
    # The user's repository: same status, same commit, same index bytes.
    assert before == (_git(project, "status", "--porcelain"), _git(project, "rev-parse", "HEAD"),
                      (project / ".git" / "index").read_bytes())


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_folder_that_is_not_a_repository_is_copied_as_it_is_with_one_base_commit(area):
    project = area / "plain"
    (project / "a").mkdir(parents=True)
    (project / "a" / "file.txt").write_text("plain\n")
    os.symlink("a/file.txt", project / "link")
    copy = make_job_copy(project, area / "copy")
    assert (copy / "a" / "file.txt").read_text() == "plain\n" and os.readlink(copy / "link") == "a/file.txt"
    assert _git(copy, "rev-list", "--count", "HEAD").strip() == b"1"
    assert _git(copy, "status", "--porcelain") == b""
    assert not (project / ".git").exists()


# What a sandbox may bind (items 1-4) ---------------------------------------------------------------------------
def _project_copy(area):
    copy = area / "copy"
    copy.mkdir()
    return copy


@posix_root
@pytest.mark.parametrize("program,protected", [
    ("cli-home/.grok/bin", ("cli-home",)),          # A CLI installed inside its own home.
    ("state", ("state/credentials",)),               # A folder that holds a protected one.
    ("cli-home", ("cli-home",)),                     # The protected folder itself.
])
def test_a_program_folder_that_overlaps_a_login_home_or_secrets_is_refused(area, program, protected):
    for name in (program, *protected):
        (area / name).mkdir(parents=True, exist_ok=True)
    box = JobSandbox(provider="grok", copy=_project_copy(area), job_root=area / "root",
                     program_paths=(area / program,), protected=tuple(area / p for p in protected))
    assert box.program_refusal() is not None
    with pytest.raises(SandboxUnavailable, match="Own-tools mode refused"):
        box.prepare()


@posix_root
def test_the_whole_file_system_is_never_a_program_folder_and_a_separate_one_is_fine(area):
    (area / "programs" / "cli").mkdir(parents=True)
    (area / "cli-home").mkdir()
    copy = _project_copy(area)
    whole = JobSandbox(provider="codex", copy=copy, job_root=area / "r1", program_paths=(Path("/"),))
    assert whole.program_refusal() == "a program folder is the whole file system"
    fine = JobSandbox(provider="codex", copy=copy, job_root=area / "r2", program_paths=(area / "programs" / "cli",),
                      protected=(area / "cli-home",))
    assert fine.program_refusal() is None


@posix_root
def test_a_live_login_that_is_a_symlink_is_refused_not_bound(area):
    real = area / "elsewhere.json"
    real.write_text("{}\n")
    login = area / "home" / ".codex" / "auth.json"
    login.parent.mkdir(parents=True)
    os.symlink(real, login)
    box = JobSandbox(provider="codex", copy=_project_copy(area), job_root=area / "root", login_file=login)
    with pytest.raises(SandboxUnavailable, match="not a regular file"):
        box.prepare()
    assert str(real) not in box.bwrap_prefix() and str(login) not in box.bwrap_prefix()


@posix_root
def test_an_etc_link_is_bound_only_where_system_files_live(area, monkeypatch):
    from agent_rocko import cli_job_sandbox
    (area / "a-home").mkdir()
    os.symlink(area / "a-home", area / "link-to-home")
    os.symlink("/etc/hostname", area / "link-to-etc")
    # An absolute name joins to itself under /etc, so the links stay in the test folder.
    monkeypatch.setattr(cli_job_sandbox, "ETC_ENTRIES", (str(area / "link-to-home"), str(area / "link-to-etc")))
    box = JobSandbox(provider="codex", copy=_project_copy(area), job_root=area / "root")
    box.prepare()
    args = box.bwrap_prefix()
    assert str(area / "a-home") not in args
    assert ["--ro-bind", "/etc/hostname", str(area / "link-to-etc")] == \
        args[args.index(str(area / "link-to-etc")) - 2:args.index(str(area / "link-to-etc")) + 1]


@posix_root
def test_the_home_goes_right_after_the_login_is_settled_and_the_records_stay(area):
    login = area / "real-home" / ".grok" / "auth.json"
    login.parent.mkdir(parents=True)
    login.write_text('{"v": 1}\n')
    box = JobSandbox(provider="grok", copy=_project_copy(area), job_root=area / "root", login_file=login,
                     login_variable="GROK_HOME")
    box.prepare()
    (box.job_root / "records").mkdir()
    (box.job_root / "records" / "job.json").write_text("{}")
    assert (box.home / ".grok" / "auth.json").exists()
    assert box.finish_login() == "unchanged"
    box.remove_home()
    assert not box.home.exists()
    # AR's after-job git gets an empty home, never the job's.
    after = box.bwrap_prefix(after_job=True)
    uses = [after[i - 1] for i, part in enumerate(after) if part == JOB_HOME]
    assert uses == ["--dir"] and str(box.home) not in after
    box.remove()
    assert sorted(p.name for p in box.job_root.iterdir()) == ["records"]
    assert (box.job_root / "records" / "job.json").read_text() == "{}"


# Who may use a CLI login while a job runs (item 6) -------------------------------------------------------------
@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_a_job_s_login_lock_holds_other_users_of_that_login_off_until_it_ends(tmp_path):
    from agent_rocko.model_provider import ModelExecutionCancelled
    from agent_rocko.native_cli_retention import cli_login_use
    home = tmp_path / ".grok"
    home.mkdir()
    holder = subprocess.Popen(
        [sys.executable, "-c", "import sys, time\nfrom agent_rocko.native_cli_retention import cli_login_use\n"
         "with cli_login_use(sys.argv[1], exclusive=True):\n    print('held', flush=True)\n    sys.stdin.read()\n",
         str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(BlockingIOError):
            with cli_login_use(home, exclusive=False, wait=False):
                pass
        cancelled = threading.Event()
        threading.Timer(0.6, cancelled.set).start()
        with pytest.raises(ModelExecutionCancelled):
            with cli_login_use(home, exclusive=False, cancelled=cancelled):
                pass
    finally:
        holder.stdin.close()
        holder.wait(timeout=30)
    with cli_login_use(home, exclusive=False, wait=False), cli_login_use(home, exclusive=False, wait=False):
        pass  # Shared users never block each other.


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_the_grok_conversation_delete_never_runs_beside_a_job_on_that_login(tmp_path, monkeypatch):
    from agent_rocko import native_cli_provider as native
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    from agent_rocko.native_cli_retention import cli_login_use
    home = tmp_path / "home" / ".grok"
    home.mkdir(parents=True)
    adapter = native.GrokCliModelAdapter(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path,
                                         model="grok-4.6", environment={"GROK_HOME": str(home)})
    assert adapter.environment.get("GROK_HOME") == str(home)
    ran = []
    monkeypatch.setattr(native, "_run_housekeeping_process",
                        lambda command, **kw: ran.append(command) or subprocess.CompletedProcess(command, 0))
    request = ModelRequest("delete-check", (ModelMessage("user", "x"),))
    with cli_login_use(home, exclusive=True):
        assert adapter._delete_session("s-1", request) is False
    assert ran == []
    assert adapter._delete_session("s-1", request) is True and ran and ran[0][-1] == "s-1"


_FAKE_GROK = '''#!{python} -I
import json, os, sys
open(os.environ["FAKE_GROK_LOG"], "a").write(" ".join(sys.argv[1:3]) + "\\n")
if sys.argv[1:3] == ["sessions", "delete"]:
    sys.exit(0)
print(json.dumps({{"content": "ok", "stopReason": "stop", "model": "grok-test"}}))
'''


@pytest.mark.skipif(os.name != "posix", reason="flock")
def test_an_app_grok_call_waits_while_a_job_holds_that_login_then_runs(tmp_path, monkeypatch):
    from agent_rocko import native_cli_provider as native
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    from agent_rocko.native_cli_retention import cli_login_use
    monkeypatch.setenv("AR_HARNESS_CLI_CACHE_SESSIONS", "0")
    script, log = tmp_path / "grok", tmp_path / "calls.log"
    script.write_text(_FAKE_GROK.format(python=sys.executable))
    script.chmod(0o755)
    home = tmp_path / "home" / ".grok"
    home.mkdir(parents=True)
    (tmp_path / "work").mkdir()
    adapter = native.GrokCliModelAdapter(executable=script, workspace_root=tmp_path / "work", scratch_root=tmp_path,
                                         environment={"GROK_HOME": str(home), "FAKE_GROK_LOG": str(log)})
    result = []
    with cli_login_use(home, exclusive=True):
        call = threading.Thread(target=lambda: result.append(
            adapter.execute(ModelRequest("wait-check", (ModelMessage("user", "x"),), stream=False))))
        call.start()
        call.join(1.5)
        assert call.is_alive() and not log.exists()  # Held off while the job has the login.
    call.join(60)
    native._grok_delete_queue.join()
    assert result and result[0].content == "ok" and log.read_text().count("sessions delete") == 1


GROK_JOB_CLI = r'''#!{python} -I
import json, time
print(json.dumps({{"type": "text", "data": "working"}}), flush=True)
time.sleep(3)
print(json.dumps({{"type": "text", "data": " done"}}), flush=True)
'''


@posix_root
def test_a_grok_job_holds_its_copied_login_for_the_whole_job(area):
    from types import SimpleNamespace
    from agent_rocko.native_cli_retention import cli_login_use
    (area / "prog" / "bin").mkdir(parents=True)
    fake = area / "prog" / "bin" / "grok"
    fake.write_text(GROK_JOB_CLI.format(python=sys.executable))
    fake.chmod(0o755)
    home = area / "cli-home" / ".grok"
    home.mkdir(parents=True)
    (home / "auth.json").write_text('{"fake": "login"}\n')
    project = area / "project"
    project.mkdir()
    (project / "README.md").write_text("x\n")
    adapter = SimpleNamespace(provider_name="grok", login_environment_name="GROK_HOME",
                              process_group_recovery_supported=True, reasoning_effort=None, service_tier=None,
                              executable=str(fake), environment={"GROK_HOME": str(home)},
                              route=SimpleNamespace(model="configured-default", provider_id="test.fake-grok"))
    copy = make_job_copy(project, area / "copy")
    outcomes, held = [], []
    job = threading.Thread(target=lambda: outcomes.append(cli_job_runner.run_cli_job(
        adapter, copy=copy, prompt="go", job_root=area / "job")))
    job.start()
    while job.is_alive():
        try:
            with cli_login_use(home, exclusive=False, wait=False):
                held.append(False)
        except BlockingIOError:
            held.append(True)
        threading.Event().wait(0.1)
    outcome, = outcomes
    assert outcome.ok and outcome.final_text == "working done" and outcome.login == "unchanged", outcome
    assert held.count(True) >= 10  # About 3 s of the job, held throughout.
    with cli_login_use(home, exclusive=False, wait=False):
        pass  # Free again once the job ends.


# Proxy counts (item 10) and model bytes as progress (item 7) ---------------------------------------------------
@pytest.mark.skipif(os.name != "posix", reason="Unix socket")
def test_a_failed_first_send_still_closes_the_connection_in_the_count(monkeypatch):
    path = Path("/tmp") / f"ar-p292-{uuid.uuid4().hex[:8]}.sock"
    records = []
    proxy = JobProxy(path, on_record=records.append, extra_blocked=frozenset())
    ours, theirs = socket.socketpair()
    theirs.close()  # Upstream is gone before the first bytes go.
    monkeypatch.setattr(proxy, "_connect", lambda host, port: (ours, "93.184.215.14", None))
    proxy.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(10)
            sock.connect(str(path))
            sock.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\nfirst-bytes-from-the-cli")
            sock.recv(200)
        for _ in range(100):
            if proxy.signal()["open"] == 0 and records:
                break
            threading.Event().wait(0.05)
    finally:
        proxy.close()
    assert proxy.signal()["open"] == 0 and proxy.signal()["opened_total"] == 1
    assert [row["outcome"] for row in records] == ["closed"]


@pytest.mark.skipif(os.name != "posix", reason="Unix socket")
def test_a_forwarded_plain_request_counts_as_bytes_sent(monkeypatch):
    path = Path("/tmp") / f"ar-p292-{uuid.uuid4().hex[:8]}.sock"
    proxy = JobProxy(path, extra_blocked=frozenset())
    ours, theirs = socket.socketpair()
    got = []

    def upstream():
        data = b""
        while b"\r\n\r\n" not in data:
            data += theirs.recv(4096)
        got.append(data)
        theirs.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
        theirs.close()

    threading.Thread(target=upstream, daemon=True).start()
    monkeypatch.setattr(proxy, "_connect", lambda host, port: (ours, "93.184.215.14", None))
    proxy.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(10)
            sock.connect(str(path))
            sock.sendall(b"GET http://example.com/x HTTP/1.1\r\nHost: example.com\r\n\r\n")
            assert sock.recv(200).startswith(b"HTTP/1.1 204")
        for _ in range(100):
            if proxy.signal()["open"] == 0:
                break
            threading.Event().wait(0.05)
    finally:
        proxy.close()
    assert got and proxy.bytes_up == len(got[0]) > 0


class _Signal:
    def __init__(self):
        self.value = {"opened_total": 1, "open": 1, "last_close_at": None, "last_receive_at": None,
                      "model_receive_at": None}

    def signal(self):
        return dict(self.value)


def test_model_bytes_through_the_proxy_are_progress_and_are_counted():
    now = [0.0]
    proxy = _Signal()
    watch = JobWatch(limits=JobLimits(no_progress_seconds=300.0), proxy=proxy, clock=lambda: now[0])
    # A long reasoning item: bytes from the CLI's own model host, no CLI line.
    now[0], proxy.value["last_receive_at"], proxy.value["model_receive_at"] = 290.0, 250.0, 250.0
    watch.check()
    now[0] = 500.0
    watch.check()  # 250 s since the last bytes: still going.
    assert watch.kept_by_bytes == 1 and watch.summary()["kept_by_bytes"] == 1
    now[0] = 551.0
    with pytest.raises(Exception) as stopped:
        watch.check()
    assert getattr(stopped.value, "watch_reason", None) == "no_progress"


# Grok's answer around tools, Off mode and the CLI's own sandbox (items 6, 9, 11-13) ----------------------------
def test_grok_text_before_and_after_a_tool_both_stay_in_the_answer():
    from agent_rocko.cli_job_runner import _Steps, grok_line
    watch, steps = JobWatch(limits=JobLimits()), _Steps()
    for line in ({"type": "text", "data": "First part."},
                 {"type": "tool_call", "toolCallId": "a", "toolName": "read", "rawInput": {"path": "x"}},
                 {"type": "tool_call_update", "toolCallId": "a", "status": "completed", "rawOutput": {}},
                 {"type": "text", "data": "Second part."}):
        grok_line(line, watch, steps)
    assert steps.final_text == "First part.\nSecond part."


def test_trailing_review_json_extracts_grok_multiturn_verdict_strictly():
    from agent_rocko.cli_job_fabric import _trailing_review_json
    from agent_rocko.orchestration_review import parse_workflow_review

    plan_sha = "a" * 64
    ev_sha = "b" * 64
    verdict_json = (
        f'{{"schema_version":2,"plan_sha256":"{plan_sha}","verdict":"approved",'
        f'"summary":"Verified.","evidence_sha256":["{ev_sha}"],'
        f'"blocking_findings":[],"suggested_tasks":[]}}'
    )
    narration = (
        "I'll independently review the worker output.\n"
        "Checking the artifacts and lifecycle evidence.\n\n"
        + verdict_json
    )
    extracted = _trailing_review_json(narration)
    assert extracted == verdict_json
    parsed = parse_workflow_review(extracted, [ev_sha], plan_sha256=plan_sha, worker_ids=["w1"])
    assert parsed["verdict"] == "approved"

    # Trailing non-whitespace prose after the JSON object must NOT be accepted.
    assert _trailing_review_json(narration + "\nExtra trailing note") is None
    # Duplicate keys are still caught by parse_workflow_review because raw JSON is preserved.
    dup = verdict_json.replace('"verdict":"approved"', '"verdict":"approved","verdict":"rejected"')
    dup_extracted = _trailing_review_json("Narration.\n\n" + dup)
    assert dup_extracted == dup
    with pytest.raises(ValueError, match="invalid finite JSON review"):
        parse_workflow_review(dup_extracted, [ev_sha], plan_sha256=plan_sha, worker_ids=["w1"])


def test_each_cli_has_its_own_off_hosts_and_a_user_list_replaces_them():
    assert OFF_HOSTS_SEED["codex"] == {"chatgpt.com", "auth.openai.com"}
    assert {"api.anthropic.com", "platform.claude.com"} == OFF_HOSTS_SEED["claude-sdk"]
    assert {"auth.x.ai", "accounts.x.ai"} <= OFF_HOSTS_SEED["grok"]
    assert not any("mixpanel" in h or h.startswith("ab.") or "oaiusercontent" in h
                   for hosts in OFF_HOSTS_SEED.values() for h in hosts)
    assert JobSettings(internet=False).off_hosts("grok") == OFF_HOSTS_SEED["grok"]
    assert JobSettings(internet=False, allowed_hosts=frozenset({"x.example"})).off_hosts("grok") == {"x.example"}


def test_codex_jobs_get_no_mcp_servers_from_a_project_config_and_grok_aliases_are_off(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.cli_job_runner import job_command
    adapter = SimpleNamespace(provider_name="codex", executable="/opt/cli", reasoning_effort=None, service_tier=None,
                              route=SimpleNamespace(model="configured-default"))
    codex = job_command(adapter, copy=tmp_path, settings=JobSettings(), prompt_inside="/tmp/p", sdk_cli=None)
    assert codex[codex.index("mcp_servers={}") - 1] == "--config"
    grok = job_command(SimpleNamespace(**{**adapter.__dict__, "provider_name": "grok"}), copy=tmp_path,
                       settings=JobSettings(internet=False), prompt_inside="/tmp/p", sdk_cli=None)
    off = set(grok[grok.index("--disallowed-tools") + 1].split(","))
    assert {"Agent", "ask_user_question", "scheduler_create", "scheduler_delete", "WebSearch", "WebFetch"} <= off
    assert not off & {"AskUserQuestion", "CronCreate", "CronDelete", "DeployApp"}  # retired names: the CLI warns
    claude = job_command(SimpleNamespace(**{**adapter.__dict__, "provider_name": "claude-sdk", "reasoning_effort": "low",
                                            "executable": sys.executable}), copy=tmp_path,
                         settings=JobSettings(limits=JobLimits(ceiling_seconds=1800.0)), prompt_inside="/tmp/p",
                         sdk_cli=None)
    assert claude[claude.index("--timeout-seconds") + 1] == "1800"


OFF_CLI = r'''#!{python} -I
import json, socket, sys
sys.stdin.read()
def reach(target):
    with socket.create_connection(("127.0.0.1", 3128), timeout=10) as s:
        s.sendall(f"CONNECT {{target}} HTTP/1.1\r\nHost: {{target}}\r\n\r\n".encode())
        return s.recv(200).decode("latin-1").split("\r\n")[0]
print(json.dumps({{"type": "item.completed", "item": {{"id": "m", "type": "agent_message",
                                                       "text": reach("example.com:443")}}}}), flush=True)
'''

NESTED_CLI = r'''#!{python} -I
import json, subprocess, sys
sys.stdin.read()
print(json.dumps({{"type": "item.started", "item": {{"id": "c", "type": "command_execution", "command": "busy"}}}}),
      flush=True)
busy = "import time\nend=time.time()+75\nwhile time.time()<end: pass"
# The CLI's own sandbox: a further user and pid namespace, as Codex makes for its commands.
done = subprocess.run(["bwrap", "--unshare-user", "--unshare-pid", "--die-with-parent", "--ro-bind", "/", "/",
                       "--proc", "/proc", "--dev", "/dev", sys.executable, "-c", busy])
print(json.dumps({{"type": "item.completed", "item": {{"id": "m", "type": "agent_message",
                                                       "text": f"nested done {{done.returncode}}"}}}}), flush=True)
'''


def _fake_job(area, source, *, settings):
    from types import SimpleNamespace
    (area / "prog" / "bin").mkdir(parents=True)
    fake = area / "prog" / "bin" / "fakecli"
    fake.write_text(source.format(python=sys.executable))
    fake.chmod(0o755)
    project = area / "project"
    project.mkdir()
    (project / "README.md").write_text("x\n")
    adapter = SimpleNamespace(provider_name="codex", login_environment_name=None,
                              process_group_recovery_supported=True, reasoning_effort=None, service_tier=None,
                              executable=str(fake), environment={},
                              route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))
    copy = make_job_copy(project, area / "copy")
    return cli_job_runner.run_cli_job(adapter, copy=copy, prompt="go", job_root=area / "job", settings=settings)


@posix_root
def test_internet_off_lets_a_job_reach_only_its_cli_s_own_hosts(area, monkeypatch):
    home_at_diff, real_diff = [], cli_job_runner.job_diff
    monkeypatch.setattr(cli_job_runner, "job_diff",
                        lambda box, records, base, **more: home_at_diff.append(box.home.exists()) or real_diff(
                            box, records, base, **more))
    outcome = _fake_job(area, OFF_CLI, settings=JobSettings(internet=False))
    assert outcome.ok, outcome
    assert home_at_diff == [False]  # The job's home (and any copied login) is gone before anything else runs.
    assert outcome.final_text == "HTTP/1.1 403 Forbidden"
    assert [row["reason"] for row in outcome.proxy["refusals"]] == ["not_on_allowlist"]
    assert outcome.proxy["opened_total"] == 0


@posix_root
def test_a_tool_inside_the_cli_s_own_sandbox_is_seen_working(area):
    outcome = _fake_job(area, NESTED_CLI, settings=JobSettings(limits=JobLimits(no_progress_seconds=60.0)))
    assert outcome.ok, outcome
    assert outcome.final_text == "nested done 0" and outcome.watch["seconds"] >= 75
