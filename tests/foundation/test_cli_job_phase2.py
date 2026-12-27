"""Phase 2 (auditor 183000 and the answers to 185341): CLI jobs with their own tools inside AR's workflows.

Real processes under real bwrap where the OS is the check (the read-only reviewer copy, continue_copy, the copy
maker); plain units for the choices AR makes (settings, scope capture, the review judgment, start_change's review).
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_runner
from agent_rocko.cli_job_proxy import JobProxy
from agent_rocko.cli_job_sandbox import JobSandbox
from agent_rocko.cli_job_watch import JobLimits, JobWatch

SANDBOX = pytest.mark.skipif(not JobSandbox.available() or os.geteuid() != 0,
                             reason="the job sandbox needs Linux, bwrap and AR's root service user")


def _git(*args, cwd):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t.invalid", *args], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout


@pytest.fixture
def area():
    root = Path("/var/tmp/ar-p2-phase2-tests") / uuid.uuid4().hex[:12]
    project = root / "project"
    project.mkdir(parents=True)
    (project / "app.py").write_text("print('one')\n")
    (project / "keep.txt").write_text("kept\n")
    (project / "gone.txt").write_text("to be removed\n")
    _git("init", "-q", cwd=project)
    _git("add", "-A", cwd=project)
    _git("commit", "-qm", "base", cwd=project)
    yield root
    shutil.rmtree(root, ignore_errors=True)


# The copy: AR's record beside it, and the user's working state read as files -----------------------------------------

def test_the_copy_carries_working_state_as_files_and_never_runs_a_repo_filter(area):
    project = area / "project"
    marker = area / "FILTER-RAN"
    script = area / "filter.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    script.chmod(0o755)
    # A clean and a textconv filter on every file: `git diff` in the user's repo would run them as AR.
    _git("config", "filter.x.clean", str(script), cwd=project)
    _git("config", "diff.x.textconv", str(script), cwd=project)
    (project / ".git" / "info" / "attributes").write_text("* filter=x diff=x\n")
    (project / "app.py").write_text("print('uncommitted')\n")
    (project / "gone.txt").unlink()
    (project / "new.txt").write_text("untracked\n")
    (project / "link").symlink_to("keep.txt")
    copy = cli_job_runner.make_job_copy(project, area / "jobs" / "copy")
    assert not marker.exists()
    assert (copy / "app.py").read_text() == "print('uncommitted')\n"
    assert not (copy / "gone.txt").exists() and (copy / "new.txt").read_text() == "untracked\n"
    assert os.readlink(copy / "link") == "keep.txt"
    assert _git("status", "--porcelain", cwd=copy) == ""  # All of it is the copy's base commit.
    record = cli_job_runner.read_job_copy_record(copy)
    assert record["base"] == _git("rev-parse", "HEAD", cwd=copy).strip() and record["seconds"] >= 0
    assert cli_job_runner.job_copy_record(copy).parent == copy.parent  # Outside what the job can write.


def test_a_tracked_link_in_the_clone_never_carries_a_write_outside_the_copy(area):
    project = area / "project"
    outside = area / "outside"
    outside.mkdir()
    (project / "dir").symlink_to(outside)
    _git("add", "dir", cwd=project)
    _git("commit", "-qm", "a link", cwd=project)
    (project / "dir").unlink()
    (project / "dir").mkdir()
    (project / "dir" / "x.txt").write_text("would land outside\n")  # Untracked, under the tracked link's name.
    copy = cli_job_runner.make_job_copy(project, area / "jobs" / "copy")
    assert list(outside.iterdir()) == []
    with pytest.raises(ValueError, match="link"):
        cli_job_runner.safe_copy_target(copy, "dir/x.txt")


def test_the_copy_record_is_refused_when_it_is_a_link_or_has_no_start_commit(area):
    copy = cli_job_runner.make_job_copy(area / "project", area / "jobs" / "copy")
    record = cli_job_runner.job_copy_record(copy)
    saved = record.read_text()
    record.write_text(json.dumps({"base": "HEAD"}))
    with pytest.raises(ValueError, match="start commit"):
        cli_job_runner.read_job_copy_record(copy)
    record.unlink()
    (area / "elsewhere.json").write_text(saved)
    record.symlink_to(area / "elsewhere.json")
    with pytest.raises(ValueError, match="regular file"):
        cli_job_runner.read_job_copy_record(copy)


@SANDBOX
def test_a_backup_continues_from_a_fresh_copy_with_the_first_jobs_patch_applied_in_the_sandbox(area):
    project = area / "project"
    first = cli_job_runner.make_job_copy(project, area / "jobs" / "copy-1")
    (first / "app.py").write_text("print('first job')\n")
    (first / "made.txt").write_text("made by the first job\n")
    (first / ".git" / "hooks" / "post-checkout").write_text("#!/bin/sh\ntouch /var/tmp/ar-p2-hook-ran\n")
    patch = area / "first.patch"
    _git("add", "-A", cwd=first)
    patch.write_bytes(subprocess.run(["git", "-C", str(first), "diff", "--cached", "--binary"],
                                     capture_output=True, check=True).stdout)
    second = cli_job_runner.continue_copy(project, area / "jobs" / "copy-2", patch=patch, provider="codex",
                                          job_root=area / "jobs" / "prepare")
    assert (second / "app.py").read_text() == "print('first job')\n"
    assert (second / "made.txt").read_text() == "made by the first job\n"
    assert not (second / ".git" / "hooks" / "post-checkout").exists()  # The first job's tree stays behind.
    base = cli_job_runner.read_job_copy_record(second)["base"]
    assert base == _git("rev-parse", "HEAD", cwd=second).strip()
    assert "app.py" in _git("status", "--porcelain", cwd=second)  # The patch sits on top of the fresh base.
    bad = area / "bad.patch"
    bad.write_text("not a patch\n")
    # 319a: a patch git itself refuses (here: not a patch at all) is named as that, and the copy it made is gone.
    with pytest.raises(cli_job_runner.PatchRefused, match="git would not apply its kept patch"):
        cli_job_runner.continue_copy(project, area / "jobs" / "copy-3", patch=bad, provider="codex",
                                     job_root=area / "jobs" / "prepare-3")
    assert not (area / "jobs" / "copy-3").exists()


# The reviewer's copy is read-only by the OS ---------------------------------------------------------------------------

INSIDE_REVIEW = r'''
import json, os, sys
checks = {}
def attempt(name, fn):
    try:
        checks[name] = {"ok": True, "value": fn()}
    except BaseException as error:
        checks[name] = {"ok": False, "errno": getattr(error, "errno", None)}
attempt("write_existing", lambda: open("app.py", "a").write("x"))
attempt("write_new", lambda: open("new.txt", "w").write("x"))
attempt("mkdir", lambda: os.mkdir("folder"))
attempt("read", lambda: open("app.py").read())
attempt("write_tmp", lambda: open("/tmp/notes.txt", "w").write("x"))
attempt("env", lambda: {k: os.environ.get(k) for k in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")})
sys.path.insert(0, os.getcwd())
attempt("import", lambda: __import__("helper").VALUE)
print(json.dumps(checks))
'''


@SANDBOX
def test_a_reviewer_copy_is_bound_read_only_and_python_writes_no_bytecode_into_it(area, installed_cli_programs):
    gate = installed_cli_programs / "native_cli_launch.py"
    python = cli_job_runner.job_tools_python()
    assert python
    project = area / "project"
    (project / "helper.py").write_text("VALUE = 7\n")
    _git("add", "-A", cwd=project)
    _git("commit", "-qm", "helper", cwd=project)
    copy = cli_job_runner.make_job_copy(project, area / "jobs" / "review")
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "jobs" / "root", program_paths=(gate,),
                     read_only_copy=True)
    box.prepare()
    (box.job_root / "tmp" / "inside.py").write_text(INSIDE_REVIEW)
    proxy = JobProxy(box.proxy_socket)
    proxy.start()
    try:
        done = subprocess.run([*box.bwrap_prefix(), python, "-I", str(gate), *box.gate_arguments(),
                               python, "/tmp/inside.py"], input=b"\x01", capture_output=True, timeout=240,
                              env=box.environment({"LANG": "C.UTF-8"}))
    finally:
        proxy.close()
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout.decode().strip().splitlines()[-1])
    for name in ("write_existing", "write_new", "mkdir"):
        assert got[name]["ok"] is False and got[name]["errno"] == errno.EROFS, (name, got[name])
    assert got["read"]["value"] == "print('one')\n" and got["write_tmp"]["ok"] and got["import"]["value"] == 7
    assert got["env"]["value"] == {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": "/tmp/pycache"}
    assert not (copy / "__pycache__").exists() and _git("status", "--porcelain", cwd=copy) == ""
    # The after-job steps (AR's git in the sandbox) still get a writable copy; a worker's copy is never read-only.
    def binds(prefix):
        return [prefix[i] for i in range(len(prefix) - 1) if prefix[i + 1] == str(copy)]
    assert "--ro-bind" in binds(box.bwrap_prefix()) and "--bind" in binds(box.bwrap_prefix(after_job=True))
    worker = JobSandbox(provider="codex", copy=copy, job_root=area / "jobs" / "w")
    assert "--bind" in binds(worker.bwrap_prefix()) and "--ro-bind" not in binds(worker.bwrap_prefix())
    worker_env = worker.environment()
    assert worker_env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert worker_env["PYTHONPYCACHEPREFIX"] == "/tmp/pycache"


@SANDBOX
def test_a_job_can_run_python_by_that_name_when_the_system_has_only_python3(area, monkeypatch, installed_cli_programs):
    gate = installed_cli_programs / "native_cli_launch.py"
    python = cli_job_runner.job_tools_python()
    assert python
    # Trial run 3: Grok's first test command, `python -m unittest ...`, failed in the job: the distro has only
    # /usr/local/bin/python3. Source300: a `python` link to it, last on the job's PATH (a real `python` would win).
    from agent_rocko import cli_job_sandbox
    copy = cli_job_runner.make_job_copy(area / "project", area / "jobs" / "py")
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "jobs" / "py-root", program_paths=(gate,))
    box.prepare()
    proxy = JobProxy(box.proxy_socket)
    proxy.start()

    def run(prefix):
        return subprocess.run([*prefix, python, "-I", str(gate), *box.gate_arguments(), "/bin/sh", "-c",
                               "command -v python; python -c 'import sys; print(sys.version_info[0])'"],
                              input=b"\x01", capture_output=True, timeout=240, env=box.environment({"LANG": "C.UTF-8"}))
    try:
        done = run(box.bwrap_prefix())
        assert done.returncode == 0, done.stderr[-2000:]
        # An installed system python wins the PATH search. Otherwise the sandbox supplies the link.
        installed = shutil.which("python", path=":".join(cli_job_sandbox.SYSTEM_BIN))
        assert done.stdout.decode().split() == [installed or cli_job_sandbox.JOB_BIN + "/python", "3"]
        if not installed:
            assert box.environment()["PATH"].endswith(":/bin:" + cli_job_sandbox.JOB_BIN)
        # A system that has its own `python` gets no link: that one is used.
        monkeypatch.setattr(cli_job_sandbox, "python_fallback", lambda: None)
        assert cli_job_sandbox.JOB_BIN not in box.bwrap_prefix()
    finally:
        proxy.close()


def test_each_cli_runs_in_its_own_read_only_mode_for_a_review():
    settings = cli_job_runner.JobSettings()
    codex = SimpleNamespace(provider_name="codex", executable="/opt/codex", reasoning_effort=None, service_tier=None,
                            route=SimpleNamespace(model="m"))
    command = cli_job_runner.job_command(codex, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                         sdk_cli=None, reviewer=True)
    assert command[command.index("--sandbox") + 1] == "read-only"
    command = cli_job_runner.job_command(codex, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                         sdk_cli=None)
    assert command[command.index("--sandbox") + 1] == "workspace-write"
    grok = SimpleNamespace(provider_name="grok", executable="/opt/grok", reasoning_effort=None, service_tier=None,
                           route=SimpleNamespace(model="m"))
    # Without AR's MCP bridge (`tools=None`), Grok keeps its inner read-only/workspace sandbox.
    assert cli_job_runner.job_command(grok, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                      sdk_cli=None, reviewer=True)[
        cli_job_runner.job_command(grok, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                   sdk_cli=None, reviewer=True).index("--sandbox") + 1
    ] == "read-only"
    assert cli_job_runner.job_command(grok, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                      sdk_cli=None)[
        cli_job_runner.job_command(grok, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                   sdk_cli=None).index("--sandbox") + 1
    ] == "workspace"
    # With AR's MCP bridge attached (`tools` set), disable Grok's inner Landlock sandbox so the MCP bridge
    # can write `/run/ar-job/bridge.*` and connect to `/run/ar-job/tools.sock` inside AR's outer bwrap.
    for kw in ({"chat": True}, {"reviewer": True}, {}):
        cmd = cli_job_runner.job_command(grok, copy=Path("/c"), settings=settings, prompt_inside="/tmp/p",
                                         sdk_cli=None, tools="/usr/local/bin/python3", **kw)
        assert cmd[cmd.index("--sandbox") + 1] == "disabled"


def test_the_claude_reviewer_has_read_tools_only():
    from agent_rocko import claude_sdk_worker as worker
    sdk = SimpleNamespace(ClaudeAgentOptions=lambda **options: options)
    options = worker.job_options(sdk, model="m", effort=None, max_output_tokens=1, timeout_seconds=1,
                                 proxy_port=3128, internet=False, cli_path=None, read_only=True)
    assert set(options["allowed_tools"]) == {"Read", "Glob", "Grep"}
    assert {"Write", "Edit", "MultiEdit", "NotebookEdit", "Task", "Agent"} <= set(options["disallowed_tools"])
    options = worker.job_options(sdk, model="m", effort=None, max_output_tokens=1, timeout_seconds=1,
                                 proxy_port=3128, internet=True, cli_path=None)
    assert {"Write", "Edit", "WebFetch"} <= set(options["allowed_tools"])


def test_an_own_hosts_list_saved_empty_refuses_the_job_before_anything_runs(tmp_path):
    adapter = SimpleNamespace(provider_name="grok", process_group_recovery_supported=True)
    if not JobSandbox.available():
        pytest.skip("the job sandbox needs Linux and bwrap")
    with pytest.raises(cli_job_runner.SandboxUnavailable, match="own-hosts list is empty"):
        cli_job_runner.run_cli_job(adapter, copy=tmp_path, prompt="x", job_root=tmp_path / "job",
                                   settings=cli_job_runner.JobSettings(internet=False, allowed_hosts=frozenset()))
    assert not (tmp_path / "job").exists()
    assert cli_job_runner.JobSettings().off_hosts("grok") == cli_job_runner.OFF_HOSTS_SEED["grok"]


def test_a_job_area_keeps_the_proxy_socket_inside_the_unix_limit_under_ars_state_root(tmp_path):
    # PR5K1: <state root>/cli-jobs/<66-char token>/<token>/run-N-x/run/proxy.sock was 150+ bytes; the bind failed.
    from agent_rocko.cli_job_fabric import _area, _fresh
    cli = SimpleNamespace(owner=SimpleNamespace(root=tmp_path))
    area = _area(cli, "new-project-" + "2" * 40 + "-" + "x" * 150, "workload-" + "e" * 120)
    assert json.loads((area / "names.json").read_text())["for"] == "workload-" + "e" * 120
    production = Path("/var/lib/agent-rocko") / area.relative_to(tmp_path)
    run = _fresh(production, "run", 9999)
    assert JobSandbox.proxy_socket.fget(SimpleNamespace(job_root=run)) == run / "run" / "proxy.sock"
    assert cli_job_runner.proxy_socket_fits(run)
    real = _fresh(area, "run", 1) / "run"
    if cli_job_runner.proxy_socket_fits(real.parent) and os.name == "posix":
        real.mkdir(parents=True)
        listener = socket.socket(socket.AF_UNIX)
        try:
            listener.bind(str(real / "proxy.sock"))  # The OS is the check.
        finally:
            listener.close()


def test_a_job_root_too_deep_for_its_socket_is_refused_typed_before_anything_runs(tmp_path):
    adapter = SimpleNamespace(provider_name="grok", process_group_recovery_supported=True)
    if not JobSandbox.available():
        pytest.skip("the job sandbox needs Linux and bwrap")
    deep = tmp_path / ("d" * 120)
    assert not cli_job_runner.proxy_socket_fits(deep)
    with pytest.raises(cli_job_runner.SandboxUnavailable, match="too deep for its network socket"):
        cli_job_runner.run_cli_job(adapter, copy=tmp_path, prompt="x", job_root=deep)
    assert not deep.exists()


def test_an_os_error_from_a_job_is_a_typed_failure_so_retry_or_backup_applies():
    from agent_rocko.cli_job_fabric import OwnToolsError, _run_job

    class Cli:
        def run_job(self, job, *, cancellation=None):
            raise OSError("AF_UNIX path too long")

    with pytest.raises(OwnToolsError) as raised:
        _run_job(Cli(), lambda adapter, cancel: None, None)
    assert raised.value.code == "cli_job_failed" and "AF_UNIX path too long" in str(raised.value)


def test_a_refused_sandbox_moves_to_the_next_route_and_so_does_a_real_os_error():
    """Source318a (the auditor's fix 9): a refusal keeps its own name and moves on, since it can be one route's own
    problem (its program folder, login file, hosts list). Only a changed project stops the step on every route."""
    from agent_rocko.cli_job_fabric import OwnToolsError, _prepare
    from agent_rocko.cli_job_sandbox import SandboxUnavailable
    from agent_rocko.model_failure_steps import next_step

    def refuse():
        raise SandboxUnavailable("The job folder is too deep for its network socket")

    with pytest.raises(OwnToolsError) as refused:
        _prepare(refuse)
    assert refused.value.code == "cli_sandbox_unavailable" and next_step(refused.value.code) == "fallback"
    assert next_step("cli_job_project_changed") is None

    def broken():
        raise OSError("No space left on device")

    with pytest.raises(OwnToolsError) as failed:
        _prepare(broken)
    assert failed.value.code == "cli_job_copy_failed" and next_step(failed.value.code) == "fallback"
    assert next_step("cli_job_failed") == "fallback"


def test_a_claude_jobs_token_counts_reach_the_workflows_usage():
    steps = cli_job_runner._Steps()
    watch = SimpleNamespace(other_event=lambda: None)
    cli_job_runner.claude_line({"schema_version": 1, "job": True, "result_shape": {"fields": []},
                                "usage": {"input_tokens": 1200, "output_tokens": 340,
                                          "cache_read_input_tokens": 9000}}, watch, steps)
    assert steps.usage == {"input_tokens": 1200, "output_tokens": 340, "cache_read_input_tokens": 9000}
    assert steps.largest_prompt_tokens == 0  # Source298: the SDK result is the job's total, not one call.
    from agent_rocko.cli_job_fabric import _job_usage
    usage = _job_usage({"usage": steps.usage})
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (10200, 340, 10540)
    codex = _job_usage({"usage": {"input_tokens": 1200, "cached_input_tokens": 800, "output_tokens": 50}})
    assert codex.prompt_tokens == 1200  # Codex's cached part is inside its input, not on top of it.
    assert _job_usage({"usage": {}}) is None


# Source295 (auditor 203000) -----------------------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "posix", reason="Unix socket")
def test_an_off_job_cannot_reach_a_telemetry_subdomain_of_its_own_model_host():
    socket_path = Path("/tmp") / f"ar-p2-{uuid.uuid4().hex[:8]}.sock"
    seed = cli_job_runner.OFF_HOSTS_SEED["codex"]
    proxy = JobProxy(socket_path, mode="allowlist", allowed_hosts=seed, model_hosts=seed)
    assert not proxy._host_allowed("ab.chatgpt.com")  # Checked first, so a broken rule never dials out below.
    proxy.start()
    try:
        with socket.socket(socket.AF_UNIX) as client:  # A real CONNECT, as the CLI's telemetry would send it.
            client.connect(str(socket_path))
            client.sendall(b"CONNECT ab.chatgpt.com:443 HTTP/1.1\r\nHost: ab.chatgpt.com:443\r\n\r\n")
            assert client.recv(64).startswith(b"HTTP/1.1 403")
    finally:
        proxy.close()
        socket_path.unlink(missing_ok=True)
    assert proxy.refusal_counts == {"ab.chatgpt.com": {"not_on_allowlist": 1}}
    assert not proxy.is_model_host("ab.chatgpt.com") and proxy.is_model_host("chatgpt.com")
    from agent_rocko.cli_job_proxy import host_listed
    assert host_listed("eu.api.example", {"*.api.example"}) and not host_listed("api.example", {"*.api.example"})


def test_a_hosts_list_takes_an_explicit_subdomain_entry_and_the_five_job_settings_are_ordinary():
    from agent_rocko.harness_settings import PERSON_ONLY_SETTINGS, normalize_settings, person_only_changes
    saved = normalize_settings(_settings(cli_own_hosts={"codex": ["chatgpt.com", "*.Example.com"]}))
    assert saved["cli_own_hosts"] == {"codex": ["*.example.com", "chatgpt.com"]}
    with pytest.raises(ValueError, match="own-hosts list"):
        normalize_settings(_settings(cli_own_hosts={"codex": ["*.*.example.com"]}))
    changes = {"cli_worker_tools": "own", "cli_worker_tools_routes": {"codex": "own"}, "cli_reviewer_tools": "own",
               "cli_job_internet": False, "cli_own_hosts": {"codex": ["chatgpt.com", "evil.example"]}}
    for key, value in changes.items():  # setparity1: ordinary settings; a model's save changes them.
        assert key not in PERSON_ONLY_SETTINGS
        assert person_only_changes(_settings(), _settings(**{key: value})) == []


@SANDBOX
def test_a_finished_jobs_unreadable_change_list_is_refused_from_real_git_in_its_sandbox(area, monkeypatch):
    from agent_rocko.cli_job_fabric import _diff_readable
    copy = cli_job_runner.make_job_copy(area / "project", area / "jobs" / "copy")
    (copy / "app.py").write_text("print('changed by the job')\n")
    box = JobSandbox(provider="codex", copy=copy, job_root=area / "jobs" / "root")
    box.prepare()
    records = area / "jobs" / "records"
    records.mkdir()
    monkeypatch.setattr(cli_job_runner, "MAX_NAMES_BYTES", 0)  # Any real names list is now "too large".
    try:
        diff = cli_job_runner.job_diff(box, records, cli_job_runner.read_job_copy_record(copy)["base"])
    finally:
        box.remove()
    assert diff["patch_bytes"] > 0 and not (records / "diff.names").exists()
    with pytest.raises(ValueError, match="missing or too large"):
        _diff_readable(SimpleNamespace(diff=diff, records=str(records)))
    # Source318a: the diff step's own plain words come first, its code after them.
    with pytest.raises(ValueError, match=r"^it stalled \(diff_stalled\)$"):
        _diff_readable(SimpleNamespace(diff={"error": "diff_stalled", "detail": "it stalled"}, records=str(records)))
    with pytest.raises(ValueError, match=r"gave no result \(diff_timeout\)$"):
        _diff_readable(SimpleNamespace(diff={"error": "diff_timeout"}, records=str(records)))
    with pytest.raises(ValueError, match=r"\(diff_timeout\)$"):  # An error beside a byte count still stops it.
        _diff_readable(SimpleNamespace(diff={"error": "diff_timeout", "patch_bytes": 0}, records=str(records)))
    with pytest.raises(ValueError, match=r"gave no result \(no result\)$"):
        _diff_readable(SimpleNamespace(diff={}, records=str(records)))
    _diff_readable(SimpleNamespace(diff={"patch_bytes": 0}, records=str(records)))  # Nothing changed: fine.


def _outcome(job_root, *, ok, patch=b"", diff=None, code=None):
    records = Path(job_root) / "records"
    records.mkdir(parents=True)
    if patch:
        (records / "diff.patch").write_bytes(patch)
    return SimpleNamespace(ok=ok, code=code, stopped_by=None if ok else "gone_quiet", message=None, provider="codex",
                           final_text="done", steps=[], watch={"seconds": 1.0}, copy_seconds=0.01, context={},
                           records=str(records), diff=diff if diff is not None else {"patch_bytes": len(patch)})


def _worker_seam(area, monkeypatch, outcomes):
    """run_worker itself: AR's real area, state, copies and checks; the CLI job and the live workspace authority are
    the only stand-ins."""
    from agent_rocko import cli_job_fabric as fab
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.adapter, cli.row = SimpleNamespace(root=area / "state"), SimpleNamespace(provider_name="codex"), {
        "id": "codex"}
    cli.run_job = lambda job, *, cancellation=None: job(cli.adapter, cancellation)
    copies = []

    def run_cli_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, tmp_files):
        copies.append(Path(copy))
        return outcomes.pop(0)(Path(copy), Path(job_root))

    monkeypatch.setattr(cli_job_runner, "run_cli_job", run_cli_job)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (area / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: cli_job_runner.JobSettings())

    def run():
        # Source339a (b): the task's grant, read again before the copy and before the capture, is active.
        fabric = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(
            assignment_context=lambda capsule_id, original: {"state": "active", "options": {
                "experiment_id": "exp-1", "editable_paths": ["app.py"]}}))
        return fab.run_worker(fabric, executor=cli, capsule_id="w1",
                              spec={"workload_id": "edit"}, request=SimpleNamespace(request_id="r"), prompt="Do it.",
                              workspace_task={"options": {"experiment_id": "exp-1", "editable_paths": ["app.py"]}},
                              workflow_context={"original_request": {"origin": "stand-in"}})
    return fab, run, copies


def test_a_finished_job_whose_changes_cant_be_read_stops_typed_and_its_patch_carries_on(area, monkeypatch):
    from agent_rocko.model_failure_steps import next_step
    fab, run, copies = _worker_seam(area, monkeypatch, [
        lambda copy, root: _outcome(root, ok=True, patch=b"diff --git a/app.py b/app.py\n",
                                    diff={"error": "diff_failed"})])
    with pytest.raises(fab.OwnToolsError) as stopped:
        run()
    assert stopped.value.code == "cli_job_capture_failed" and next_step(stopped.value.code) == "fallback"
    area_dir, = (area / "state" / "cli-jobs").glob("*/*")
    last = json.loads((area_dir / "state.json").read_text())["runs"][-1]
    assert last["ok"] is False and last["code"] == "cli_job_capture_failed" and last["patch"]  # A backup continues it.


def test_a_stopped_job_with_no_patch_gets_a_fresh_copy_and_a_finished_one_does_too(area, monkeypatch):
    def half_done(copy, root):
        (copy / "app.py").write_text("half-done\n")  # The job wrote its tree, then stopped with no patch saved.
        return _outcome(root, ok=False)

    fab, run, copies = _worker_seam(area, monkeypatch, [half_done, lambda copy, root: _outcome(root, ok=False)])
    for _ in range(2):
        with pytest.raises(fab.OwnToolsError):
            run()
    assert copies[0] != copies[1] and (copies[1] / "app.py").read_text() == "print('one')\n"  # Never the job's tree.
    monkeypatch.setattr(fab, "capture", lambda *args, **kwargs: {"included": [], "outside": []})
    monkeypatch.setattr(fab, "_result", lambda *args, **kwargs: "the step's result")  # Not what this test checks.
    fab2, run2, copies2 = _worker_seam(area / "second", monkeypatch, [
        lambda copy, root: _outcome(root, ok=True), lambda copy, root: _outcome(root, ok=True)])
    (area / "second").mkdir()
    shutil.copytree(area / "project", area / "second" / "project")
    run2()
    run2()
    assert copies2[0] != copies2[1]  # sw24 (B): a repair round after a finished job: a fresh copy, never the kept one.


@SANDBOX
def test_a_backup_carries_the_first_jobs_patch_on_and_onto_a_changed_project_when_git_takes_it(
        area, monkeypatch):

    def first(copy, root):
        (copy / "app.py").write_text("print('first job')\n")
        _git("add", "-A", cwd=copy)
        patch = subprocess.run(["git", "-C", str(copy), "diff", "--cached", "--binary", "HEAD"],
                               capture_output=True, check=True).stdout
        return _outcome(root, ok=False, patch=patch)

    fab, run, copies = _worker_seam(area, monkeypatch, [first, first, first])
    with pytest.raises(fab.OwnToolsError):
        run()
    with pytest.raises(fab.OwnToolsError):  # Same project: the backup gets a fresh copy with the first patch.
        run()
    assert (copies[1] / "app.py").read_text() == "print('first job')\n"
    (area / "project" / "keep.txt").write_text("the person edited this meanwhile\n")
    with pytest.raises(fab.OwnToolsError):  # sw24 (D): the base moved, git takes the patch there, and the job runs.
        run()
    assert len(copies) == 3 and (copies[2] / "app.py").read_text() == "print('first job')\n"
    assert (copies[2] / "keep.txt").read_text() == "the person edited this meanwhile\n"
    assert cli_job_runner.read_job_copy_record(copies[2])["base_moved"] is True


# Proxy bytes: only the CLI's own model hosts are model progress ------------------------------------------------------

class _Signal:
    def __init__(self):
        self.value = {"opened_total": 1, "open": 1, "last_close_at": None, "last_receive_at": None,
                      "model_receive_at": None}

    def signal(self):
        return dict(self.value)


def test_bytes_from_another_host_never_keep_a_quiet_job_alive():
    now, proxy = [0.0], _Signal()
    watch = JobWatch(limits=JobLimits(no_progress_seconds=300.0), proxy=proxy, clock=lambda: now[0])
    now[0], proxy.value["last_receive_at"] = 290.0, 280.0  # Telemetry or a background download, no tool open.
    watch.check()
    now[0] = 301.0
    with pytest.raises(Exception) as stopped:
        watch.check()
    assert getattr(stopped.value, "watch_reason", None) == "no_progress" and watch.kept_by_bytes == 0


def test_another_hosts_bytes_count_as_tool_input_only_while_a_tool_runs():
    now, proxy = [0.0], _Signal()
    watch = JobWatch(limits=JobLimits(), proxy=proxy, clock=lambda: now[0])
    watch.open_tools["t1"] = "pip install"
    now[0], proxy.value["last_receive_at"] = 50.0, 45.0
    watch.check()
    assert watch.tool_activity_at == 45.0
    watch.open_tools.clear()
    now[0], proxy.value["last_receive_at"] = 60.0, 58.0
    watch.check()
    assert watch.tool_activity_at == 45.0  # No tool open: not tool I/O either.


def test_kept_by_bytes_counts_each_stretch_of_a_minute_or_more_once():
    now, proxy = [0.0], _Signal()
    watch = JobWatch(limits=JobLimits(no_progress_seconds=600.0), proxy=proxy, clock=lambda: now[0])
    for at in (30.0, 61.0, 90.0, 120.0):  # One stretch: model bytes only, from 0 s onward.
        now[0] = proxy.value["model_receive_at"] = proxy.value["last_receive_at"] = at
        watch.check()
    assert watch.kept_by_bytes == 1
    watch.other_event()  # A CLI line: the stretch ends.
    for at in (130.0, 150.0):  # Under a minute since that line: not counted.
        now[0] = proxy.value["model_receive_at"] = proxy.value["last_receive_at"] = at
        watch.check()
    assert watch.kept_by_bytes == 1
    for at in (200.0, 260.0):
        now[0] = proxy.value["model_receive_at"] = proxy.value["last_receive_at"] = at
        watch.check()
    assert watch.kept_by_bytes == 2


def test_the_proxy_marks_model_host_bytes_and_counts_refusals_per_host_and_reason(tmp_path):
    socket_path = Path("/tmp") / f"ar-p2-{uuid.uuid4().hex[:8]}.sock"
    proxy = JobProxy(socket_path, mode="allowlist", allowed_hosts=frozenset({"api.example.com"}),
                     model_hosts=frozenset({"Example.com.", "*.models.example"}))
    assert proxy.is_model_host("EXAMPLE.COM") and proxy.is_model_host("eu.models.example")
    assert not proxy.is_model_host("api.example.com")  # Exact unless the entry says "*." (auditor 203000 item 3).
    assert not proxy.is_model_host("example.com.evil.net") and not proxy.is_model_host("notexample.com")
    assert not proxy.is_model_host("models.example")
    proxy.start()
    try:
        for target in ("other.example:443", "other.example:443", "127.0.0.1:443", "api.example.com:22"):
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(str(socket_path))
                client.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
                assert client.recv(64).startswith(b"HTTP/1.1 403")
    finally:
        proxy.close()
        socket_path.unlink(missing_ok=True)
    assert proxy.refusal_counts == {"other.example": {"not_on_allowlist": 2}, "127.0.0.1": {"not_on_allowlist": 1},
                                    "api.example.com": {"port": 1}}
    assert proxy.signal()["model_receive_at"] is None


# What the CLI reports about its window -------------------------------------------------------------------------------

def test_the_context_window_comes_only_from_what_the_cli_reported():
    recorded = []
    adapter = SimpleNamespace(_record_reported_limits=lambda shape, model: recorded.append((shape, model)))
    steps = cli_job_runner._Steps()
    steps.result_shape = {"model_usage": [
        {"model": "helper", "numbers": {"outputTokens": 5, "contextWindow": 200000}},
        {"model": "main", "numbers": {"outputTokens": 900, "contextWindow": 1000000}}]}
    report = cli_job_runner._context_report(adapter, "claude-sdk", steps)
    assert report["context_window"] == 1000000 and report["model"] == "main" and recorded[0][1] == "main"
    codex = cli_job_runner._Steps()
    codex.note_usage({"input_tokens": 1200, "cached_input_tokens": 800, "output_tokens": 50, "note": "x"},
                     per_call=False)
    codex.note_usage({"input_tokens": 300, "output_tokens": 10}, per_call=False)
    report = cli_job_runner._context_report(adapter, "codex", codex)
    # Source298: Codex reports only its turn's total, so no single call's prompt size is known.
    assert report == {"context_window": "not reported", "model": None, "largest_prompt_tokens": None,
                      "usage": {"input_tokens": 300, "output_tokens": 10}}
    assert len(recorded) == 1


def test_a_grok_jobs_largest_prompt_is_one_calls_and_its_end_line_only_sets_the_totals():
    # Trial run 2-bis, the Grok worker's last two usage lines and its end line (numbers only).
    steps = cli_job_runner._Steps()
    watch = SimpleNamespace(other_event=lambda: None)
    for line in ({"type": "usage", "usage": {"input_tokens": 2185, "cache_read_input_tokens": 98560,
                                              "output_tokens": 264}},
                 {"type": "usage", "usage": {"input_tokens": 1093, "cache_read_input_tokens": 103040,
                                              "output_tokens": 408}},
                 {"type": "end", "usage": {"input_tokens": 116454, "cache_read_input_tokens": 1509248,
                                           "output_tokens": 56477, "total_tokens": 1682179}}):
        cli_job_runner.grok_line(line, watch, steps)
    report = cli_job_runner._context_report(SimpleNamespace(), "grok", steps)
    assert report["largest_prompt_tokens"] == 104133  # 1093 + 103040, not the job's 1,625,702.
    assert report["usage"] == {"input_tokens": 116454, "cache_read_input_tokens": 1509248, "output_tokens": 56477,
                               "total_tokens": 1682179}


# Settings ------------------------------------------------------------------------------------------------------------

def _settings(**extra):
    from agent_rocko.harness_settings import defaults, normalize_settings
    return normalize_settings({**defaults(), **extra})


def test_the_tool_mode_settings_default_to_both_toolsets_and_a_route_can_differ():
    from agent_rocko.harness_settings import cli_own_hosts, cli_tools_mode
    plain = _settings()
    assert cli_tools_mode(plain, "worker", "grok") == "own" and cli_tools_mode(plain, "reviewer") == "own"
    chosen = _settings(cli_worker_tools="own", cli_reviewer_tools="own", cli_worker_tools_routes={"codex": "ar"},
                       cli_job_internet=False, cli_own_hosts={"grok": ["API.X.ai.", "auth.x.ai"], "codex": []},
                       host_review_files_over=5)
    assert cli_tools_mode(chosen, "worker", "grok") == "own" and cli_tools_mode(chosen, "worker", "codex") == "ar"
    assert cli_tools_mode(chosen, "reviewer", "codex") == "own"
    assert cli_own_hosts(chosen, "grok") == {"api.x.ai", "auth.x.ai"}
    assert cli_own_hosts(chosen, "codex") == frozenset() and cli_own_hosts(chosen, "claude-sdk") is None
    for wrong in ({"cli_worker_tools": "mine"}, {"cli_job_internet": "yes"}, {"cli_own_hosts": {"other": []}},
                  {"cli_own_hosts": {"grok": ["not a host"]}}, {"cli_own_hosts": {"grok": ["localhost"]}},
                  {"cli_worker_tools_routes": {"grok": "x"}}, {"host_review_files_over": 65}):
        with pytest.raises(ValueError):
            _settings(**wrong)


def test_the_host_review_limit_reaches_start_change_through_the_startup_environment():
    from agent_rocko.harness_settings import HOST_REVIEW_FILES_OVER_ENV, startup_environment
    snapshot = {"settings": _settings(host_review_files_over=0), "revision": 1, "sha256": ""}
    assert startup_environment(snapshot, {})[HOST_REVIEW_FILES_OVER_ENV] == "0"
    plain = {"settings": _settings(), "revision": 1, "sha256": ""}
    assert HOST_REVIEW_FILES_OVER_ENV not in startup_environment(plain, {})


# start_change: the host adds review, and a change nothing checks is refused ------------------------------------------

def _change(**extra):
    return {"command_id": "c1", "project": "p", "editable_paths": ["a.py"], "goal": "Do it.", "worker_route": "w",
            **extra}


TEST = {"runtime": "python", "arguments": ["-m", "pytest"], "timeout_seconds": 60}


def test_the_host_adds_one_reviewer_with_no_test_or_more_files_than_the_limit(monkeypatch):
    from agent_rocko import start_change
    from agent_rocko.harness_settings import HOST_REVIEW_FILES_OVER_ENV
    monkeypatch.delenv(HOST_REVIEW_FILES_OVER_ENV, raising=False)
    assert start_change.host_adds_review(_change()) is True  # No test.
    assert start_change.host_adds_review(_change(test_command=TEST)) is False
    four = ["a.py", "b.py", "c.py", "d.py"]
    assert start_change.host_adds_review(_change(test_command=TEST, editable_paths=four)) is True
    assert start_change.host_adds_review(_change(editable_paths=four, reviewer_routes=["r"])) is False
    monkeypatch.setenv(HOST_REVIEW_FILES_OVER_ENV, "4")
    assert start_change.host_adds_review(_change(test_command=TEST, editable_paths=four)) is False
    steps = start_change.plan(_change(), None)
    reviewers = [arguments for name, _, arguments in steps if name.startswith("reviewer")]
    assert len(reviewers) == 1 and "model_route_ref" not in reviewers[0]  # The default reviewer connection.
    workflow = next(arguments for name, _, arguments in steps if name == "workflow")
    assert [w["workload_id"] for w in workflow["workloads"]] == ["edit", "review1"]


def test_a_change_nothing_would_check_is_refused_before_any_step(monkeypatch):
    from agent_rocko import start_change
    ran = []
    runner = SimpleNamespace(preflight=lambda: None, default_reviewer_available=lambda: False,
                             run=lambda *args: ran.append(args))
    with pytest.raises(start_change.NothingChecksTheChange, match="Nothing would check") as refused:
        start_change.handle(SimpleNamespace(start_change=runner), _change())
    assert ran == [] and refused.value.next_step["covered"] is False
    # With a test, or with no way to tell (None), nothing is refused here.
    assert start_change.host_adds_review(_change(test_command=TEST)) is False


# Capture: in-scope changes go to the experiment tree, the rest is listed ---------------------------------------------

def test_capture_takes_editable_files_and_lists_everything_else(tmp_path, monkeypatch):
    from agent_rocko import cli_job_fabric, workspace_file_edits
    copy, records = tmp_path / "copy", tmp_path / "records"
    copy.mkdir()
    records.mkdir()
    (copy / "a.py").write_text("print('new')\n")
    (copy / "b.py").write_text("print('b')\n")
    (copy / "bin.dat").write_bytes(b"\xff\xfe")
    (copy / "outside.txt").write_text("x\n")
    (copy / "link.py").symlink_to("a.py")
    names = [("M", "a.py"), ("A", "b.py"), ("A", "bin.dat"), ("A", "outside.txt"), ("D", "old.py"),
             ("D", "kept.py"), ("A", "link.py"), ("M", "../escape.py")]
    (records / "diff.names").write_bytes(b"".join(s.encode() + b"\0" + n.encode() + b"\0" for s, n in names))
    tree = {"a.py": "print('old')\n", "old.py": "x\n", "kept.py": "y\n"}
    writes = []

    def read_file(authority, fabric, experiment_id, path, **_):
        return {"exists": path in tree, "sha256": f"sha-{path}" if path in tree else None, "content": tree.get(path)}

    def write_file(authority, fabric, experiment_id, path, *, principal_id, expected_sha256, content):
        writes.append((path, expected_sha256, content, principal_id))
        return {"sha256": None if content is None else "new"}

    monkeypatch.setattr(workspace_file_edits, "read_file", read_file)
    monkeypatch.setattr(workspace_file_edits, "write_file", write_file)
    task = {"options": {"experiment_id": "e", "editable_paths": ["a.py", "b.py", "bin.dat", "old.py", "kept.py",
                                                                 "link.py"],
                        "deletable_paths": ["old.py"]}}
    with pytest.raises(ValueError, match="Nothing published") as refused:
        cli_job_fabric.capture(SimpleNamespace(workspace_experiments=None), experiment_id="e",
                               principal_id="capsule/w", copy=copy, records=records, workspace_task=task)
    assert not writes
    for name in ("bin.dat", "outside.txt", "kept.py", "link.py", "../escape.py"):
        assert name in str(refused.value)


def test_an_allowed_edit_ar_cant_save_fails_the_capture_and_puts_back_what_it_saved(tmp_path, monkeypatch):
    """Source296 (kick-off 1): a conflict on the third allowed edit (the real WorkspaceExperimentConflict) fails the
    capture typed, and the two files already saved, an edit and a new file, are back as they were."""
    import hashlib
    from agent_rocko import cli_job_fabric, workspace_file_edits
    from agent_rocko.workspace_experiments import WorkspaceExperimentConflict
    copy, records = tmp_path / "copy", tmp_path / "records"
    copy.mkdir()
    records.mkdir()
    for name, text in (("a.py", "a new\n"), ("b.py", "b new\n"), ("c.py", "c new\n")):
        (copy / name).write_bytes(text.encode())
    names = [("M", "a.py"), ("A", "b.py"), ("M", "c.py")]
    (records / "diff.names").write_bytes(b"".join(s.encode() + b"\0" + n.encode() + b"\0" for s, n in names))
    tree = {"a.py": "a old\r\n", "c.py": "c old\n"}  # Exact bytes go back, line endings too.
    before = dict(tree)

    def digest(text):
        return hashlib.sha256(text.encode()).hexdigest()

    def read_file(authority, fabric, experiment_id, path, **_):
        return {"exists": path in tree, "sha256": digest(tree[path]) if path in tree else None,
                "content": tree.get(path, "")}

    def write_file(authority, fabric, experiment_id, path, *, principal_id, expected_sha256, content):
        if path == "c.py" and content == "c new\n":
            raise WorkspaceExperimentConflict("File changed during edit preparation")
        assert expected_sha256 == (digest(tree[path]) if path in tree else None)  # Compare-and-swap, as real.
        if content is None:
            tree.pop(path, None)
        else:
            tree[path] = content
        return {"sha256": None if content is None else digest(content)}

    monkeypatch.setattr(workspace_file_edits, "read_file", read_file)
    monkeypatch.setattr(workspace_file_edits, "write_file", write_file)
    task = {"options": {"experiment_id": "e", "editable_paths": ["a.py", "b.py", "c.py"]}}
    host = SimpleNamespace(workspace_experiments=None, task_workspace_authority=SimpleNamespace(reserve_capture=lambda *args: None))
    with pytest.raises(ValueError, match="AR could not save c.py: WorkspaceExperimentConflict") as caught:
        cli_job_fabric.capture(host, experiment_id="e", original_request={"origin": "fixture"},
                               principal_id="capsule/w", copy=copy, records=records, workspace_task=task)
    assert "could not put back" not in str(caught.value)
    assert tree == before  # a.py back to its old bytes; the new b.py removed again.


# The reviewer's judgment: AR fills the identities and the strict parser decides --------------------------------------

def test_a_judgment_is_filled_with_ars_identities_and_checked_strictly():
    from agent_rocko.cli_job_fabric import fill_review
    plan, evidence = "a" * 64, ["b" * 64, "c" * 64]
    text = ("I read the patch and the test output.\n```json\n" + json.dumps({
        "verdict": "rejected", "summary": "One defect.",
        "blocking_findings": [{"workload_id": "edit", "kind": "repairable", "detail": "Off by one."}]}) + "\n```")
    review = json.loads(fill_review(text, plan_sha256=plan, evidence_sha256=evidence, worker_ids=["edit", "test"]))
    assert review == {"schema_version": 2, "plan_sha256": plan, "verdict": "rejected", "summary": "One defect.",
                      "evidence_sha256": evidence, "suggested_tasks": [],
                      "blocking_findings": [{"workload_id": "edit", "kind": "repairable", "detail": "Off by one."}]}
    # Source299: the identity fields AR fills itself are dropped when a reviewer copies them; AR's values are used.
    copied = json.dumps({"schema_version": 2, "plan_sha256": "f" * 64, "verdict": "approved", "summary": "Fine.",
                         "evidence_sha256": ["e" * 64], "blocking_findings": [], "suggested_tasks": []})
    review = json.loads(fill_review(copied, plan_sha256=plan, evidence_sha256=evidence, worker_ids=["edit", "test"]))
    assert (review["plan_sha256"], review["evidence_sha256"], review["schema_version"]) == (plan, evidence, 2)
    for wrong in ('{"verdict": "approved", "summary": "ok", "blocking_findings": [], "notes": "x"}',
                  '{"verdict": "approved", "summary": "ok", "blocking_findings": [{"workload_id": "edit", '
                  '"kind": "repairable", "detail": "d"}]}',
                  '{"verdict": "approved", "summary": "ok", "blocking_findings": []} and more text',
                  'no judgment at all',
                  '{"verdict": "rejected", "summary": "x", "blocking_findings": [{"workload_id": "other", '
                  '"kind": "repairable", "detail": "d"}]}'):
        with pytest.raises(ValueError):
            fill_review(wrong, plan_sha256=plan, evidence_sha256=evidence, worker_ids=["edit", "test"])


def test_an_own_tools_reviewer_must_be_on_another_provider_not_only_another_model():
    from agent_rocko.cli_job_fabric import same_provider
    from agent_rocko.model_provider import ModelRoute

    def route(provider, model):
        return ModelRoute(provider, "https://cli.invalid", model, "remote_allowed").review_identity

    assert same_provider(route("openai.codex-cli", "gpt-a"), route("openai.codex-cli", "gpt-b"))
    assert not same_provider(route("xai.grok-cli", "grok-a"), route("openai.codex-cli", "gpt-a"))
    assert not same_provider(route("anthropic.claude-sdk", "m"), route("deepseek", "m"))


def test_an_own_tools_reviewer_binds_no_review_format_so_codex_and_grok_are_not_refused():
    from agent_rocko.cli_job_fabric import OwnToolsExecutor
    inner = SimpleNamespace(route="the route", bind_review_contract=lambda contract: 1 / 0)
    wrapped = OwnToolsExecutor(inner)
    assert wrapped.route == "the route" and getattr(wrapped, "bind_review_contract", None) is None


def test_all_cli_model_steps_use_own_tools_except_host_commands(monkeypatch):
    from agent_rocko import cli_job_fabric
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.row, cli.owner = {"id": "grok"}, SimpleNamespace(root="/nowhere")
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda executor: {"cli_worker_tools": "own",
                                                                       "cli_reviewer_tools": "own"})
    edit = {"routing_phase": cli_job_fabric.EDIT_PHASE, "workload_id": "edit"}
    task = {"options": {}}
    assert cli_job_fabric.step_tools(cli, role="worker", spec=edit, workspace_task=task) == "own"
    assert cli_job_fabric.step_tools(cli, role="worker", spec={**edit, "test_command": {}}, workspace_task=task) == "ar"
    assert cli_job_fabric.step_tools(cli, role="worker", spec={"routing_phase": "operation.public-research.worker"},
                                     workspace_task=task) == "ar"
    assert cli_job_fabric.step_tools(cli, role="worker", spec=edit, workspace_task=None) == "ar"
    assert cli_job_fabric.step_tools(cli, role="reviewer", spec={}, reviews_edit=True) == "own"
    assert cli_job_fabric.step_tools(cli, role="reviewer", spec={}, reviews_edit=False) == "ar"
    assert cli_job_fabric.step_tools(SimpleNamespace(), role="worker", spec=edit, workspace_task=task) == "ar"
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda executor: {})
    assert cli_job_fabric.step_tools(cli, role="worker", spec=edit, workspace_task=task) == "own"  # The default.


def test_a_job_takes_the_routes_line_and_slot_like_a_call(monkeypatch):
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.adapter = "the adapter"
    seen = []

    def invoke(call, request, *, cancellation=None, **kwargs):
        seen.append(("slot taken", request, cancellation))
        return call(request, cancellation="combined")

    monkeypatch.setattr(cli, "_invoke", invoke)
    assert cli.run_job(lambda adapter, cancel: (adapter, cancel), cancellation="mine") == ("the adapter", "combined")
    assert seen == [("slot taken", None, "mine")]


@pytest.mark.skipif(os.name != "posix", reason="Unix socket")
def test_only_a_model_hosts_reply_bytes_mark_model_progress(monkeypatch):
    # Exact names (auditor 203000 item 3): a telemetry subdomain of the model host is not the model host.
    for host, model in (("other.example", False), ("api.model.example", True), ("ab.api.model.example", False)):
        path = Path("/tmp") / f"ar-p2-{uuid.uuid4().hex[:8]}.sock"
        proxy = JobProxy(path, extra_blocked=frozenset(), model_hosts=frozenset({"api.model.example"}))
        ours, theirs = socket.socketpair()

        def upstream(theirs=theirs):
            data = b""
            while b"\r\n\r\n" not in data:
                data += theirs.recv(4096)
            theirs.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
            theirs.close()

        threading.Thread(target=upstream, daemon=True).start()
        monkeypatch.setattr(proxy, "_connect", lambda h, p, ours=ours: (ours, "93.184.215.14", None))
        proxy.start()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(10)
                sock.connect(str(path))
                sock.sendall(f"GET http://{host}/x HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
                assert sock.recv(200).startswith(b"HTTP/1.1 204")
            for _ in range(100):
                if proxy.signal()["open"] == 0:
                    break
                threading.Event().wait(0.05)
        finally:
            proxy.close()
            path.unlink(missing_ok=True)
        signal = proxy.signal()
        assert signal["last_receive_at"] is not None, host
        assert (signal["model_receive_at"] is not None) is model, host


def test_the_changed_names_list_is_read_in_pairs_and_bounded(tmp_path):
    from agent_rocko.cli_job_fabric import _changed_names
    (tmp_path / "diff.names").write_bytes(b"M\0a b.py\0D\0gone.py\0A\0new/x.txt\0")
    assert _changed_names(tmp_path) == [("M", "a b.py"), ("D", "gone.py"), ("A", "new/x.txt")]
    assert _changed_names(tmp_path / "missing") == []


# Source295 (auditor 213500): a fair reviewer, and own-tools usage rows ------------------------------------------------

PLAN = "a" * 64
EVIDENCE = ["b" * 64]


def _reviewer_seam(area, monkeypatch, replies, candidates):
    """run_reviewer itself: AR's real area, state, copies and judgment parser; the CLI job, the candidate and the
    route's result are the only stand-ins."""
    from agent_rocko import cli_job_fabric as fab
    from agent_rocko.gateway_cli_routes import _CliExecutor
    cli = object.__new__(_CliExecutor)
    cli.owner, cli.adapter, cli.row = SimpleNamespace(root=area / "state"), SimpleNamespace(provider_name="grok"), {
        "id": "grok"}
    cli.run_job = lambda job, *, cancellation=None: job(cli.adapter, cancellation)
    asked = []

    def run_cli_job(adapter, *, copy, prompt, job_root, settings, cancellation, on_state, reviewer, tmp_files, job_tools=None):
        asked.append({"prompt": prompt, "files": dict(tmp_files), "copy": Path(copy)})
        outcome = _outcome(Path(job_root), ok=True)
        outcome.final_text = replies.pop(0)
        return outcome

    monkeypatch.setattr(cli_job_runner, "run_cli_job", run_cli_job)
    monkeypatch.setattr(fab, "_project_source", lambda authority, experiment_id: (area / "project", "git"))
    monkeypatch.setattr(fab, "_project_lay", lambda *args: None)  # sw24: no lay-over on a stand-in store
    monkeypatch.setattr(fab, "_job_settings", lambda cli: cli_job_runner.JobSettings())
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: candidates.pop(0))
    monkeypatch.setattr(fab, "_result", lambda cli, request, content, *rest: content)

    def review():
        return fab.run_reviewer(SimpleNamespace(workspace_experiments=None), executor=cli, capsule_id="r1",
                                workload_id="review1", request=SimpleNamespace(request_id="r"), prompt="Assignment.",
                                worker_experiment_id="exp-1", plan_sha256=PLAN, evidence_sha256=EVIDENCE,
                                worker_ids=["edit"], test_files={})
    review.cli = cli
    return review, asked


