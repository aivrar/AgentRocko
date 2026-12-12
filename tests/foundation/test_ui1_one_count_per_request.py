"""ui1: one counted failure row per refused UI request, across the UI session and the service registry.

Real registry, real UI session, the app's own audit sinks (cli.py) writing one real log; counted = log_failure's own
reading (failure_of). The innermost row that holds the reason counts; ui.request.completed passes it on, but only when
that row's sink said it is in the log (the receipt). Tests named "unchanged" hold today's behaviour."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from http.cookies import SimpleCookie
from pathlib import Path

import pytest

from agent_rocko import cli
from agent_rocko.application_service_http import ApplicationServiceHttpRequest
from agent_rocko.application_services import (
    ApplicationCapabilityStatus, ApplicationServiceDefinition, ApplicationServiceError, ApplicationServiceRegistry,
    ApplicationServiceRoute, ApplicationServiceStreamEvent)
import agent_rocko.first_party_ui as first_party_ui
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_COOKIE_NAME, FIRST_PARTY_UI_CSRF_HEADER, FIRST_PARTY_UI_INITIAL_SCOPES,
    FIRST_PARTY_UI_MARKER_HEADER, FIRST_PARTY_UI_REQUEST_ID_HEADER, FIRST_PARTY_UI_TIMEOUT_HEADER, FirstPartyUiError,
    FirstPartyUiHttpAdapter, FirstPartyUiSessionAuthority)
from agent_rocko.log_failure import failure_of
from agent_rocko.operation_debug_log import OperationDebugLog

ORIGIN, HOST = "http://127.0.0.1:10190", "127.0.0.1:10190"
UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"


def _status(capability_id):
    return ApplicationCapabilityStatus(capability_id, "available", "ready", "verified", True)


def _late(context, _payload):
    """A handler that finds its own deadline past, as a live handler says it."""
    while not context.deadline_expired():
        time.sleep(0.002)
    raise ApplicationServiceError("capability.deadline_exceeded", "Capability deadline expired", status=408)


def _cancelled(_context, _payload):
    """chat1: a page poll whose product state was cancelled under it (the live 408 row of 11-21)."""
    raise ApplicationServiceError("product_state.cancelled", "The product state was cancelled", status=408)


def _chat_invoke(_context, payload):
    if payload.get("stop") is True:
        raise ApplicationServiceError("orchestrators.chat.stopped", "Stopped", status=409)
    return {}


def _chat(_context, payload, emit):
    """A host-owned chat stream: the person stops it, or the page lets go of it after its first delta; then the turn
    may still fail (V6)."""
    if payload.get("stop") is True:
        raise ApplicationServiceError("orchestrators.chat.stopped", "Stopped", status=409)
    emit(ApplicationServiceStreamEvent(1, "content.delta", {"delta": "x"}))
    after = payload.get("after_let_go")
    if after == "service":
        try:
            raise RuntimeError("the turn's own fault")
        except RuntimeError as cause:
            raise ApplicationServiceError("orchestrators.chat.turn_failed", "The turn failed", status=500) from cause
    if after == "internal":
        raise KeyError("an internal fault")
    if after == "stopped":
        raise ApplicationServiceError("orchestrators.chat.stopped", "Stopped", status=409)
    return {}


def _breaking(_context, _payload, _emit):
    raise ApplicationServiceError("system.stream_broke", "The stream broke", status=500)


class _Observability:
    """The combined sink's telemetry half (not under test): takes every row."""
    def application_service_audit_sink(self, _collector_id):
        return lambda _event: None


class _ServiceRowsFail:
    """The real log, except that an application-service row cannot be written (the combined sink swallows it)."""
    def __init__(self, log):
        self._log = log

    def emit(self, **row):
        if row.get("component") == "application.services":
            raise OSError("this row could not be written")
        return self._log.emit(**row)


def _raising(_event):
    raise OSError("the registry's sink failed")


