"""Offline startup through the production job command, worker and bounded subprocess runner."""
import hashlib
import json
import os
import py_compile
from contextlib import nullcontext
from pathlib import Path
import shutil
import sys
import threading
import time
from types import SimpleNamespace as Obj

import pytest

from agent_rocko import chat_native_turn, claude_sdk_worker, cli_job_runner as jobs, codex_sdk_provider, codex_sdk_worker, native_cli_provider
from agent_rocko.cli_job_sandbox import JobSandbox, ToolDiscoveryRefused


@pytest.fixture
def offline(tmp_path):
    sdk = tmp_path / "claude_agent_sdk"
    sdk.mkdir()
    shutil.copyfile(Path(__file__).with_name("fixtures") / "startup_sdk.py", sdk / "__init__.py")
    (sdk / "types.py").write_text("class StreamEvent: pass\n")
    # Isolated interpreter, real script and arguments. Only the SDK and pre-sandbox OS
    # services are replaced. No inherited account settings, package search paths or login.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "PATH", "TEMP", "TMP") if key in os.environ}
    env.update(HOME=str(tmp_path), CODEX_HOME=str(tmp_path), FIXTURE_LIB=str(tmp_path))
    bootstrap = (
        "import os, runpy, sys; sys.path.insert(0, os.environ['FIXTURE_LIB']); "
        "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
    )

    def launch(command, **kwargs):
        assert command[1] == "-I"
        return bounded([sys.executable, "-I", "-B", "-c", bootstrap, *command[2:]],
                       **{**kwargs, "environment": {**env, **kwargs["environment"]}})

    bounded = native_cli_provider._run_bounded_process
    return env, launch


def adapter(provider):
    return Obj(provider_name=provider, executable=sys.executable, process_group_recovery_supported=True,
               login_environment_name=None, environment={}, route=Obj(model="opus", provider_id="fixture"))


@pytest.mark.parametrize("kib", [40, 64, 70, 200])
@pytest.mark.parametrize("burst", [False, True], ids=["quiet", "duplex"])
def test_worker_prompt(kib, burst, tmp_path, offline):
    env, launch = offline
    env["FIXTURE_STARTUP_EVENTS"] = "128" if burst else "0"
    cmd = jobs.job_command(adapter("claude-sdk"), copy=tmp_path, settings=jobs.JobSettings(),
                           prompt_inside="/tmp/ar-job-prompt.txt", sdk_cli=None, chat=True, tools="/usr/bin/python3")
    data = b"x" * (kib * 1024 - 2) + "é".encode()
    lines = []
    result = launch(cmd, stdin_bytes=data, cwd=tmp_path, environment={}, timeout_seconds=10,
                    cancellation=None, rolling_output=True, on_stdout_line=lambda raw: lines.append(json.loads(raw)))
    assert result.returncode == 0
    assert any(row.get("text") == hashlib.sha256(data).hexdigest() for row in lines)