def _judgment(verdict, findings=(), notes=()):
    return "Checked it.\n" + json.dumps({
        "verdict": verdict, "summary": "Checked the change to app.py.",
        "blocking_findings": [{"workload_id": "edit", "kind": "repairable", "detail": text} for text in findings],
        "suggested_tasks": [{"title": text, "reason": "Beyond the stated acceptance.", "workload_ids": ["edit"]}
                            for text in notes]})


def _review_change(new):
    return {"path": "app.py", "old": b"print('one')\n", "new": new, "executable": False}


def test_a_repair_round_review_gets_its_previous_findings_and_the_change_since_then(area, monkeypatch):
    review, asked = _reviewer_seam(area, monkeypatch, [
        _judgment("rejected", ["A fence inside a list item is counted as a task."], ["Nested quotes"]),
        _judgment("approved", notes=["Ordered markers inside paragraphs"])],
        [(b"patch one", [_review_change(b"print('two')\n")]), (b"patch two", [_review_change(b"print('three')\n")])])
    first = json.loads(review())
    assert first["verdict"] == "rejected" and first["suggested_tasks"][0]["title"] == "Nested quotes"
    # Every round: the same blocking rule; the first has no earlier review to compare.
    assert "What blocks: a bug or regression in the changed code" in asked[0]["prompt"]  # Source301
    assert "repair round" not in asked[0]["prompt"] and "ar-since-last-review.patch" not in asked[0]["files"]
    second = json.loads(review())
    assert second["verdict"] == "approved"
    prompt, files = asked[1]["prompt"], asked[1]["files"]
    assert "This is a repair round. Your previous review (rejected) found:\n- A fence inside a list item" in prompt
    assert "whether it is fixed or not" in prompt and "regression" in prompt
    since = files["ar-since-last-review.patch"].decode()
    # The change between the two copies the reviews read, made from the files themselves.
    assert "-print('two')" in since and "+print('three')" in since and "one" not in since
    area_dir, = (area / "state" / "cli-jobs").glob("*/*")
    runs = json.loads((area_dir / "state.json").read_text())["runs"]
    assert [(run["round"], run["verdict"], len(run["findings"]), run["notes"]) for run in runs] == [
        (1, "rejected", 1, 1), (2, "approved", 0, 1)]


