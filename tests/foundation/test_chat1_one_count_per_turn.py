"""chat1: one counted row per failed chat turn, on the innermost row that holds the reason (failure_mark).

Through the real path: the page's UI session, the real registry with the real chat service over a real fabric, the
real harness runtime, and the app's own audit sinks. The logs are composed as harness_bootstrap composes them: the
main operation log (the fabric's, the registry's and the page's rows) and the harness runtime's own store
(log_root/harness), which the failure reader does not search. Counted = log_failure's own reading (failure_of) over
the MAIN store only. Stand-ins only for the model's provider (a worker that fails) or, on the own-tools path, the
CLI's process (test_chat_own_tools_5a's stand-in Claude)."""
from __future__ import annotations

import json
import sys
from http.cookies import SimpleCookie

import pytest

from agent_rocko import cli, cli_job_fabric, workspace_session_bindings
from agent_rocko import model_route_cooling as cooling
from agent_rocko.application_service_http import ApplicationServiceHttpRequest
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.cli_job_runner import JobOutcome
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_COOKIE_NAME, FIRST_PARTY_UI_CSRF_HEADER, FIRST_PARTY_UI_INITIAL_SCOPES,
    FIRST_PARTY_UI_MARKER_HEADER, FIRST_PARTY_UI_REQUEST_ID_HEADER, FirstPartyUiHttpAdapter,
    FirstPartyUiSessionAuthority)
from agent_rocko.log_failure import failure_of
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
from .test_chat_model_backup import Failing, failed_chat, two
from .test_chat_own_tools_5a import claude  # noqa: F401
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
from .test_task_execution_authorization import PROMPT, USER

ORIGIN, HOST = "http://127.0.0.1:10190", "127.0.0.1:10190"
CHAT_ROWS = ("orchestrator.chat.own_tools_turn", "harness.model_tools.provider.failed", "model_call.watched",
             "harness.chat.model.failed", "orchestrator.chat.failed", "orchestrator.notification.failed",
             "orchestrator.chat.backup_failed", "capability.stream.rejected", "capability.stream.failed",
             "ui.request.completed", "ui.request.rejected")
BACKUP_ROUTES = ("provider.chat1-first", "provider.chat1-second")


@pytest.fixture(autouse=True)
def clean_routes():
    for provider in BACKUP_ROUTES:
        cooling.clear(provider)
    yield
    for provider in BACKUP_ROUTES:
        cooling.clear(provider)


class _Failing(_ToolExecutor):
    """The model's provider, failing as a provider does."""
    def __init__(self, error):
        super().__init__(())
        self.error = error

    def execute(self, request, **options):
        raise self.error()


class _LosingRows:
    """The main log, except that the named row cannot be written (its emit raises, as a failed write does)."""
    def __init__(self, log, event_type):
        self._log, self._event_type = log, event_type

    def __getattr__(self, name):
        return getattr(self._log, name)

    def emit(self, **row):
        if row.get("event_type") == self._event_type:
            raise OSError("this row could not be written")
        return self._log.emit(**row)


def _raising(_event):
    raise OSError("the registry's sink failed")


def _two_stores(root, fabric):
    """As harness_bootstrap: the fabric's log is the main store; the harness runtime writes its own (log_root/harness)."""
    fabric.harness.runtime.debug_log = OperationDebugLog(root / "logs" / "harness")