@pytest.mark.parametrize("provider,mode", [
    ("claude-sdk", "events"), ("codex", "events"),
    ("claude-sdk", "blocked_import"), ("codex", "blocked_import"),
    ("claude-sdk", "cold_no_status"), ("codex", "cold_no_status"), ("claude-sdk", "cold_with_status"),
    ("claude-sdk", "write_refused"), ("codex", "ack_lost"),
    ("codex", "direct"), ("grok", "direct"),
])
def test_startup_fallback(provider, mode, tmp_path, monkeypatch, offline):
    env, launch = offline
    stall = mode == "blocked_import"
    cold = mode in ("cold_no_status", "cold_with_status")
    if stall:
        monkeypatch.setattr("agent_rocko.cli_job_watch.STARTUP_IDLE_SECONDS", 14)
    if stall or cold:
        seconds = "30" if stall else "6"
        env["FIXTURE_IMPORT_SECONDS"] = seconds
        (tmp_path / "import-seconds").write_text(seconds)
    if stall and provider == "claude-sdk":
        # A dependency waiting for a hostname during import. No real DNS, SDK, account or network.
        site = tmp_path / "site-packages"
        site.mkdir()
        sdk = Path(shutil.move(tmp_path / "claude_agent_sdk", site))
        entry = sdk / "__init__.py"
        entry.write_text("from resolver_fixture import hostname\n")
        py_compile.compile(str(entry), doraise=True)
        (site / "resolver_fixture.py").write_text(
            "import threading\n"
            "def hostname():\n"
            "    threading.Event().wait(30)\n"
            "hostname()\n")
        env["FIXTURE_LIB"] = str(site)
    if mode == "write_refused":
        env["FIXTURE_REJECT_WRITE"] = "1"
    if mode == "ack_lost":
        (tmp_path / "ack-lost").touch()
    # Codex: a local app-server API double. No account files are read.
    (tmp_path / "pydantic.py").write_text("RootModel = dict\n")
    (tmp_path / "openai_codex.py").write_text(
        "import os, time\n"
        "from types import SimpleNamespace as Obj\n"
        "from contextlib import nullcontext\n"
        "from pathlib import Path\n"
        "if Path('import-seconds').exists(): time.sleep(int(Path('import-seconds').read_text()))\n"
        "CodexConfig = Obj\n"
        "ApprovalMode = Obj(deny_all=False)\nSandbox = Obj(read_only=True)\n"
        "def Codex(config):\n"
        " import tomllib\n"
        " actual = tomllib.loads('\\n'.join(config.config_overrides))\n"
        " api = Obj(request=lambda *a, **k: Obj(root={'config': actual}), _write_message=lambda payload: None)\n"
        " account = Obj(model_dump=lambda **k: {'type': 'chatgpt'})\n"
        " event = Obj(method='turn/completed', payload=Obj(turn=Obj(status=Obj(value='completed'))))\n"
        " def turn(*a, **k):\n"
        "  api._write_message({'method': 'turn/start'})\n"
        "  if os.path.exists('ack-lost'): raise EOFError()\n"
        "  return Obj(stream=lambda: [event])\n"
        " thread = Obj(turn=turn)\n"
        " return nullcontext(Obj(_client=api, account=lambda: Obj(account=account), thread_start=lambda **k: thread))\n"
    )
    # Job runner still makes the actual prompt, command, watch, classification and fallback row.
    job = tmp_path / "job"
    (job / "tmp").mkdir(parents=True)
    (job / "run").mkdir()
    (job / "etc").mkdir()
    status = job / "run/bridge.status"
    status.touch()
    monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: True))
    monkeypatch.setattr(JobSandbox, "prepare", lambda box: None)
    monkeypatch.setattr(jobs, "job_tools_python", lambda: "/usr/bin/python3")
    monkeypatch.setattr(jobs, "proxy_socket_fits", lambda root: True)
    monkeypatch.setattr(jobs.JobProxy, "start", lambda proxy: None)
    monkeypatch.setattr(jobs.JobProxy, "close", lambda proxy: None)
    monkeypatch.setattr(jobs, "learned_job_window", lambda *a: (None, "start"))
    monkeypatch.setattr(jobs, "_note_job", lambda *a: None)
    if provider == "codex" and mode != "direct":
        store = Obj(execution=lambda: nullcontext((Path(sys.executable), tmp_path / "vendor")), note_served=lambda *_: None)
        monkeypatch.setattr(codex_sdk_provider, "selected_sdk", lambda _: store)
    server = Obj(start=lambda: None, stop=lambda: None, counts={"calls": 0}, catalog_ready=threading.Event(),
                 inference_refused=threading.Event(), inference_permitted=False, discovery_stage="socket_reached",
                 worker_hooks_ready=threading.Event())

    bounded = native_cli_provider._run_bounded_process
    def run(command, *, sandbox, contain_process_tree, environment, **kwargs):
        assert contain_process_tree
        if mode == "direct":
            assert "AR_WORKER_STATUS" not in environment
            data = "é".encode() * 35000
            if provider == "grok":
                inside = command[command.index("--prompt-file") + 1]
                assert (job / inside.lstrip("/")).read_bytes() == data
                data = b""
            else:
                assert command[-1] == "-"
            assert kwargs["stdin_bytes"] == data
            peer = "import sys; print(len(sys.stdin.buffer.read()), flush=True)"
            process = bounded([sys.executable, "-I", "-c", peer], environment=env, **kwargs)
            assert int(process.stdout) == len(data)
            return process
        if "AR_WORKER_STATUS" in environment:
            env["AR_WORKER_STATUS"] = str(job / "absent-status" if mode == "cold_no_status" else status)
        if cold:
            deliver = kwargs["on_stdout_line"]
            def listed(raw):
                server.catalog_ready.set()
                server.inference_permitted = True
                deliver(raw)
            kwargs["on_stdout_line"] = listed
        # Replace the Linux-only mounts, network endpoints and catalog guard. Keep the startup clock.
        return launch(command, environment={}, **kwargs)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    def run_job():
        return jobs.run_cli_job(adapter(provider), copy=tmp_path, prompt="é" * 35000, job_root=job,
                                chat_tools=lambda *args: server, settings=jobs.JobSettings(discovery_seconds=2),
                                master_chat=True, record_startup=cold)
    if cold:
        result = run_job()
        assert result.ok
        times = result.watch["startup_times"]
        assert set(times) == {"worker_stage_ms", "bridge_stage_ms", "parent_stage_ms"}
        if mode == "cold_with_status":
            assert times["worker_stage_ms"]["vendor_started"] >= 6000
        return
    with pytest.raises(ToolDiscoveryRefused) as caught:
        run_job()
    rows = []
    log = Obj(emit=lambda **row: rows.append(row))
    chat_native_turn._fallback(Obj(operation_log=log), "rocko", "one", "server_refused",
                               discovery=caught.value, defer_notice=True)
    facts = rows[0]["details"]
    parent = facts["parent_stage_ms"]
    assert parent["sandbox_spawned"] <= parent["stdin_written"] <= parent["stdin_closed"]
    if mode == "direct":
        assert facts["check"] == "cli_finished"
        return
    if stall:
        assert facts["check"] == "startup_stalled" and facts["startup_stage"] == "request_read"
        assert "request_read" in str(caught.value)
        assert facts["cli_elapsed_ms"] >= 14000
    assert facts["worker_request_bytes"] == 70000
    expected = ["started", "request_read"]
    if not stall:
        expected.extend(["sdk_imported", "sdk_started", "vendor_started"])
        if mode != "write_refused":
            expected.append("prompt_sent")
        if mode == "events":
            expected.append("first_event")
    assert facts["worker_stages"] == expected
    times = facts["worker_stage_ms"]
    assert list(times) == expected
    assert 0 <= times["started"] <= times["request_read"]
    if provider == "claude-sdk" and stall:
        assert facts["worker_import_module"] == "resolver_fixture"
        assert facts["worker_sys_path_count"] > 0 and facts["sdk_site_readable"] and facts["sdk_pycache_usable"]
        assert {"file": "resolver_fixture.py", "line": 3, "function": "hostname"} in facts["worker_stall_stack"][0]
        assert times["request_read"] < 12000
    elif stall:
        assert facts["worker_import_module"] == "openai_codex"
        assert {"file": "openai_codex.py", "line": 5, "function": "<module>"} in facts["worker_stall_stack"][0]
    else:
        assert not facts["worker_stall_stack"]