@pytest.fixture
def ui(tmp_path, request):
    mode = getattr(request, "param", "real")
    log_root = tmp_path / "logs"
    log = OperationDebugLog(log_root)
    registry_sink = {
        "real": lambda: cli._application_service_audit_sink(log),
        "absent": lambda: None,
        "raises": lambda: _raising,
        "combined": lambda: cli._combined_application_service_audit_sink(log, _Observability()),
        "combined_log_fails": lambda: cli._combined_application_service_audit_sink(_ServiceRowsFail(log),
                                                                                   _Observability()),
    }[mode]()
    registry = ApplicationServiceRegistry(audit_sink=registry_sink)
    for capability_id, path, handler, scopes, stream in (
            ("system.echo", "/api/v1/echo", lambda _c, payload: dict(payload), ("system:read",), None),
            ("system.late", "/api/v1/late", _late, ("system:read",), None),
            ("system.cancelled", "/api/v1/cancelled", _cancelled, ("system:read",), None),
            ("assets.content", "/api/v1/assets/{asset_id}/content", lambda _c, p: dict(p), ("system:read",), None),
            ("assets.locked", "/api/v1/locked/{asset_id}/content", lambda _c, p: dict(p), ("ui1:never",), None),
            ("orchestrators.chat", "/api/v1/chat", _chat_invoke, ("system:read",), _chat),
            ("system.breaking", "/api/v1/breaking", lambda _c, _p: {}, ("system:read",), _breaking),
            ("system.talk", "/api/v1/talk", lambda _c, _p: {}, ("system:read",), _chat)):
        methods = ("POST",) if stream else ("GET", "POST")
        registry.register(
            ApplicationServiceDefinition(
                capability_id, "ui1 test capability.",
                routes=tuple(ApplicationServiceRoute(method, path) for method in methods),
                required_scopes=scopes,
                **({"operation_modes": ("streaming",), "supports_cancellation": True} if stream else {})),
            handler, (lambda cid=capability_id: _status(cid)), *((stream,) if stream else ()))
    registry.freeze()
    authority = FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES,
                                             audit_sink=cli._first_party_ui_audit_sink(log))
    adapter = FirstPartyUiHttpAdapter(registry, authority, ORIGIN)
    headers = {"Host": HOST, "Sec-Fetch-Site": "same-origin", FIRST_PARTY_UI_MARKER_HEADER: "1",
               FIRST_PARTY_UI_REQUEST_ID_HEADER: "session-open"}
    opened = adapter.open_session(ApplicationServiceHttpRequest("GET", "/api/ui/session", "", headers, b"", "127.0.0.1"))
    cookie = SimpleCookie()
    cookie.load(opened.headers["Set-Cookie"])
    session = {"token": cookie[FIRST_PARTY_UI_COOKIE_NAME].value, "csrf": json.loads(opened.body)["csrf_token"]}

    def request(method, path, request_id, *, body=b"", csrf=True, extra=None):
        h = {"Host": HOST, "Sec-Fetch-Site": "same-origin", FIRST_PARTY_UI_MARKER_HEADER: "1",
             FIRST_PARTY_UI_REQUEST_ID_HEADER: request_id,
             "Cookie": f"{FIRST_PARTY_UI_COOKIE_NAME}={session['token']}"}
        if csrf:
            h[FIRST_PARTY_UI_CSRF_HEADER] = session["csrf"]
        if method != "GET":
            h.update({"Origin": ORIGIN, "Content-Type": "application/json"})
        h.update(extra or {})
        return ApplicationServiceHttpRequest(method, path, "", h, body, "127.0.0.1")

    def rows(request_id):
        path = log_root / "operations.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [row for row in found if (row.get("correlation") or {}).get("request_id") == request_id]

    def counted(request_id):
        return [(row["event_type"], failure_of(row)["kind"], failure_of(row)["code"])
                for row in rows(request_id) if failure_of(row) is not None]

    def row(request_id, event_type):
        [found] = [row for row in rows(request_id) if row["event_type"] == event_type]
        return found

    def passed_on(request_id, event_type):
        details = row(request_id, event_type)["details"]
        return (details.get("failure_passed_on"), details.get("passed_on_code"), details.get("passed_on_kind"))

    adapter.row = row
    return adapter, request, counted, passed_on


def _stream(adapter, request, path, request_id, body=b"{}", *, page_stays=True):
    return adapter.handle_stream(request("POST", path, request_id, body=body, extra={"Accept": "text/event-stream"}),
                                 lambda _event: page_stays)


def _native(adapter, request, path, request_id, capability_id, raise_in_body=None):
    with pytest.raises(FirstPartyUiError) as refused:
        with adapter.admit_native_response(request("GET", path, request_id), expected_capability_id=capability_id):
            if raise_in_body is not None:
                raise raise_in_body
    return refused.value


def _native_ui_refusal(adapter, request, request_id):
    """Admitted (the registry's preflight let it through), then the UI itself refuses while it serves the body."""
    _native(adapter, request, "/api/ui/v1/assets/a1/content", request_id, "assets.content",
            FirstPartyUiError("ui.range_invalid", "The requested range is invalid", status=416))