def _page(root, monkeypatch, fabric, *, registry_sink=None):
    """The page's way in: a UI session over the real registry with the real chat service on `fabric`."""
    log = fabric.operation_log
    _two_stores(root, fabric)
    monkeypatch.setattr(fabric, "_recent_chat_tool_ids", lambda *_: ["application.system.health"])
    monkeypatch.setattr(fabric, "require_capsule_permission", lambda **_: None)  # The page's owner may chat.
    registry = build_application_service_registry(
        build_orchestrator_application_service_bindings(fabric),
        audit_sink=cli._application_service_audit_sink(log) if registry_sink is None else registry_sink)
    authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES,
                                             audit_sink=cli._first_party_ui_audit_sink(log))
    adapter = FirstPartyUiHttpAdapter(registry, authority, ORIGIN)
    base = {"Host": HOST, "Sec-Fetch-Site": "same-origin", FIRST_PARTY_UI_MARKER_HEADER: "1"}
    opened = adapter.open_session(ApplicationServiceHttpRequest(
        "GET", "/api/ui/session", "", {**base, FIRST_PARTY_UI_REQUEST_ID_HEADER: "session-open"}, b"", "127.0.0.1"))
    cookie = SimpleCookie()
    cookie.load(opened.headers["Set-Cookie"])
    token, csrf = cookie[FIRST_PARTY_UI_COOKIE_NAME].value, json.loads(opened.body)["csrf_token"]
    [route] = [r for r in registry.definition("orchestrators.chat").routes if r.method == "POST"]
    path = route.path.replace("{capsule_id}", "rocko").replace("/api/v1/", "/api/ui/v1/", 1)

    def send(request_id):
        headers = {**base, FIRST_PARTY_UI_REQUEST_ID_HEADER: request_id, "Origin": ORIGIN,
                   "Content-Type": "application/json", "Accept": "text/event-stream",
                   "Cookie": f"{FIRST_PARTY_UI_COOKIE_NAME}={token}", FIRST_PARTY_UI_CSRF_HEADER: csrf}
        body = json.dumps({"capsule_id": "rocko", "request_id": request_id, "prompt": PROMPT, "stream": True}).encode()
        return adapter.handle_stream(ApplicationServiceHttpRequest("POST", path, "", headers, body, "127.0.0.1"),
                                     lambda _event: True)
    return send


def _rows(root):
    """The MAIN store only (the one the failure reader searches)."""
    path = root / "logs" / "operations.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _counted(root):
    return [(row["event_type"], failure_of(row)["kind"], failure_of(row)["code"])
            for row in _rows(root) if failure_of(row) is not None]


def _passed_on(root):
    return sorted({row["event_type"] for row in _rows(root)
                   if (row.get("details") or {}).get("failure_passed_on") is True})


def _passed_on_codes(root):
    return {row["details"].get("passed_on_code") for row in _rows(root)
            if (row.get("details") or {}).get("failure_passed_on") is True}


def _outer_rows_pass_on(root, *names):
    """The rows further out than the one counted row pass it on, under its code: the chat's own, the registry's and
    the page's."""
    passed = _passed_on(root)
    [(_event, _kind, code)] = _counted(root)
    return (set(names) <= set(passed) and any(name.startswith("capability.stream.") for name in passed)
            and _passed_on_codes(root) == {code})  # Each passes on the counted row's own code.


def _shown(root):
    return [(row["event_type"], row.get("outcome"), failure_of(row) and failure_of(row)["code"],
             (row.get("details") or {}).get("failure_passed_on")) for row in _rows(root)
            if row["event_type"] in CHAT_ROWS]


# --- the mediated path: the inner row is the model call's own (STEP1-G) -----------------------------------------------
def test_a_provider_failure_on_ar_s_own_loop_counts_once_on_the_model_call_s_row(tmp_path, monkeypatch):
    fabric, _broker, _calls = _mediated_chat_fabric(
        tmp_path, _Failing(lambda: ModelProviderError("provider_rate_limited", "slow down", status_code=429)))
    _page(tmp_path, monkeypatch, fabric)("mediated-fails")
    counted = _counted(tmp_path)
    assert len(counted) == 1, _shown(tmp_path)
    assert counted[0][0] in ("harness.model_tools.provider.failed", "model_call.watched") and counted[0][2] == \
        "provider_rate_limited", _shown(tmp_path)
    assert _outer_rows_pass_on(tmp_path, "orchestrator.chat.failed", "ui.request.completed"), _shown(tmp_path)