def test_stall_stack_is_bounded_across_threads(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    frame = '  File "/private/person@example.org/safe.py", line 123 in safe\n'
    (run / "bridge.status").write_text(
        "worker origin 1000000000\nstarted @1050000000\n"
        + ("Thread 0xabcd [private thread] (most recent call first):\n" + frame * 40) * 3
        + '  File "/private/secret@example.org.py", line 5 in private content\n')
    row = JobSandbox("claude-sdk", tmp_path, tmp_path).bridge_evidence()
    stacks = row["worker_stall_stack"]
    assert len(stacks) == 3 and sum(map(len, stacks)) == 40
    assert all(f == {"file": "safe.py", "line": 123, "function": "safe"} for frames in stacks for f in frames)
    assert row["worker_import_module"] is None
    assert row["bridge_stage_ms"] == {"started": 50}


@pytest.mark.parametrize("worker", [claude_sdk_worker, codex_sdk_worker])
def test_stage_write_is_best_effort(monkeypatch, worker):
    def full(_):
        raise OSError("status file is full")
    monkeypatch.setattr(worker, "_status", Obj(write=full))
    worker._worker_stage("prompt_sent")


@pytest.mark.parametrize("mode", ["vendor", "total_cap", "idle", "job"])
def test_discovery_clock_spans_cold_import_then_bounds_vendor(tmp_path, mode):
    from agent_rocko.cli_job_watch import JobStopped, JobWatch
    clock, stamps = [10.0], {}
    proxy = jobs.JobProxy(tmp_path / "unused", extra_blocked=frozenset())
    proxy.catalog_ready = threading.Event()
    watch = JobWatch(clock=lambda: clock[0], proxy=proxy)
    watch.start_discovery(None if mode == "job" else stamps.copy, 20)
    if mode == "job":
        end = 30  # Non-master: the launch clock still runs during worker startup.
    else:
        clock[0] = stamps["request_read"] = 12
        watch.check()
        end = 72
        if mode != "idle":
            for stage, at in (("sdk_imported", 65), ("sdk_started", 98)):
                clock[0] = stamps[stage] = at
                watch.check()
            end = 100
            if mode == "vendor":
                clock[0] = stamps["vendor_started"] = 99
                watch.check()
                end = 119
    clock[0] = end - 0.5
    watch.check()
    clock[0] = end
    with pytest.raises(JobStopped) as stopped:
        watch.check()
    assert stopped.value.watch_reason == ("startup_stalled" if mode in ("idle", "total_cap") else "bridge_refused")


def test_stuck_stage_read_leaves_the_watch_and_fallback_responsive(tmp_path, monkeypatch):
    from agent_rocko.cli_job_watch import JobStopped, JobWatch
    release, entered = threading.Event(), threading.Event()
    box = JobSandbox("codex", tmp_path, tmp_path)
    reads = []
    def blocked():
        reads.append(1)
        entered.set()
        release.wait(5)
    monkeypatch.setattr(box, "_read_stage_file", blocked)
    proxy = jobs.JobProxy(tmp_path / "unused", extra_blocked=frozenset())
    proxy.catalog_ready = threading.Event()
    clock = [0]
    watch = JobWatch(clock=lambda: clock[0], proxy=proxy)
    watch.start_discovery(box.startup_stamps, 20)
    watch.capture_discovery = box.bridge_evidence
    began = time.monotonic()
    try:
        watch.check()
        assert entered.wait(1)
        clock[0] = 100
        with pytest.raises(JobStopped) as stopped:
            watch.check()
        assert stopped.value.watch_reason == "startup_stalled"
        assert reads == [1] and time.monotonic() - began < 2
    finally:
        release.set()


def test_saved_discovery_setting_reaches_watch_and_vendor(tmp_path, monkeypatch):
    from agent_rocko import cli_job_fabric, harness_settings
    account = Obj(adapter=adapter("codex"))
    values = harness_settings.normalize_settings({**harness_settings.defaults(), "cli_tool_discovery_seconds": 47,
                                                  "cli_prewarm": False})
    monkeypatch.setattr(cli_job_fabric, "_settings", lambda _: values)
    settings = cli_job_fabric._job_settings(account)
    assert settings.discovery_seconds == 47 and not values["cli_prewarm"]
    command = jobs.job_command(account.adapter, copy=tmp_path, settings=settings, prompt_inside="/tmp/prompt",
                               sdk_cli=None, tools="/usr/bin/python3", chat=True)
    assert any("startup_timeout_sec=57" in arg for arg in command)
    claude = jobs.job_command(adapter("claude-sdk"), copy=tmp_path, settings=settings, prompt_inside="/tmp/prompt",
                              sdk_cli=None, tools="/usr/bin/python3", chat=True)
    seconds = int(claude[claude.index("--mcp-startup-seconds") + 1])
    options = claude_sdk_worker.job_options(Obj(ClaudeAgentOptions=dict), model="m", effort=None,
        max_output_tokens=10, timeout_seconds=60, proxy_port=3128, internet=False, cli_path=None,
        chat_tools="/usr/bin/python3", mcp_startup_seconds=seconds)
    assert options["env"]["MCP_TIMEOUT"] == "57000"
    monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: True))
    view = tmp_path / "view"
    view.mkdir()
    box = JobSandbox("grok", view, tmp_path / "job", bridge_python="/usr/bin/python3",
                     vendor_startup_seconds=settings.vendor_startup_seconds)
    box.prepare()
    import tomllib
    table = tomllib.loads((box.job_root / "etc/grok/config.toml").read_text())
    assert table["mcp_servers"]["ar"]["startup_timeout_sec"] == 57
    assert jobs.JobSettings().discovery_seconds == 20
    for invalid in (True, 0, 301):
        with pytest.raises(ValueError):
            harness_settings.normalize_settings({**values, "cli_tool_discovery_seconds": invalid})


