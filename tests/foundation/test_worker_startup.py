"""Offline startup through the production job command, worker and bounded subprocess runner."""
import hashlib
import json
import os
from contextlib import nullcontext
from pathlib import Path
import shutil
import sys
import threading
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
    ("claude-sdk", "cold_no_status"), ("codex", "cold_no_status"),
    ("claude-sdk", "write_refused"), ("codex", "ack_lost"),
    ("codex", "direct"), ("grok", "direct"),
])
def test_startup_fallback(provider, mode, tmp_path, monkeypatch, offline):
    env, launch = offline
    stall = mode == "blocked_import"
    cold = mode == "cold_no_status"
    if stall or cold:
        seconds = "30" if stall else "6"
        env["FIXTURE_IMPORT_SECONDS"] = seconds
        (tmp_path / "import-seconds").write_text(seconds)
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
            env["AR_WORKER_STATUS"] = str(job / "absent-status" if cold else status)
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
                                chat_tools=lambda *args: server)
    if cold:
        assert run_job().ok
        return
    with pytest.raises(ToolDiscoveryRefused) as caught:
        run_job()
    rows = []
    log = Obj(emit=lambda **row: rows.append(row))
    chat_native_turn._fallback(Obj(operation_log=log), "rocko", "one", "server_refused",
                               discovery=caught.value, defer_notice=True)
    facts = rows[0]["details"]
    if mode == "direct":
        assert facts["check"] == "cli_finished"
        return
    if stall:
        assert facts["check"] == "discovery_timeout"
        assert facts["cli_elapsed_ms"] >= 19500
    assert facts["worker_request_bytes"] == 70000
    expected = ["started", "request_read"]
    if not stall:
        expected.extend(["sdk_imported", "sdk_started", "vendor_started"])
        if mode != "write_refused":
            expected.append("prompt_sent")
        if mode == "events":
            expected.append("first_event")
    assert facts["worker_stages"] == expected


@pytest.mark.parametrize("worker", [claude_sdk_worker, codex_sdk_worker])
def test_stage_write_is_best_effort(monkeypatch, worker):
    def full(_):
        raise OSError("status file is full")
    monkeypatch.setattr(worker, "_status", Obj(write=full))
    worker._worker_stage("prompt_sent")
