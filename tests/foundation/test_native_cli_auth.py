"""Sign-in lifecycle, account boundaries and prompt redaction; no real providers."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import io
import threading
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko import native_cli_auth as auth
from agent_rocko.native_cli_auth import NativeCliAuth, record_cli_reply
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
    monkeypatch.setattr(auth, "_login_present", lambda *_: True)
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


def begin(manager, runner, transport="claude_agent_sdk", role="worker"):
    manager._runner_factory = runner
    job = manager.start(transport, role, "first-party-ui:owner")
    assert runner.started.wait(2), "owned runner did not start"
    return job, manager._jobs[transport, role]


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
    assert worker.public_prompt("grok_cli", raw, allow_unterminated=False)["sign_in_url"] is None
    result = worker.public_prompt("grok_cli", raw + "\n")
    assert result == {"sign_in_url": "https://accounts.x.ai/oauth2/device?user_code=1234-ABCD",
                      "device_code": "1234-ABCD", "requires_code": False}
    assert "should-never-escape" not in str(result)


@pytest.mark.parametrize(("transport", "base"), [
    ("codex_cli", "https://auth.openai.com/codex/device"),
    ("grok_cli", "https://accounts.x.ai/oauth2/device"),
])
@pytest.mark.parametrize("suffix", ["", "/", "?flow=device", "/?user_code=ABCD-1234"])
def test_device_prompt_accepts_official_paths_at_end_of_output(transport, base, suffix):
    url = base + suffix
    assert worker.public_prompt(transport, "Open " + url)["sign_in_url"] == url
    assert worker.public_prompt(transport, "Open " + base + "/different")["sign_in_url"] is None
    assert worker.public_prompt(transport, "Open " + url.replace("https:", "http:"))["sign_in_url"] is None
    host = url.split("/")[2]
    assert worker.public_prompt(transport, "Open " + url.replace(host, host + ".other"))["sign_in_url"] is None


@pytest.mark.parametrize(("transport", "output", "expected"), [
    ("codex_cli", "https://auth.openai.com/codex/device FIRST123\nTrace DEF0-9999", "FIRST123"),
    ("grok_cli", "Code: ABCD-1234\nhttps://accounts.x.ai/oauth2/device\nTrace DEF0-9999", "ABCD-1234"),
    ("grok_cli", "https://accounts.x.ai/oauth2/device/?user_code=FIRST123\nTrace DEF0-9999", "FIRST123"),
    ("grok_cli", "https://accounts.x.ai/oauth2/device\nDevice code: FIRST123\nTrace DEF0-9999", "FIRST123"),
])
def test_device_prompt_keeps_first_printed_code(transport, output, expected):
    prompt = worker.public_prompt(transport, output)
    assert prompt["device_code"] == expected and prompt["requires_code"] is False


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


@pytest.mark.parametrize(("transport", "url"), [
    ("codex_cli", "https://auth.openai.com/codex/device"),
    ("grok_cli", "https://accounts.x.ai/oauth2/device/?user_code=ABCD-1234"),
])
def test_device_code_remains_until_governed_cleanup_announces_result(tmp_path, monkeypatch, transport, url):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner()
    _, row = begin(manager, runner, transport)
    mailbox = row["directory"] / "status.json"
    def job():
        return next(provider for provider in manager.status("first-party-ui:owner")["providers"]
                    if provider["transport"] == transport)["jobs"][0]
    try:
        write_document(mailbox, {"phase": "waiting", "sign_in_url": url, "device_code": "ABCD-1234", "requires_code": False})
        assert job()["device_code"] == "ABCD-1234"
        write_document(mailbox, {"phase": "completed", "sign_in_url": None, "device_code": None, "requires_code": False})
        assert job()["phase"] == "running"
        assert job()["device_code"] == "ABCD-1234" and job()["sign_in_url"] == url
        runner.finish.set()
        row["thread"].join(2)
        assert job()["phase"] == "completed" and job()["device_code"] is None
    finally:
        manager.stop()


def test_review_attempt_preserves_primary_completion(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner()
    primary, row = begin(manager, runner, "codex_cli")
    try:
        with pytest.raises(RuntimeError, match="already running"):
            manager.start("codex_cli", "reviewer", "first-party-ui:owner")
        runner.finish.set()
        row["thread"].join(2)
        review_runner = WaitingRunner()
        review, _ = begin(manager, review_runner, "codex_cli", "reviewer")
        jobs = {job["role"]: job for job in manager.status("first-party-ui:owner")["providers"][0]["jobs"]}
        assert jobs["worker"]["job_id"] == primary["job_id"] and jobs["worker"]["phase"] == "completed"
        assert jobs["reviewer"]["job_id"] == review["job_id"] and jobs["reviewer"]["phase"] == "starting"
    finally:
        manager.stop()


@pytest.mark.parametrize(("transport", "role", "reported_roles"), [
    ("codex_cli", "worker", {"worker"}),
    ("grok_cli", "reviewer", {"reviewer"}),
    ("claude_agent_sdk", "reviewer", {"reviewer"}),
])
def test_completed_sign_in_survives_restart_by_account_and_profile(tmp_path, monkeypatch, transport, role, reported_roles):
    manager = make_manager(tmp_path, monkeypatch)
    runner = WaitingRunner()
    _, row = begin(manager, runner, transport, role)
    try:
        runner.finish.set()
        row["thread"].join(2)
        assert row["phase"] == "completed"
        _, retry = begin(manager, WaitingRunner("failed"), transport, role)
        manager._runner_factory.finish.set()
        retry["thread"].join(2)
        assert retry["phase"] == "failed"
    finally:
        manager.stop()
    restarted = NativeCliAuth(manager.composition)
    status = restarted.status("first-party-ui:another")
    for provider in status["providers"]:
        assert provider["jobs"] == []
        expected = {key: row["updated_at_ns"] // 1_000_000 for key in reported_roles} if provider["transport"] == transport else {}
        assert provider["completed_profiles"] == expected
    restarted.stop()


def test_claude_primary_completion_never_copies_to_another_profile(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    _, row = begin(manager, WaitingRunner())
    manager._runner_factory.finish.set()
    row["thread"].join(2)
    assert manager.status()["providers"][2]["completed_profiles"] == {"worker": row["updated_at_ns"] // 1_000_000}
    manager.stop()
    monkeypatch.setenv("AR_HARNESS_REVIEWER_CLI_ROOT", str(tmp_path / "separate-review"))
    assert NativeCliAuth(manager.composition).status()["providers"][2]["completed_profiles"] == {
        "worker": row["updated_at_ns"] // 1_000_000}


def test_sign_in_record_clears_on_missing_login_first_failed_reply_and_later_sign_out(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    state = manager.composition.state_root
    _, row = begin(manager, WaitingRunner(), "codex_cli", "worker")
    manager._runner_factory.finish.set()
    row["thread"].join(2)
    _, review = begin(manager, WaitingRunner(), "codex_cli", "reviewer")
    manager._runner_factory.finish.set()
    review["thread"].join(2)

    def reply(role, *, failed=False, signed_out=False, started=None):
        home = state / "harness/native-cli" / role / "home"
        record_cli_reply(state, "codex_cli", {"HOME": str(home), "CODEX_HOME": str(home / ".codex")},
                         started or time.time_ns(), failed=failed, signed_out=signed_out)

    def status():
        return manager.status()["providers"][0]

    try:
        reply("worker", failed=True, started=row["updated_at_ns"] - 1)
        assert set(status()["completed_profiles"]) == {"worker", "reviewer"}
        reply("worker", failed=True)
        assert set(status()["completed_profiles"]) == {"reviewer"}
        assert [job["role"] for job in status()["jobs"]] == ["reviewer"]
        reply("reviewer")
        reply("reviewer", failed=True)
        assert set(status()["completed_profiles"]) == {"reviewer"}
        reply("reviewer", failed=True, signed_out=True)
        assert status()["completed_profiles"] == {} and status()["jobs"] == []
        _, row = begin(manager, WaitingRunner(), "codex_cli", "worker")
        manager._runner_factory.finish.set()
        row["thread"].join(2)
        assert status()["completed_profiles"]
        monkeypatch.setattr(auth, "_login_present", lambda *_: False)
        assert status()["completed_profiles"] == {} and status()["jobs"] == []
        monkeypatch.setattr(auth, "_login_present", lambda *_: True)
        assert NativeCliAuth(manager.composition).status()["providers"][0]["completed_profiles"] == {}
    finally:
        manager.stop()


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
        assert manager.complete(row["job_id"], "again", "first-party-ui:owner")["phase"] == "running"
        assert "private-code" in (mailbox / "code.json").read_text()
        assert "again" not in (mailbox / "code.json").read_text()
        request, command, kwargs = runner.calls[0]
        assert request.workload_kind == "system" and request.lease_duration_ns > 600 * 10**9
        assert command[1:3] == ["-I", "-B"]
        assert Path(command[3]).resolve() == Path(worker.__file__).resolve()
        assert command[-2:] == ["--deadline-at-ms", str(row["deadline_at_ms"])]
        assert "-m" not in command
        assert "private-code" not in str(command) and "private-code" not in str(kwargs)
        runner.finish.set()
        row["thread"].join(2)
        assert row["phase"] == "completed" and not mailbox.exists()
        assert row["sign_in_url"] is None
    finally:
        manager.stop()


def test_deadline_is_authoritative_for_status_submit_and_restart(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    now = time.time_ns()
    monkeypatch.setattr(time, "time_ns", lambda: now)
    initial, row = begin(manager, WaitingRunner())
    try:
        assert initial["seconds_remaining"] == worker.TIMEOUT_SECONDS
        assert "deadline_at_ms" not in initial
        now += 1_250_000_000
        assert manager.status("first-party-ui:owner")["providers"][2]["jobs"][0]["seconds_remaining"] == 599
        now = row["deadline_at_ms"] * 1_000_000
        payload = {"action": "cli.auth.complete", "job_id": row["job_id"], "code": "private-code"}
        result = handle_cli_auth(manager, context(), payload)
        assert result["job"]["phase"] == "timeout"
        assert result["job"]["seconds_remaining"] == 0
        assert result["job"]["detail"] == "This sign-in ran out of time. Start again."
        assert manager.status("first-party-ui:owner")["providers"][2]["jobs"][0]["phase"] == "timeout"
        assert not (row["directory"] / "code.json").exists()
        assert "private-code" not in str(result)
        restarted, _ = begin(manager, WaitingRunner())
        assert restarted["job_id"] != row["job_id"]
        assert restarted["seconds_remaining"] == worker.TIMEOUT_SECONDS
    finally:
        manager.stop()


def test_submit_reports_retryable_format_errors_and_missing_attempts(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    _, row = begin(manager, WaitingRunner())
    write_document(row["directory"] / "status.json", {"phase": "waiting",
        "sign_in_url": "https://claude.com/cai/oauth/authorize?state=private",
        "device_code": None, "requires_code": True})
    try:
        payload = {"action": "cli.auth.complete", "job_id": row["job_id"], "code": "private code"}
        with pytest.raises(ApplicationServiceError) as invalid:
            handle_cli_auth(manager, context(), payload)
        assert invalid.value.code == "models.cli_auth.code_invalid"
        assert "private code" not in str(invalid.value)
        assert manager.status("first-party-ui:owner")["providers"][2]["jobs"][0]["requires_code"] is True
        with pytest.raises(ApplicationServiceError) as missing:
            handle_cli_auth(manager, context(), {**payload, "job_id": "missing", "code": "private-code"})
        assert missing.value.code == "models.cli_auth.attempt_unavailable"
        assert "private-code" not in str(missing.value)
    finally:
        manager.stop()


def test_worker_does_not_spawn_after_the_server_deadline(tmp_path, monkeypatch):
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("expired attempt spawned"))
    expired_at = time.time_ns() // 1_000_000 - 1
    assert worker.run_login(["fixed-cli"], {}, tmp_path, tmp_path, "claude_agent_sdk", deadline_at_ms=expired_at) == "timeout"
    assert '"phase": "timeout"' in (tmp_path / "status.json").read_text()


def test_replaced_attempt_refuses_its_old_code_without_touching_the_new_job(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    old, _ = begin(manager, WaitingRunner())
    try:
        manager.cancel(old["job_id"], "first-party-ui:owner")
        current, row = begin(manager, WaitingRunner())
        write_document(row["directory"] / "status.json", {"phase": "waiting",
            "sign_in_url": "https://claude.com/cai/oauth/authorize?state=fresh",
            "device_code": None, "requires_code": True})
        with pytest.raises(ApplicationServiceError) as error:
            handle_cli_auth(manager, context(), {"action": "cli.auth.complete", "job_id": old["job_id"], "code": "old-code"})
        assert error.value.code == "models.cli_auth.attempt_unavailable"
        assert "old-code" not in str(error.value)
        assert not (row["directory"] / "code.json").exists()
        assert manager.complete(current["job_id"], "new-code", "first-party-ui:owner")["phase"] == "running"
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
    assert manager._jobs["codex_cli", "worker"]["phase"] == "failed"
    manager.stop()
    assert not tuple((tmp_path / "run").iterdir())


def test_governed_spawn_failure_does_not_persist_exception_or_claim_success(tmp_path, monkeypatch):
    manager = make_manager(tmp_path, monkeypatch)
    class Failure:
        def run(self, *args, **kwargs):
            raise RuntimeError("access_token=secret")
    manager._runner_factory = lambda *args, **kwargs: Failure()
    manager.start("codex_cli", "worker", "first-party-ui:owner")
    row = manager._jobs["codex_cli", "worker"]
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


def test_own_tools_job_reply_confirms_or_clears_the_guided_sign_in(tmp_path, monkeypatch):
    from agent_rocko.cli_job_runner import _note_sign_in
    for suffix in ("CLI_ROOT", "EXECUTABLE", "CREDENTIAL_ENV"):
        monkeypatch.delenv(f"AR_HARNESS_WORKER_{suffix}", raising=False)
    state = tmp_path / "state"
    home = state / "harness/native-cli/worker/home"
    path = state / "cli-sign-in.json"
    logins = {"codex_cli": ("codex", "CODEX_HOME", ".codex"), "claude_agent_sdk": ("claude-sdk", "CLAUDE_CONFIG_DIR", ".claude")}

    def saved(transport):
        write_document(path, {transport: {"worker": {"completed_at_ns": 100, "verified": False}}})

    def job(transport, ok, stopped_by=None, *, root_field="managed_cli_state_root"):
        provider, variable, folder = logins[transport]
        adapter = SimpleNamespace(provider_name=provider, environment={"HOME": str(home), variable: str(home / folder)},
                                  **{root_field: state})
        _note_sign_in(adapter, SimpleNamespace(ok=ok, stopped_by=stopped_by), 200)

    def record(transport):
        return auth._load_completions(path).get(transport, {}).get("worker")

    saved("codex_cli")
    job("codex_cli", False, "no_progress")  # An ordinary failure says nothing about the sign-in.
    assert record("codex_cli") == {"completed_at_ns": 100, "verified": False}
    job("codex_cli", True)
    assert record("codex_cli") == {"completed_at_ns": 100, "verified": True}
    saved("codex_cli")
    job("codex_cli", False, "signed_out")
    assert record("codex_cli") is None
    saved("claude_agent_sdk")  # Claude's SDK adapter keeps its state root under another name.
    job("claude_agent_sdk", True, root_field="managed_sdk_state_root")
    assert record("claude_agent_sdk")["verified"] is True
    saved("claude_agent_sdk")
    job("claude_agent_sdk", True, root_field="unrelated")  # No managed root: an outside login is never touched.
    assert record("claude_agent_sdk")["verified"] is False