def test_a_repair_round_with_no_change_says_the_change_is_empty(area, monkeypatch):
    same = [_review_change(b"print('two')\n")]
    review, asked = _reviewer_seam(area, monkeypatch, [_judgment("rejected", ["Wrong count."]),
                                                       _judgment("rejected", ["Wrong count."])],
                                   [(b"p", same), (b"p", same)])
    review()
    review()
    assert asked[1]["files"]["ar-since-last-review.patch"] == b""
    assert "(empty: nothing changed)" in asked[1]["prompt"]


def test_an_own_tools_approval_rests_on_ars_record_of_the_checked_copy_and_names_every_changed_file(
        area, monkeypatch):
    # Trial run 2-bis: Claude's own-tools approval was refused because AR holds no read receipts for a CLI's own
    # reads. Source298 (auditor, option a): AR's record of the copy it checked is the evidence instead.
    from agent_rocko import cli_job_fabric as fab
    change = [_review_change(b"print('two')\n")]
    silent = "Fine.\n" + json.dumps({"verdict": "approved", "summary": "Checked the change.", "blocking_findings": []})
    review, asked = _reviewer_seam(area, monkeypatch, [silent, _judgment("approved")], [(b"patch two", change)])
    content = review()
    judged = json.loads(content)
    assert judged["verdict"] == "approved" and '"app.py"' in asked[0]["prompt"]
    # Source301: the same rule for what blocks as AR's reviewer, and the change tried on edge inputs in /tmp.
    assert fab.REVIEW_BLOCK_RULE in asked[0]["prompt"] and "a few edge inputs of your own" in asked[0]["prompt"]
    # An answer that names no changed file is read as no answer and gets the one fresh retry.
    assert "does not name these changed files: app.py" in asked[1]["prompt"]
    assert (asked[1]["copy"] / "app.py").read_bytes() == b"print('two')\n"
    assert judged["summary"].startswith("Checked the change to app.py.\n\nAR: own-tools review by grok in 1 s, 0 tool")
    assert "File reads not receipted by AR" in judged["summary"]
    fabric = SimpleNamespace(workspace_experiments=None)
    evidence = dict(executor=review.cli, worker_experiment_id="exp-1", workload_id="review1")
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"patch two", change))
    fab.own_review_evidence(fabric, content=content, **evidence)
    with pytest.raises(ValueError, match="no record"):
        fab.own_review_evidence(fabric, content=content + " ", **evidence)
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"patch three", change))
    with pytest.raises(ValueError, match="changed after the reviewer read it"):
        fab.own_review_evidence(fabric, content=content, **evidence)
    # A review copy that does not hold the candidate stops before any job runs.
    review, asked = _reviewer_seam(area, monkeypatch, [_judgment("approved")], [(b"patch two", change)])
    monkeypatch.setattr(fab, "_write_candidate", lambda copy, changes: None)
    with pytest.raises(fab.OwnToolsError) as failed:
        review()
    assert failed.value.code == "cli_job_copy_failed" and "differs from the candidate" in str(failed.value)
    assert asked == []