@pytest.mark.parametrize("transport", ["claude_agent_sdk", "codex_cli", "grok_cli"])
def test_sandboxed_version_only(tmp_path, monkeypatch, offline, transport):
    from agent_rocko import account_tool_startup as startup
    env, launch = offline
    (tmp_path / "openai_codex.py").write_text("")
    from agent_rocko import cli_job_sandbox
    programs = tmp_path / "programs"
    programs.mkdir()
    for name in ("native_cli_launch.py", "claude_sdk_worker.py", "codex_sdk_worker.py"):
        shutil.copyfile(startup.job_program(name), programs / name)
    monkeypatch.setattr(cli_job_sandbox, "PROGRAM_DIRECTORY", programs)
    release_bin = tmp_path / "release/bin"
    release_bin.mkdir(parents=True)
    executable = release_bin / ("vendor.exe" if os.name == "nt" else "vendor")
    if os.name == "nt":
        shutil.copyfile(sys.executable, executable)
        env["PATH"] = sys.base_prefix + os.pathsep + env["PATH"]  # Find the matching Python DLL.
    else:
        executable.write_text('#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = "--version" ]\n')
        executable.chmod(0o755)
    sdk = Obj(record=lambda: True, execution=lambda: nullcontext((executable, executable)))
    monkeypatch.setattr(startup, "ClaudeSdkRuntimeStore", lambda root: sdk)
    monkeypatch.setattr(startup, "CodexSdkRuntimeStore", lambda root: sdk)
    monkeypatch.setattr(startup, "NativeCliRuntimeStore",
                        lambda root: Obj(execution=lambda *args: nullcontext(executable)))
    monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: True))
    bounded = native_cli_provider._run_bounded_process

    def run(command, *, sandbox, contain_process_tree, environment, **kwargs):
        assert contain_process_tree and sandbox.login_file is None and sandbox.gate_arguments() == []
        assert all(path.is_relative_to(tmp_path) for path in sandbox.program_paths)
        mounts = sandbox.bwrap_prefix()
        assert "--unshare-net" in mounts and "/run/ar-job/bridge.status" in mounts
        assert "/run/ar-job/proxy.sock" not in mounts and "/run/ar-job/tools.sock" not in mounts
        assert sandbox.login_target not in mounts and kwargs["stdin_bytes"] == b""
        if transport == "grok_cli":
            assert command == [str(executable), "--version"]
            return bounded(command, environment=env, **kwargs)
        assert command[-2:] == ["--warm-version", str(executable)]
        env["AR_WORKER_STATUS"] = str(sandbox.job_root / "run/bridge.status")
        return launch(command, environment={}, **kwargs)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run)
    times = {}
    startup.version_check(tmp_path, transport, threading.Event(), times)
    assert "version_finished" in times["parent_stage_ms"]
    if transport != "grok_cli":
        assert list(times["worker_stage_ms"]) == ["started", "sdk_imported", "vendor_started"]