def test_a_non_provider_failure_on_ar_s_own_loop_counts_once_on_the_model_call_s_row(tmp_path, monkeypatch):
    """The fabric re-labels it (ModelHarnessRuntimeError from it): the new error carries the counted failure."""
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _Failing(lambda: RuntimeError("the worker broke")))
    _page(tmp_path, monkeypatch, fabric)("mediated-breaks")
    counted = _counted(tmp_path)
    assert len(counted) == 1 and counted[0][0] in ("harness.model_tools.provider.failed", "model_call.watched"), \
        _shown(tmp_path)
    assert _outer_rows_pass_on(tmp_path, "orchestrator.chat.failed", "ui.request.completed"), _shown(tmp_path)


# --- no inner row: the innermost MAIN-store chat row counts, with the error's own code ----------------------------------
def _fails_before_the_model(fabric, monkeypatch, error):
    def composition(*_args, **_kwargs):
        raise error
    monkeypatch.setattr(fabric, "_run_mediated_chat_composition", composition)


def test_a_turn_failing_with_no_inner_row_counts_once_on_the_main_log_s_chat_row_with_its_code(tmp_path,
                                                                                                monkeypatch):
    """M1: the harness runtime's row is in its own store, which no failure reader searches: it never marks. M3: a
    provider-class error whose code the standard gives no kind reads provider."""
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    _fails_before_the_model(fabric, monkeypatch, ModelProviderError("route_unreliable", "the route is unreliable"))
    _page(tmp_path, monkeypatch, fabric)("no-inner")
    assert _counted(tmp_path) == [("orchestrator.chat.failed", "provider", "route_unreliable")], _shown(tmp_path)
    assert _outer_rows_pass_on(tmp_path, "ui.request.completed"), _shown(tmp_path)
    harness = [json.loads(line) for line in (tmp_path / "logs" / "harness" / "operations.jsonl").read_text(
        encoding="utf-8").splitlines()]
    assert [row["details"].get("error_code") for row in harness if row["event_type"] == "harness.chat.model.failed"] \
        == ["route_unreliable"]  # Its own store still says what failed, with the error's code.


def test_a_failure_with_no_code_counts_once_on_the_main_log_s_chat_row(tmp_path, monkeypatch):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    _fails_before_the_model(fabric, monkeypatch, RuntimeError("an internal fault"))
    _page(tmp_path, monkeypatch, fabric)("no-code")
    assert [e for e, _k, _c in _counted(tmp_path)] == ["orchestrator.chat.failed"], _shown(tmp_path)
    assert _outer_rows_pass_on(tmp_path, "ui.request.completed"), _shown(tmp_path)


def test_a_chat_row_that_cannot_be_written_leaves_the_next_row_out_counting(tmp_path, monkeypatch):
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    _fails_before_the_model(fabric, monkeypatch, ModelProviderError("route_unreliable", "the route is unreliable"))
    send = _page(tmp_path, monkeypatch, fabric)
    fabric.operation_log = _LosingRows(fabric.operation_log, "orchestrator.chat.failed")
    send("lost-chat-row")
    counted = _counted(tmp_path)
    assert len(counted) == 1 and counted[0][0].startswith("capability.stream."), _shown(tmp_path)


def test_with_no_registry_row_in_the_log_the_page_still_passes_on_the_inner_count(tmp_path, monkeypatch):
    """M5: the registry's sink failed, but a row further in counted the failure: the page's row passes it on."""
    fabric, _broker, _calls = _mediated_chat_fabric(tmp_path, _ToolExecutor(()))
    _fails_before_the_model(fabric, monkeypatch, ModelProviderError("route_unreliable", "the route is unreliable"))
    _page(tmp_path, monkeypatch, fabric, registry_sink=_raising)("unlogged-registry")
    assert _counted(tmp_path) == [("orchestrator.chat.failed", "provider", "route_unreliable")], _shown(tmp_path)
    assert "ui.request.completed" in _passed_on(tmp_path) and _passed_on_codes(tmp_path) == {"route_unreliable"}, \
        _shown(tmp_path)