def test_a_role_default_cli_worker_gets_own_tools_through_its_published_cli_route(tmp_path, monkeypatch):
    # Trial run 3-bis: own tools were on, yet Codex edited with AR's tools. The lead gave the worker model-route:worker,
    # the role default, which runs on the harness's own CLI executor, not a CLI route's, so step_tools saw no CLI route.
    # Source301: such a step is judged, and run, on that login's published CLI route.
    from agent_rocko import cli_job_fabric as fab
    from agent_rocko import native_cli_provider as native
    from agent_rocko.gateway_cli_routes import _CliExecutor
    default = native.CodexCliModelAdapter(executable=sys.executable, workspace_root=tmp_path,
                                          scratch_root=tmp_path).bind_caller("w1")
    assert fab.cli_route_executor(default) is None and default.route.provider_id == "openai.codex-cli"
    codex = object.__new__(_CliExecutor)
    codex.row, codex.owner = {"id": "codex"}, SimpleNamespace(root=tmp_path)
    routes = [{"route_ref": "model-route:cli/grok", "provider_id": "xai.grok-cli"},
              {"route_ref": "model-route:cli/codex", "provider_id": "openai.codex-cli"}]
    resolved = []
    resolver = SimpleNamespace(configured_model_routes=lambda: list(routes),
                               resolve=lambda ref, **ids: resolved.append(ref) or codex)
    fabric = SimpleNamespace(model_route_execution_resolver=resolver)
    settings = {"cli_worker_tools": "own"}
    monkeypatch.setattr(fab, "unavailable_tools", lambda cli, mode: None)
    monkeypatch.setattr(fab, "_settings", lambda cli: settings)
    step = dict(capsule_id="w1", role="worker", spec={"routing_phase": fab.EDIT_PHASE}, workspace_task=object())
    assert fab.own_tools_step(fabric, default, **step) == ("own", codex) and resolved == ["model-route:cli/codex"]
    # The resolved route carries the same grant filter even when native tools are off.
    settings["cli_worker_tools"] = "ar"
    assert fab.own_tools_step(fabric, default, **step) == ("ar", codex)
    # A login with no published CLI route keeps AR's tools; a step already on a CLI route is judged on it, as before.
    settings["cli_worker_tools"] = "own"
    routes.pop()
    assert fab.own_tools_step(fabric, default, **step) == ("ar", default)
    assert fab.own_tools_step(fabric, codex, **step) == ("own", codex)