# --- U1: the registry's row counts, the UI's rows pass on (with the receipt) ------------------------------------------
def test_a_timed_out_get_counts_once_on_the_registry_s_row(ui):
    adapter, request, counted, passed_on = ui
    response = adapter.handle(request("GET", "/api/ui/v1/late", "late-1", extra={FIRST_PARTY_UI_TIMEOUT_HEADER: "30"}))
    assert response.status == 408
    assert counted("late-1") == [("capability.invoke.rejected", "clock", "capability.deadline_exceeded")]
    assert passed_on("late-1", "ui.request.completed") == (True, "capability.deadline_exceeded", "clock")


def test_a_cancelled_page_poll_writes_no_pass_on_and_counts_nowhere(ui):
    """chat1: a row passes on only what a row below COUNTED. The registry's cancel counts nowhere (the standard), so
    the UI's completed row stays as before ui1: rejected, no pass-on, not counted."""
    adapter, request, counted, passed_on = ui
    response = adapter.handle(request("GET", "/api/ui/v1/cancelled", "cancelled-poll"))
    assert response.status == 408
    assert adapter.row("cancelled-poll", "capability.invoke.rejected")["details"]["error_code"] ==         "product_state.cancelled"
    assert counted("cancelled-poll") == []
    assert passed_on("cancelled-poll", "ui.request.completed") == (None, None, None)
    assert adapter.row("cancelled-poll", "ui.request.completed")["outcome"] == "rejected"


@pytest.mark.parametrize("ui", ["combined"], indirect=True)
def test_through_the_app_s_combined_sink_the_registry_s_row_counts_once(ui):
    adapter, request, counted, passed_on = ui
    response = adapter.handle(request("GET", "/api/ui/v1/locked/a1/content", "locked-invoke"))
    code = json.loads(response.body)["error"]["code"]
    assert [(event_type, c) for event_type, _kind, c in counted("locked-invoke")] == [("capability.invoke.rejected", code)]
    assert passed_on("locked-invoke", "ui.request.completed")[:2] == (True, code)


@pytest.mark.parametrize("ui", ["absent", "raises", "combined_log_fails"], indirect=True)
@pytest.mark.parametrize("path", ["invoke", "stream", "native"])
def test_when_the_registry_s_row_is_not_in_the_log_the_ui_row_counts_once(ui, path):
    """V1: no sink, a sink that raises, or the app's combined sink whose log half failed: no receipt, so the UI's own
    row counts (once), never zero times."""
    adapter, request, counted, passed_on = ui
    if path == "invoke":
        response = adapter.handle(request("GET", "/api/ui/v1/locked/a1/content", "unlogged"))
        code, where = json.loads(response.body)["error"]["code"], "ui.request.completed"
    elif path == "stream":
        response = _stream(adapter, request, "/api/ui/v1/breaking", "unlogged")
        code, where = "system.stream_broke", "ui.request.completed"
    else:
        code = _native(adapter, request, "/api/ui/v1/locked/a1/content", "unlogged", "assets.locked").code
        where = "ui.request.rejected"
    [(event_type, _kind, counted_code)] = counted("unlogged")
    assert (event_type, counted_code) == (where, code)


def test_the_native_preflight_refusal_counts_once_on_the_registry_s_row(ui):
    adapter, request, counted, passed_on = ui
    code = _native(adapter, request, "/api/ui/v1/locked/a1/content", "native-refused", "assets.locked").code
    [(event_type, _kind, counted_code)] = counted("native-refused")
    assert event_type.startswith("capability.invoke.") and counted_code == code
    assert passed_on("native-refused", "ui.request.rejected")[:2] == (True, code)
    assert passed_on("native-refused", "ui.request.completed")[:2] == (True, code)


def test_a_stream_that_really_fails_counts_once_on_the_registry_s_row(ui):
    adapter, request, counted, passed_on = ui
    _stream(adapter, request, "/api/ui/v1/breaking", "stream-broke")
    [(event_type, _kind, code)] = counted("stream-broke")
    assert (event_type, code) == ("capability.stream.failed", "system.stream_broke")
    assert "ended_code" not in adapter.row("stream-broke", "capability.stream.failed")["details"]
    assert passed_on("stream-broke", "ui.request.completed")[:2] == (True, "system.stream_broke")