# --- the backup path: a failed turn and its failed backup are two failures, counted twice -------------------------------
def test_a_failed_turn_and_its_failed_backup_count_twice(tmp_path):
    """M2: each turn's own model-call row counts; the backup's notification row and its backup_failed row pass on."""
    first = Failing(BACKUP_ROUTES[0], "grok-4.7")
    second = Failing(BACKUP_ROUTES[1], "deepseek-flash")
    fabric, _first, _second = two(tmp_path, first, second)
    _two_stores(tmp_path, fabric)
    failed_chat(fabric)
    assert len(first.requests) == 1 and len(second.requests) == 1
    counted = _counted(tmp_path)
    assert [event for event, _kind, _code in counted] == ["harness.model_tools.provider.failed"] * 2, _shown(tmp_path)
    assert {"orchestrator.chat.failed", "orchestrator.notification.failed", "orchestrator.chat.backup_failed"} <= set(
        _passed_on(tmp_path)), _shown(tmp_path)


# --- the own-tools path: the turn's own row is the inner one -----------------------------------------------------------
UNKNOWN_RETRIES_CLAUDE = r'''#!{python} -I
import json, sys, time
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="job", event="model")
for _ in range(3):  # Retries whose kind the CLI does not say (as on 11-20's failed turn).
    out(type="job", event="retry", kind="something_new")
time.sleep(60)
'''


def _own_tools(claude, monkeypatch):  # noqa: F811
    root = claude.root / "f"  # Short: the turn's proxy socket under the fabric's state must fit Linux's 107 bytes.
    fabric, _broker, _calls = _mediated_chat_fabric(root, _ToolExecutor(()))
    monkeypatch.setattr(cli_job_fabric, "cli_route_executor", lambda _provider: claude.cli)
    # The chat has no project: the real fabric gives it its own private workspace (5a's stand-in path is undone).
    monkeypatch.setattr(workspace_session_bindings, "_capsule_workspace_binding", lambda _fabric, _capsule_id: None)
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9  # Full auto's allowance (as the app).
    authority = fabric.task_execution_authority = TaskExecutionAuthorization(
        BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric)))
    authority.grant(USER, capsule_id="rocko", request_id="own-tools-fails", prompt=PROMPT,
                    options={"mode": "full_auto", "max_effects": 2})
    return root, fabric


@POSIX
@SANDBOX
def test_an_own_tools_turn_whose_provider_fails_counts_once_on_its_own_row_as_provider(claude, monkeypatch):
    (claude.root / "prog" / "bin" / "fakeclaude").write_text(UNKNOWN_RETRIES_CLAUDE.format(python=sys.executable))
    root, fabric = _own_tools(claude, monkeypatch)
    _page(root, monkeypatch, fabric)("own-tools-fails")
    assert _counted(root) == [("orchestrator.chat.own_tools_turn", "provider", "provider_unavailable")], _shown(root)
    assert _outer_rows_pass_on(root, "orchestrator.chat.failed", "ui.request.completed"), _shown(root)


@POSIX
@SANDBOX
def test_an_own_tools_turn_that_fails_without_a_code_counts_once_under_the_raised_error_s_code(claude, monkeypatch):
    """M4: the job ended not ok with no code (no error and no return code: cli_job_runner's ok rule): the turn raises
    cli_job_failed, and its own row says that code, so it counts there once and marks."""
    root, fabric = _own_tools(claude, monkeypatch)
    claude.cli.run_job = lambda job, cancellation=None: JobOutcome(
        provider="claude-sdk", ok=False, code=None, stopped_by=None, message=None, final_text="", returncode=None,
        watch={}, steps=[], proxy={}, diff={}, login="", records="")
    _page(root, monkeypatch, fabric)("own-tools-fails")
    assert _counted(root) == [("orchestrator.chat.own_tools_turn", "unknown", "cli_job_failed")], _shown(root)
    assert _outer_rows_pass_on(root, "orchestrator.chat.failed", "ui.request.completed"), _shown(root)