def test_the_workflows_own_approval_check_takes_ars_record_of_an_own_tools_review(area, monkeypatch):
    # Trial run 3: Claude's own-tools approval passed the step's Source298 check, then the workflow's second check
    # (orchestration_workflow._assess) asked again for read receipts and blocked: "source review has no complete
    # mediated evidence". Source299: the workflow makes the same record check; a review AR holds no own-tools record
    # for still gets the read-receipt check.
    from agent_rocko import cli_job_fabric as fab
    from agent_rocko import orchestration_workflow as flow
    from agent_rocko import workflow_workspace_review
    change = [_review_change(b"print('two')\n")]
    review, _ = _reviewer_seam(area, monkeypatch, [_judgment("approved")], [(b"patch two", change)])
    content = review()
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"patch two", change))
    mediated = []

    def receipts_check(fabric, config, spec, **ids):
        mediated.append(spec["workload_id"])
        raise ValueError("source review has no complete mediated evidence")

    monkeypatch.setattr(workflow_workspace_review, "validate_approval", receipts_check)
    monkeypatch.setattr(flow, "evidence_prompt", lambda *args, **kwargs: (None, EVIDENCE))
    import agent_rocko.recorded_model_identity as recorded
    monkeypatch.setattr(recorded, "_output_record", lambda fabric, receipt: (None, {"request_id": "r"}, None))
    experiments = {"w1": "exp-1"}
    controller = object.__new__(flow.OrchestrationWorkflowController)
    controller.fabric = SimpleNamespace(
        workspace_experiments=SimpleNamespace(database_path=area / "state" / "workspaces" / "experiments.sqlite3"),
        task_workspace_authority=SimpleNamespace(assignment_context=lambda capsule_id, request: {
            "state": "active", "options": {"experiment_id": experiments[capsule_id]}}))
    controller._artifact = lambda ref: b"edited"
    controller._text_artifact = lambda ref: content
    specs = [{"workload_id": "edit", "role": "worker", "capsule_id": "w1", "routing_phase": fab.EDIT_PHASE,
              "depends_on": []},
             {"workload_id": "review1", "role": "reviewer", "capsule_id": "r1", "routing_phase": "review",
              "depends_on": ["edit"]}]
    saved = {"operation": {"workloads": [{"workload_id": "edit", "state": "completed"},
                                         {"workload_id": "review1", "state": "completed"}]},
             "outputs": {spec["workload_id"]: {"workload_id": spec["workload_id"], "capsule_id": spec["capsule_id"],
                                               "role": spec["role"], "artifact": {"id": spec["workload_id"]},
                                               "operation_id": "op", "attempt": 1} for spec in specs}}
    entry = {"workloads": specs, "context": {"plan_sha256": PLAN}}
    config = {"policy": {"file_scopes": ["app.py"]}, "original_request": "req"}
    _, reviews = controller._assess(specs, entry, saved, {}, workspace_config=config)
    assert reviews["review1"]["verdict"] == "approved" and mediated == []
    # The candidate moved on after the reviewer read it: the approval no longer stands.
    monkeypatch.setattr(fab, "_candidate", lambda fabric, experiment_id: (b"patch three", change))
    with pytest.raises(ValueError, match="changed after the reviewer read it"):
        controller._assess(specs, entry, saved, {}, workspace_config=config)
    # No own-tools record for this work (a mediated review): the read-receipt check applies, as before.
    experiments["w1"] = "exp-2"
    with pytest.raises(ValueError, match="no complete mediated evidence"):
        controller._assess(specs, entry, saved, {}, workspace_config=config)
    assert mediated == ["review1"]