# --- U1: the UI's own refusals count on ui.request.rejected; a UI-own 5xx is internal ---------------------------------
def test_a_ui_own_refusal_after_admission_counts_once_on_ui_request_rejected(ui):
    adapter, request, counted, passed_on = ui
    _native_ui_refusal(adapter, request, "after-admission")
    assert counted("after-admission") == [("ui.request.rejected", "input", "ui.range_invalid")]
    assert passed_on("after-admission", "ui.request.completed") == (True, "ui.range_invalid", "input")


def test_a_ui_own_5xx_counts_once_as_internal(ui, monkeypatch):
    """handle(): a fault after admission, before the registry (its context cannot be built)."""
    adapter, request, counted, passed_on = ui
    def broken(*_args, **_kwargs):
        raise RuntimeError("context could not be built")
    monkeypatch.setattr(first_party_ui, "ApplicationServiceContext", broken)
    response = adapter.handle(request("GET", "/api/ui/v1/echo", "ui-500"))
    assert response.status == 500
    assert counted("ui-500") == [("ui.request.rejected", "internal", "ui.internal_error")]
    assert passed_on("ui-500", "ui.request.completed") == (True, "ui.internal_error", "internal")


def test_a_ui_own_error_on_the_native_path_still_counts_once_on_the_ui_row(ui):
    """The same handler, a UI error that is not the registry's refusal: it counts, once, on the UI's own row."""
    adapter, request, counted, passed_on = ui
    _native(adapter, request, "/api/ui/v1/assets/a1/content", "native-own", "assets.content",
            FirstPartyUiError("ui.internal_error", "Native UI response failed", status=500))
    assert counted("native-own") == [("ui.request.rejected", "internal", "ui.internal_error")]
    assert passed_on("native-own", "ui.request.completed") == (True, "ui.internal_error", "internal")


def _losing_rejections(adapter):
    real = adapter.authority._audit_sink
    def sink(event):
        if event["event_type"] == "ui.request.rejected":
            raise OSError("this row could not be written")
        return real(event)
    adapter.authority._audit_sink = sink


def test_an_unwritten_ui_own_5xx_row_leaves_the_completed_row_counting_it_as_internal(ui, monkeypatch):
    """V2: the completed row is then the counted one and carries the same declaration."""
    adapter, request, counted, passed_on = ui
    _losing_rejections(adapter)
    def broken(*_args, **_kwargs):
        raise RuntimeError("context could not be built")
    monkeypatch.setattr(first_party_ui, "ApplicationServiceContext", broken)
    adapter.handle(request("GET", "/api/ui/v1/echo", "lost-500"))
    assert counted("lost-500") == [("ui.request.completed", "internal", "ui.internal_error")]


# --- quiet ends (U3, V5) and a real failure after the page let go (V6) ------------------------------------------------
@pytest.mark.parametrize("body,code", [(b"{}", "capability.stream_disconnected"),
                                       (b'{"stop": true}', "orchestrators.chat.stopped"),
                                       (b'{"after_let_go": "stopped"}', "capability.stream_disconnected")],
                         ids=["let-go", "stopped", "stopped-after-let-go"])
def test_a_quiet_end_of_a_host_owned_stream_counts_nowhere(ui, body, code):
    """U3: the registry's completed row keeps the code under ended_code, which no failure reading counts."""
    adapter, request, counted, _passed_on = ui
    _stream(adapter, request, "/api/ui/v1/chat", "chat-end", body, page_stays=False)
    assert counted("chat-end") == []
    details = adapter.row("chat-end", "capability.stream.completed")["details"]
    assert details["ended_code"] == code and details["error_code"] is None
    assert "receiver_gone" not in details


def test_a_person_s_stop_on_a_chat_invoke_counts_nowhere(ui):
    """V5: handle() logs a host-owned quiet end as handle_stream does; the response is unchanged."""
    adapter, request, counted, _passed_on = ui
    response = adapter.handle(request("POST", "/api/ui/v1/chat", "chat-stop", body=b'{"stop": true}'))
    assert response.status == 409 and json.loads(response.body)["error"]["code"] == "orchestrators.chat.stopped"
    assert counted("chat-stop") == []
    completed = adapter.row("chat-stop", "ui.request.completed")
    assert completed["outcome"] == "completed" and completed["details"]["ended_code"] == "orchestrators.chat.stopped"


@pytest.mark.parametrize("after,code,error_class", [("service", "orchestrators.chat.turn_failed", "RuntimeError"),
                                                     ("internal", "capability.stream_failed", "KeyError")])
