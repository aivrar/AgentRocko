"""Sign-in lifecycle, account boundaries and prompt redaction; no real providers."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import io
import threading

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.native_cli_auth import NativeCliAuth
from agent_rocko.native_cli_auth_service import handle_cli_auth
from agent_rocko import native_cli_auth_worker as worker
from agent_rocko.native_cli_runtime import write_document
from agent_rocko.resource_contracts import ResourceVector


def context(*, local=True, mediated=False, cancelled=False):
    return SimpleNamespace(principal=SimpleNamespace(authenticated=True, remote=not local,
        transport="http", principal_id="first-party-ui:owner" if local else "remote-user"),
        mediated_workload_id="work" if mediated else None,
        cancelled=lambda: cancelled, deadline_expired=lambda: False)


def make_manager(tmp_path, monkeypatch):
    for role in ("WORKER", "REVIEWER"):
        for suffix in ("CLI_ROOT", "EXECUTABLE", "CREDENTIAL_ENV"):
            monkeypatch.delenv(f"AR_HARNESS_{role}_{suffix}", raising=False)
    for name in ("state", "run", "logs"):
        (tmp_path / name).mkdir()
    config = SimpleNamespace(owner_instance_id="auth-test", activity_resources={
        "component_download": ResourceVector(1000, 256 * 1024**2, 8, 0, 0, {})})
    manager = NativeCliAuth(SimpleNamespace(state_root=tmp_path / "state", run_root=tmp_path / "run",
        log_root=tmp_path / "logs", resource_configuration=config, resource_broker=object(), containment=None))
    monkeypatch.setattr(manager, "_available", lambda: True)
    monkeypatch.setattr(manager, "_installed", lambda transport: True)
    return manager


class WaitingRunner:
    def __init__(self, result="completed"):
        self.result = result
        self.started = threading.Event()
        self.finish = threading.Event()
        self.calls = []

    def __call__(self, *args, **kwargs):
        return self

    def run(self, request, command, **kwargs):
        self.calls.append((request, command, kwargs))
        self.started.set()
        while not self.finish.wait(0.01):
            if kwargs["cancellation"].is_set():
                return SimpleNamespace(status="cancelled")
        return SimpleNamespace(status=self.result)


def begin(manager, runner, transport="claude_agent_sdk"):
    manager._runner_factory = runner
    job = manager.start(transport, "worker", "first-party-ui:owner")
    assert runner.started.wait(2), "owned runner did not start"
    return job, manager._jobs[transport]


@pytest.mark.parametrize("url", [
    "http://claude.com/cai/oauth/authorize?code=one",
    "https://claude.com.evil.example/cai/oauth/authorize?code=one",
    "https://user@claude.com/cai/oauth/authorize?code=one",
    "https://claude.com:444/cai/oauth/authorize?code=one",
    "https://claude.com/cai/oauth/authorize#secret",
    "https://claude.com/another/path", "https://claude.com/cai/oauth/authorize\n",
])
def test_only_exact_official_https_sign_in_links_are_published(url):
    assert worker.sign_in_url("claude_agent_sdk", url) is None


def test_prompt_omits_raw_output_tokens_and_partial_links():
    raw = "access_token=should-never-escape\nhttps://accounts.x.ai/oauth2/device?user_code=1234-ABCD"
    assert worker.public_prompt("grok_cli", raw)["sign_in_url"] is None
    result = worker.public_prompt("grok_cli", raw + "\n")
    assert result == {"sign_in_url": "https://accounts.x.ai/oauth2/device?user_code=1234-ABCD",
                      "device_code": "1234-ABCD", "requires_code": False}
    assert "should-never-escape" not in str(result)


@pytest.mark.parametrize("local,mediated", [(False, False), (True, True), (False, True)])
@pytest.mark.parametrize("payload", [
    {"action": "cli.auth.start", "transport": "codex_cli", "role": "worker", "confirmed": True},
    {"action": "cli.auth.cancel", "job_id": "job"},
    {"action": "cli.auth.complete", "job_id": "job", "code": "secret-code"},
])
def test_auth_effects_never_reach_manager_from_models_or_remote_callers(local, mediated, payload):
    with pytest.raises(ApplicationServiceError) as error:
        handle_cli_auth(object(), context(local=local, mediated=mediated), payload)
    assert error.value.status == 403


def test_status_is_redacted_for_models_and_other_ui_owners(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner()
    _, row = begin(manager, runner)
    url = "https://claude.com/cai/oauth/authorize?state=private-state"
    write_document(row["directory"] / "status.json", {"phase": "waiting", "sign_in_url": url,
                    "device_code": None, "requires_code": True})
    try:
        assert manager.status("first-party-ui:owner")["providers"][2]["jobs"][0]["sign_in_url"] == url
        for owner in (None, "first-party-ui:another"):
            item = manager.status(owner)["providers"][2]["jobs"][0]
            assert item["sign_in_url"] is None and item["requires_code"] is False
        result = handle_cli_auth(manager, context(mediated=True), {"action": "cli.auth.status"})
        assert "private-state" not in str(result)
        with pytest.raises(LookupError):
            manager.cancel(row["job_id"], "first-party-ui:another")
    finally:
        manager.stop()
    assert not tuple((tmp_path / "run").iterdir())


def test_completion_input_is_single_use_and_cleared_with_owned_resources(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner()
    _, row = begin(manager, runner)
    mailbox = row["directory"]
    write_document(mailbox / "status.json", {"phase": "waiting",
        "sign_in_url": "https://claude.com/cai/oauth/authorize?state=private",
        "device_code": None, "requires_code": True})
    try:
        public = manager.complete(row["job_id"], "private-code#state", "first-party-ui:owner")
        assert "private-code" not in str(public) and public["requires_code"] is False
        assert manager.status("first-party-ui:owner")["providers"][2]["jobs"][0]["requires_code"] is False
        with pytest.raises(ValueError, match="not waiting"):
            manager.complete(row["job_id"], "again", "first-party-ui:owner")
        request, command, kwargs = runner.calls[0]
        assert request.workload_kind == "system" and request.lease_duration_ns > 600 * 10**9
        assert command[1:3] == ["-I", "-B"]
        assert Path(command[3]).resolve() == Path(worker.__file__).resolve()
        assert "-m" not in command
        assert "private-code" not in str(command) and "private-code" not in str(kwargs)
        runner.finish.set()
        row["thread"].join(2)
        assert row["phase"] == "completed" and not mailbox.exists()
        assert row["sign_in_url"] is None
    finally:
        manager.stop()


@pytest.mark.parametrize("result,expected", [("timeout", "timeout"), ("failed", "failed"), ("output_limit", "failed")])
def test_terminal_failures_clear_mailboxes_and_allow_a_new_attempt(tmp_path, monkeypatch, result, expected):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner(result)
    _, row = begin(manager, runner, "grok_cli")
    with pytest.raises(RuntimeError, match="already running"):
        manager.start("codex_cli", "worker", "first-party-ui:owner")
    runner.finish.set()
    row["thread"].join(2)
    assert row["phase"] == expected and not row["directory"].exists()
    next_runner = WaitingRunner()
    _, next_row = begin(manager, next_runner, "grok_cli")
    assert next_row["job_id"] != row["job_id"]
    assert manager.cancel(next_row["job_id"], "first-party-ui:owner")["phase"] == "cancelled"
    manager.stop()


def test_thread_start_failure_and_process_failure_leave_no_owned_work(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    class BadThread:
        def __init__(self, **kwargs):
            pass
        def start(self):
            raise RuntimeError("thread failed")
    manager._thread_factory = BadThread
    with pytest.raises(RuntimeError, match="could not start"):
        manager.start("codex_cli", "worker", "first-party-ui:owner")
    assert manager._jobs["codex_cli"]["phase"] == "failed"
    manager.stop()
    assert not tuple((tmp_path / "run").iterdir())


def test_governed_spawn_failure_does_not_persist_exception_or_claim_success(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    class Failure:
        def run(self, *args, **kwargs):
            raise RuntimeError("access_token=secret")
    manager._runner_factory = lambda *args, **kwargs: Failure()
    manager.start("codex_cli", "worker", "first-party-ui:owner")
    row = manager._jobs["codex_cli"]
    row["thread"].join(2)
    assert row["phase"] == "failed" and "secret" not in str(manager.status())
    manager.stop()


@pytest.mark.parametrize("suffix", ["CLI_ROOT", "EXECUTABLE", "CREDENTIAL_ENV"])
def test_custom_profile_or_host_executable_never_gets_guided_login(tmp_path, monkeypatch, suffix):
    manager = make_manager(tmp_path, monkeypatch)
    monkeypatch.setenv("AR_HARNESS_WORKER_" + suffix, "host-choice")
    with pytest.raises(ValueError, match="custom executable"):
        manager.start("codex_cli", "worker", "first-party-ui:owner")
    assert manager._jobs == {} and manager._directory is None


def test_runtime_execution_lease_spans_command_and_never_uses_host_fallback(tmp_path, monkeypatch):
    entered = []
    class Store:
        def __init__(self, root):
            pass
        @contextmanager
        def execution(self, component, fallback):
            assert fallback == ""
            entered.append(component)
            try:
                yield "/portable/bin/codex"
            finally:
                entered.clear()
    monkeypatch.setattr(worker, "NativeCliRuntimeStore", Store)
    with worker.official_command(tmp_path, "codex_cli") as command:
        assert entered == ["cli.codex"]
        assert command == ["/portable/bin/codex", "-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"]
    assert entered == []


def test_portable_homes_match_runtime_and_never_inherit_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "host-key")
    monkeypatch.setenv("CODEX_HOME", "host-folder")
    env, home = worker.auth_environment(tmp_path, "reviewer", "claude_agent_sdk")
    assert home == tmp_path / "harness/native-cli/reviewer/home"
    assert env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "harness/native-cli/worker/home/.claude")
    assert env["CODEX_HOME"] == str(home / ".codex")
    assert "host-key" not in str(env) and "host-folder" not in str(env)


def test_cancelled_request_cannot_start_process():
    with pytest.raises(ApplicationServiceError) as error:
        handle_cli_auth(object(), context(cancelled=True), {"action": "cli.auth.start",
            "transport": "grok_cli", "role": "worker", "confirmed": True})
    assert error.value.code == "models.cli_auth.cancelled"


def test_product_binding_dispatches_status_without_a_configured_model(tmp_path):
    from agent_rocko.component_application_services import build_component_application_service_bindings
    from agent_rocko.optional_components import OptionalComponentStateAuthority
    manager = SimpleNamespace(status=lambda owner: {"owner": owner, "available": True})
    bindings = build_component_application_service_bindings(OptionalComponentStateAuthority(tmp_path), native_cli_auth=manager)
    fleet = next(row for row in bindings if row.capability_id == "models.fleet")
    assert fleet.handler(context(), {"action": "cli.auth.status"}) == {"owner": "first-party-ui:owner", "available": True}


@pytest.mark.parametrize("outcome", ["complete", "output_limit", "timeout"])
def test_worker_keeps_raw_output_private_consumes_code_and_reaps_child(tmp_path, monkeypatch, outcome):
    class Pipe(io.BytesIO):
        def fileno(self):
            return 123
        def write(self, data):
            assert data == b"answer#state\n"
            process.returncode = 0
            return super().write(data)
    class Process:
        returncode = None
        stdin, stdout = Pipe(), Pipe()
        terminated = False
        waited = False
        def poll(self):
            return self.returncode
        def terminate(self):
            self.terminated = True
            self.returncode = -15
        def kill(self):
            self.returncode = -9
        def wait(self, timeout):
            self.waited = True
            return self.returncode
    process = Process()
    class Selector:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def register(self, *args):
            pass
        def select(self, timeout):
            return [True]
    reads = []
    def read(*args):
        reads.append(True)
        if outcome == "output_limit":
            return b"secret=" + b"x" * worker.MAX_OUTPUT
        if len(reads) == 1:
            write_document(tmp_path / "code.json", {"code": "answer#state"})
            return b"access_token=never-persist\nhttps://claude.com/cai/oauth/authorize?state=private\n"
        return b""
    clock = iter([0, 2] if outcome == "timeout" else [0, 0.1, 0.2])
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: process)
    monkeypatch.setattr(worker.selectors, "DefaultSelector", Selector)
    monkeypatch.setattr(worker.os, "set_blocking", lambda *args: None)
    monkeypatch.setattr(worker.os, "read", read)
    monkeypatch.setattr(worker.time, "monotonic", lambda: next(clock))
    if outcome == "output_limit":
        with pytest.raises(ValueError, match="output exceeded"):
            worker.run_login(["fixed-cli"], {}, tmp_path, tmp_path, "claude_agent_sdk", seconds=1)
    else:
        assert worker.run_login(["fixed-cli"], {}, tmp_path, tmp_path, "claude_agent_sdk", seconds=1) == (
            "completed" if outcome == "complete" else "timeout")
    assert process.waited and process.stdin.closed and process.stdout.closed
    assert process.terminated is (outcome != "complete")
    assert not (tmp_path / "code.json").exists()
    saved = (tmp_path / "status.json").read_text()
    assert "never-persist" not in saved and "private" not in saved and "answer#state" not in saved
    assert '"sign_in_url": null' in saved