@pytest.mark.parametrize("status,choice,expected,forced", [
    ({"applied_keys": []}, True, False, True),
    ({"applied_keys": ["AR_NATIVE_CLI_PREWARM"]}, True, True, False),
    ({"applied_keys": [], "overridden": ["cli_prewarm"]}, False, False, True),
    ({}, True, False, True),
])
def test_effective_prewarm_setting(status, choice, expected, forced):
    from agent_rocko.endpoint_configuration_service import EndpointConfigurationManager
    manager = Obj(loaded_settings=status, startup_environment={"AR_NATIVE_CLI_PREWARM": "0",
                  "AR_SAVED_HARNESS_SETTINGS": json.dumps(status)})
    result = EndpointConfigurationManager.account_tool_startup_settings(manager, {"cli_prewarm": choice})
    assert result["cli_prewarm"] is expected and result["cli_prewarm_set_at_launch"] is forced


def test_warmup_records_second_interruption_and_moves_on(tmp_path, monkeypatch):
    from agent_rocko import account_tool_startup as startup, native_cli_startup
    rows, attempts = [], []
    log = Obj(emit=lambda **row: rows.append(row))
    gateway = Obj(startup_transports=lambda: ("grok_cli", "claude_agent_sdk"))
    page = threading.Event()
    page.set()
    controller = startup.AccountToolStartup(tmp_path, gateway, Obj(_work_running=lambda: False), log, page)
    monkeypatch.setattr(controller, "_enabled", lambda: True)
    monkeypatch.setattr(native_cli_startup, "PREWARM_AFTER_PAGE_SECONDS", 0)
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda *args: True)
    def check(root, transport, cancel, times):
        attempts.append(transport)
        if transport == "grok_cli":
            cancel.interrupt()
            raise startup.ModelExecutionCancelled()
    monkeypatch.setattr(startup, "version_check", check)
    controller._run()
    assert attempts == ["grok_cli", "grok_cli", "claude_agent_sdk"]
    assert [(r["details"]["attempt"], r["outcome"]) for r in rows] == [
        (1, "yielded"), (2, "interrupted_twice"), (1, "completed")]