@pytest.mark.parametrize("usage, cached", [
    ({"input_tokens": 10, "cache_creation_input_tokens": 14463, "cache_read_input_tokens": 128843,
      "output_tokens": 2342}, 128843),
    ({"input_tokens": 124152, "cached_input_tokens": 90112, "output_tokens": 392}, 90112),
    ({"input_tokens": 5000, "output_tokens": 40}, 0),
    ({"output_tokens": 40}, None),
])
def test_an_own_tools_job_writes_a_usage_row_like_any_call(usage, cached):
    # Real usage the Claude and Codex jobs reported in trial run 1; a CLI with no cache count; no input count.
    from agent_rocko.cli_job_fabric import _result
    from agent_rocko.model_context_budget import usage_observation
    route = SimpleNamespace(provider_id="codex-cli", endpoint_origin="https://chatgpt.com", model="gpt-6.1-terra",
                            privacy="remote_allowed")
    outcome = SimpleNamespace(context={"usage": usage, "model": "gpt-6.1-terra"})
    result = _result(SimpleNamespace(route=route), SimpleNamespace(request_id="req-1"), "done", 1, outcome, 3)
    row = usage_observation(result)
    if cached is None:
        assert result.usage is None and row is None
        return
    assert row == {"schema_version": 1, "scope": "one_model_call", "request_id": "req-1", "provider_id": "codex-cli",
                   "model": "gpt-6.1-terra", "prompt_tokens": result.usage.prompt_tokens, "cached_prompt_tokens": cached,
                   "completion_tokens": result.usage.completion_tokens, "total_tokens": result.usage.total_tokens}
    assert result.usage.prompt_tokens == cli_job_runner.prompt_tokens(usage)
