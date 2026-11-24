"""L5 (live 2026-11-23): in the first minute after a start the Chat page's routing check (GET
orchestrators?action=routing) was answered orchestrators.read.routing_check_unfinished, and each answer wrote an ERROR
row. That answer is sw28's "still checking, ask again": the walk keeps its progress, the page shows the server's words
and asks again by itself. It is not ready yet, not a failure: the page still gets the same 503 and code, but the
registry's and the page request's rows are completed (the code under ended_code), and no row counts a failure.

Real path: the page's UI session, the real registry with the real orchestrator service over a real fabric, and the
app's own audit sinks writing one operation log; history pages are slowed (sw28's stand-in for a cold disk)."""
from __future__ import annotations

import json

from agent_rocko import cli
from agent_rocko.application_services import ApplicationServiceError, build_application_service_registry
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_INITIAL_SCOPES, FIRST_PARTY_UI_TIMEOUT_HEADER, FirstPartyUiHttpAdapter,
    FirstPartyUiSessionAuthority,
)
from agent_rocko.log_failure import failure_of
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_first_party_ui import ORIGIN, _open_session, _request, _service_headers
from .test_routing_status_deadline_sw28 import UNFINISHED, _fresh, _long_history, _slow_pages


def _ui(fabric, log):
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric),
                                                  audit_sink=cli._application_service_audit_sink(log))
    adapter = FirstPartyUiHttpAdapter(registry, FirstPartyUiSessionAuthority(
        FIRST_PARTY_UI_INITIAL_SCOPES, audit_sink=cli._first_party_ui_audit_sink(log)), ORIGIN)
    _response, issued, token = _open_session(adapter)
    count = iter(range(1, 1_000))

    def ask(capsule_id="rocko"):
        headers = _service_headers(token, issued["csrf_token"], f"l5-{next(count)}")
        headers[FIRST_PARTY_UI_TIMEOUT_HEADER] = "1000"
        response = adapter.handle(_request("GET", "/api/ui/v1/orchestrators", headers=headers,
                                           query=f"action=routing&capsule_id={capsule_id}"))
        return response.status, json.loads(response.body)

    return ask


def test_a_routing_check_still_walking_at_start_is_not_ready_not_an_error(tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    log = OperationDebugLog(tmp_path / "l5-logs")
    ask = _ui(fabric, log)
    status, body = ask()
    # The page's contract is unchanged: it waits on this code (conversation-routing-preflight.js) and asks again.
    assert status == 503 and body["error"]["code"] == UNFINISHED, body
    assert body["error"]["message"].startswith("Still checking this agent's history (")
    rows = log.tail(limit=50)
    assert not [row for row in rows if row["level"] in ("ERROR", "CRITICAL")], rows
    assert not [row for row in rows if failure_of(row) is not None], rows
    registry = [row for row in rows if row["event_type"].startswith("capability.invoke.")
                and row["event_type"] != "capability.invoke.started"]
    assert [(row["event_type"], row["outcome"], row["level"]) for row in registry] == [
        ("capability.invoke.completed", "completed", "INFO")]
    assert registry[0]["details"]["ended_code"] == UNFINISHED and registry[0]["details"]["error_code"] is None
    assert registry[0]["details"]["exception"] is None
    page = [row for row in rows if row["event_type"] == "ui.request.completed"]
    assert page and page[-1]["outcome"] == "completed" and page[-1]["level"] == "INFO"
    assert page[-1]["details"]["status"] == 503 and page[-1]["details"]["ended_code"] == UNFINISHED
    # sw28's own progress row (the fabric's log), one per ask: informational.
    waiting = fabric.operation_log.tail(limit=5, event_type="orchestrator.routing.status_unfinished")
    assert len(waiting) == 1 and waiting[0]["level"] == "INFO" and failure_of(waiting[0]) is None


def test_a_real_routing_read_failure_still_counts(tmp_path, monkeypatch):
    fabric, _runtime, _session = _fresh(tmp_path)
    log = OperationDebugLog(tmp_path / "l5-real-logs")

    def broken(**_kwargs):
        raise ApplicationServiceError("orchestrators.read.unavailable", "Routing state is unavailable", status=503)

    monkeypatch.setattr(fabric, "capsule_routing_policy_status", broken)
    status, body = _ui(fabric, log)()
    assert status == 503 and body["error"]["code"] == "orchestrators.read.unavailable"
    rows = log.tail(limit=50)
    failed = [row for row in rows if row["event_type"] == "capability.invoke.failed"]
    assert failed and failed[0]["level"] == "ERROR" and failure_of(failed[0]) is not None