def test_prewarm_yields_to_turn_and_only_warms_unused_installed_software(tmp_path, monkeypatch):
    from agent_rocko import account_tool_startup as startup, native_cli_startup
    entered, page = threading.Event(), threading.Event()
    rows = []
    gateway = Obj(startup_transports=lambda: ("claude_agent_sdk", "codex_cli", "grok_cli"))
    controller = startup.AccountToolStartup(tmp_path, gateway, Obj(_work_running=lambda: False),
                                            Obj(emit=lambda **kw: rows.append(kw)), page)
    monkeypatch.setattr(controller, "_enabled", lambda: True)
    monkeypatch.setattr(native_cli_startup, "PREWARM_AFTER_PAGE_SECONDS", 0)
    monkeypatch.setattr("agent_rocko.gateway_cli_routes.account_runtime_installed", lambda _, t: t != "grok_cli")
    def check(root, transport, cancel, times):
        if transport == "claude_agent_sdk":
            entered.set()
            assert cancel.interrupted.wait(5)
            raise startup.ModelExecutionCancelled()
        times["worker_stage_ms"] = {"sdk_imported": 17}
    monkeypatch.setattr(startup, "version_check", check)
    controller.thread.start()
    try:
        assert not entered.is_set()
        page.set()
        assert entered.wait(5)
        assert controller.first_use("claude-sdk") == (True, True)
        controller.interrupt()
        controller.thread.join(5)
        assert not controller.thread.is_alive()
        assert [r["outcome"] for r in rows] == ["yielded", "completed"]
        assert rows[-1]["details"]["worker_stage_ms"] == {"sdk_imported": 17}
        assert controller.first_use("codex") == (True, False)
        assert controller.first_use("claude-sdk") == (False, False)
    finally:
        controller.stop()