def test_a_real_failure_after_the_page_let_go_counts_once_with_its_code_and_class(ui, after, code, error_class):
    """V6: the answer to the gone page is unchanged (the stop); the registry's audit row counts the real failure."""
    adapter, request, counted, _passed_on = ui
    body = json.dumps({"after_let_go": after}).encode()
    response = _stream(adapter, request, "/api/ui/v1/chat", "late-fault", body, page_stays=False)
    quiet = _stream(adapter, request, "/api/ui/v1/chat", "quiet", b"{}", page_stays=False)
    assert (response.status, response.body.replace(b"late-fault", b"quiet")) == (quiet.status, quiet.body)
    [(event_type, _kind, counted_code)] = counted("late-fault")
    assert (event_type, counted_code) == ("capability.stream.failed", code)
    details = adapter.row("late-fault", "capability.stream.failed")["details"]
    assert details["receiver_gone"] is True and details["exception"]["type"] == error_class
    assert adapter.row("late-fault", "ui.request.completed")["outcome"] == "completed"


def test_unchanged_a_stream_the_disconnect_cancels_keeps_its_disconnect_row(ui):
    """V6 is for host-owned streams only: elsewhere the page letting go cancels the work, so a later error is that
    cancellation and the registry's row stays the counted disconnect, as today."""
    adapter, request, counted, passed_on = ui
    _stream(adapter, request, "/api/ui/v1/talk", "talk-gone", b'{"after_let_go": "service"}', page_stays=False)
    assert [(e, c) for e, _k, c in counted("talk-gone")] == [("capability.stream.rejected",
                                                              "capability.stream_disconnected")]
    assert "receiver_gone" not in adapter.row("talk-gone", "capability.stream.rejected")["details"]


@pytest.mark.parametrize("ui", ["absent"], indirect=True)
def test_a_real_failure_after_the_page_let_go_with_no_registry_row_counts_once_on_the_ui_row(ui):
    adapter, request, counted, _passed_on = ui
    _stream(adapter, request, "/api/ui/v1/chat", "late-unlogged", b'{"after_let_go": "service"}', page_stays=False)
    assert [(e, c) for e, _k, c in counted("late-unlogged")] == [("ui.request.completed", "orchestrators.chat.turn_failed")]


# --- unchanged behaviour ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("request_id,expected_kind,make", [
    ("no-csrf", "permission", lambda request: request("GET", "/api/ui/v1/echo", "no-csrf", csrf=False)),
    ("bad-body", "input", lambda request: request("POST", "/api/ui/v1/echo", "bad-body", body=b"{not json")),
], ids=["no-csrf", "bad-body"])
def test_unchanged_a_refusal_before_admission_counts_once(ui, request_id, expected_kind, make):
    adapter, request, counted, _passed_on = ui
    response = adapter.handle(make(request))
    assert 400 <= response.status < 500
    [(event_type, kind, code)] = counted(request_id)
    assert event_type == "ui.request.rejected" and kind == expected_kind and code.startswith("ui.")


def test_unchanged_when_the_ui_s_own_row_is_not_written_the_completed_row_counts(ui):
    """'Written' is the sink's receipt: a refusal row the sink did not take is no reason to pass on."""
    adapter, request, counted, passed_on = ui
    _losing_rejections(adapter)
    _native_ui_refusal(adapter, request, "lost-row")
    assert counted("lost-row") == [("ui.request.completed", "input", "ui.range_invalid")]
    assert passed_on("lost-row", "ui.request.completed") == (None, None, None)


# --- V3: the debug report keeps a quiet end's code ---------------------------------------------------------------------
DEBUG_REPORT = """
  import assert from 'node:assert/strict';
  const { buildDebugReport } = await import(process.argv[1]);
  const client = { diagnosticSourceRevision: null, async invoke(path) {
    if (path.startsWith('/logs')) return { records: [
      { event_type: 'capability.stream.completed', outcome: 'completed',
        details: { error_code: null, ended_code: 'capability.stream_disconnected' } },
      { event_type: 'capability.stream.failed', outcome: 'failed', details: { error_code: 'system.stream_broke' } }] };
    return {};
  } };
  const report = JSON.parse(await buildDebugReport(client, {}));
  assert.deepEqual(report.logs.map((row) => [row.error_code, row.ended_code]),
                   [[null, 'capability.stream_disconnected'], ['system.stream_broke', null]]);
"""


def test_the_debug_report_keeps_a_quiet_end_s_code():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped debug report")
    result = subprocess.run([node, "--input-type=module", "--eval", DEBUG_REPORT, (UI / "debug-report.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
