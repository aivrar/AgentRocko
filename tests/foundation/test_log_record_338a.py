"""Source338a (baby step 6, build 1): AR's own record of a task. Rows only: no choice AR makes changes.

What each test holds: rows carry their task's IDs (B1, B2), a lookup or a renewal that fails quietly leaves a row
(B3, B4), failed writes are counted in one place and never raise more than before (B5), read-only page polls go to
their own log while changes and failures stay (B6), an oversize row keeps its IDs (B9), ID links (B10), and the inputs
to a choice (C): the logins a wait row is about, the failures a mark counted, the order and settings revision a
recovery used, and why a new agent got its route. Real logs on disk (OperationDebugLog) wherever a row is read back.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from agent_rocko import model_call_watch
from agent_rocko import model_route_cooling as cooling
from agent_rocko.operation_debug_log import (
    TASK_ID_KINDS, TASK_ID_QUALIFIERS, OperationDebugLog, current_task_ids, link_ids, task_ids)


def _rows(root):
    path = root / "operations.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _of(root, event_type):
    return [row for row in _rows(root) if row["event_type"] == event_type]


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    """The app's operation log as the parts of AR that hold none of their own reach it (model_call_watch)."""
    root = tmp_path / "log"
    log = OperationDebugLog(root)
    monkeypatch.setattr(model_call_watch, "_log", log)
    return root


# --- B1: a task's IDs on every row written inside its block -----------------------------------------------------------

def test_rows_inside_a_task_block_carry_its_ids_and_a_row_s_own_ids_win(tmp_path):
    log = OperationDebugLog(tmp_path)
    with task_ids(workflow_id="wf", operation_id="op-1", attempt=2, request_id="", unknown_kind="x", lease_id=None):
        log.emit(level="INFO", event_type="t.one", component="test", message="m", correlation={"provider_id": "p"})
        with task_ids(workload_id="edit"):
            log.emit(level="INFO", event_type="t.two", component="test", message="m",
                     correlation={"operation_id": "its-own"})
        assert current_task_ids() == {"workflow_id": "wf", "operation_id": "op-1", "attempt": 2}
    log.emit(level="INFO", event_type="t.three", component="test", message="m")
    one, two, three = _rows(tmp_path)
    assert one["correlation"] == {"provider_id": "p", "workflow_id": "wf", "operation_id": "op-1", "attempt": 2}
    assert two["correlation"] == {"operation_id": "its-own", "workflow_id": "wf", "attempt": 2, "workload_id": "edit"}
    assert three["correlation"] == {} and current_task_ids() == {}, "the block's IDs end with it"


def test_the_id_kinds_are_declared_once():
    assert set(TASK_ID_KINDS) >= {"workflow_id", "operation_id", "request_id", "run_id", "lease_id", "invocation_id",
                                  "job_id", "native_call_id"}
    assert TASK_ID_QUALIFIERS == ("workload_id", "attempt")
    assert not set(TASK_ID_KINDS) & set(TASK_ID_QUALIFIERS)


def test_a_link_row_ties_a_child_id_to_its_parent_and_never_fails_its_caller(tmp_path):
    log = OperationDebugLog(tmp_path)
    link_ids(log, link="workflow_round", component="test", ids={"workflow_id": "wf", "operation_id": "wf-op-r1",
                                                                "free_text": "never"},
             parent={"operation_id": "wf-op"}, child={"operation_id": "wf-op-r1", "round_index": 1})
    row, = _of(tmp_path, "ids.linked")
    assert row["correlation"] == {"workflow_id": "wf", "operation_id": "wf-op-r1"}
    assert row["details"] == {"link": "workflow_round", "parent": {"operation_id": "wf-op"},
                              "child": {"operation_id": "wf-op-r1", "round_index": 1}}
    link_ids(None, link="x", component="test", ids={})
    broken = Mock()
    broken.emit.side_effect = OSError("disk")
    link_ids(broken, link="x", component="test", ids={"workflow_id": "wf"})  # Nothing raised.


# --- B5: failed writes counted in one place ---------------------------------------------------------------------------

def test_a_row_that_cannot_be_written_raises_as_before_and_is_counted_once(tmp_path, monkeypatch):
    from agent_rocko import operation_debug_log as module
    log = OperationDebugLog(tmp_path)
    with pytest.raises(ValueError):
        log.emit(level="NOPE", event_type="t.bad", component="test", message="m")
    with pytest.raises(ValueError):
        log.emit(level="NOPE", event_type="t.bad", component="test", message="m")
    monkeypatch.setattr(module, "WRITE_FAILURE_REPORT_SECONDS", 0.0)
    log.emit(level="INFO", event_type="t.good", component="test", message="m")
    log.emit(level="INFO", event_type="t.good", component="test", message="m")
    report, = _of(tmp_path, "operation_log.write_failures")
    assert report["details"] == {"failures": {"t.bad:ValueError": 2}, "total": 2}
    assert (report["level"], report["outcome"]) == ("WARNING", "failed"), "a failed outcome reaches the incident feed"
    assert [row["event_type"] for row in _rows(tmp_path)] == ["t.good", "operation_log.write_failures", "t.good"]


def test_the_report_waits_a_minute_and_a_report_that_fails_keeps_its_counts(tmp_path, monkeypatch):
    log = OperationDebugLog(tmp_path)
    with pytest.raises(ValueError):
        log.emit(level="NOPE", event_type="t.bad", component="test", message="m")
    log._write_failures_reported_at = time.monotonic()  # Reported a moment ago.
    log.emit(level="INFO", event_type="t.good", component="test", message="m")
    assert not _of(tmp_path, "operation_log.write_failures") and log._write_failures == {"t.bad:ValueError": 1}
    log._write_failures_reported_at = 0.0
    real = log._emit_one

    def failing_report(**fields):
        if fields["event_type"] == "operation_log.write_failures":
            raise OSError("disk full")
        return real(**fields)
    monkeypatch.setattr(log, "_emit_one", failing_report)
    log.emit(level="INFO", event_type="t.good", component="test", message="m")  # The report fails; this row stands.
    assert log._write_failures == {"t.bad:ValueError": 1}, "kept for the next report"


# --- B9: an oversize row keeps its IDs --------------------------------------------------------------------------------

def test_an_oversize_row_loses_its_details_first_and_keeps_its_ids(tmp_path):
    log = OperationDebugLog(tmp_path, max_record_bytes=4096)
    log.emit(level="INFO", event_type="t.big", component="test", message="m",
             correlation={"workflow_id": "wf", "request_id": "recursive/abc"},
             details={f"key{index:03d}": "x" * 200 for index in range(60)})
    row, = _rows(tmp_path)
    assert row["truncated"] is True and row["correlation"] == {"workflow_id": "wf", "request_id": "recursive/abc"}
    assert row["details"]["record_truncated"] is True and row["details"]["detail_keys"][:2] == ["key000", "key001"]
    assert len(row["details"]["detail_keys"]) == 32 and row["details"]["original_bytes"] > 4096


# --- B2: orchestrator rows name the task's IDs in their correlation ---------------------------------------------------

def test_orchestrator_rows_copy_the_declared_ids_from_their_details(tmp_path):
    from agent_rocko.orchestrator_fabric import AGENT_ROCKO_GRAPH_ID, OrchestratorFabric
    log = OperationDebugLog(tmp_path)
    OrchestratorFabric._emit(NS(operation_log=log, instance_id="instance-1"), level="INFO",
                             event_type="orchestrator.test", message="m", outcome="ok",
                             details={"workflow_id": "wf", "operation_id": "op", "workload_id": "edit", "attempt": 1,
                                      "capsule_id": "c", "request_id": "x" * 600, "reason": "words"})
    row, = _rows(tmp_path)
    assert row["correlation"] == {"workflow_id": "wf", "operation_id": "op", "workload_id": "edit", "attempt": 1,
                                  "graph_id": AGENT_ROCKO_GRAPH_ID, "instance_id": "instance-1"}
    assert row["details"]["capsule_id"] == "c", "details stay as they were"


# --- B3: a refused lease renewal leaves a row; what the step may do is unchanged ---------------------------------------

def test_a_refused_lease_renewal_leaves_a_row_and_the_step_s_reach_is_as_before(app_log, monkeypatch):
    from agent_rocko import step_lease
    from agent_rocko.step_lease import LEASE_CLOSE_NS, StepLease
    monkeypatch.setattr(step_lease, "_REFUSALS", {})

    class Broker:
        def renew(self, **values):
            raise RuntimeError("fenced")

        def lease_view(self, lease_id):
            raise KeyError(lease_id)
    now = 1_000 * 10**9
    lease = StepLease(Broker(), lease_id="lease-7", fencing_token=3, owner_instance_id="o",
                      expires_at_ns=now + 120 * 10**9, clock_ns=lambda: now)
    wanted = now + 600 * 10**9
    with task_ids(operation_id="op", workload_id="edit"):
        assert lease.cover(wanted) == now + 120 * 10**9 - LEASE_CLOSE_NS, "as before: what the lease covers"
    row, = _of(app_log, "step_lease.renewal_refused")
    assert row["correlation"] == {"provider_id": None, "lease_id": "lease-7", "operation_id": "op", "workload_id": "edit"}
    assert row["details"] == {"error_type": "RuntimeError", "adopted_broker_end": False, "view_error_type": "KeyError",
                              "short_by_seconds": 540.0, "refusals": 1}
    assert row["outcome"] == "refused" and "fenced" not in json.dumps(row), "never the error's text"


# --- C: which failures counted toward a mark --------------------------------------------------------------------------

@pytest.fixture
def marks(app_log, monkeypatch, tmp_path):
    for name in ("_rows", "_last_failure", "_last_failure_facts", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    cooling.use_path(tmp_path / "route-state.json")
    return app_log


def test_a_repeated_failures_mark_names_both_failures_it_counted(marks, tmp_path):
    error = ModelError("transport_error")
    with task_ids(operation_id="op", workload_id="edit", attempt=1, request_id="recursive/1"):
        cooling.note_call("provider.x", error)
    assert not _of(marks, "model_route.marked"), "one failure marks nothing"
    with task_ids(operation_id="op", workload_id="edit", attempt=2, request_id="recursive/2"):
        cooling.note_call("provider.x", ModelError("provider_unavailable", 503))
    row, = _of(marks, "model_route.marked")
    first, second = row["details"]["counted"]
    assert (first["code"], first["attempt"], first["request_id"]) == ("transport_error", 1, "recursive/1")
    assert (second["code"], second["status"], second["request_id"]) == ("provider_unavailable", 503, "recursive/2")
    assert row["details"]["reason"] == "repeated_failures" and row["correlation"]["request_id"] == "recursive/2"
    saved = json.loads((tmp_path / "route-state.json").read_text())
    assert "counted" not in json.dumps(saved), "the saved mark is unchanged"
    assert not cooling._last_failure_facts, "nothing kept after the mark"


def test_an_out_mark_and_a_rate_limit_name_their_one_failure(marks):
    cooling.note_call("provider.y", ModelError("provider_account_unavailable", 402))
    cooling.note_call("provider.z", ModelError("provider_rate_limited", 429))
    out, limited = _of(marks, "model_route.marked")
    assert [row["code"] for row in out["details"]["counted"]] == ["provider_account_unavailable"]
    assert [(row["code"], row["status"]) for row in limited["details"]["counted"]] == [("provider_rate_limited", 429)]


def test_a_call_that_works_forgets_the_failure_before_it(marks):
    cooling.note_call("provider.x", ModelError("transport_error"))
    cooling.note_call("provider.x", None)
    assert not cooling._last_failure and not cooling._last_failure_facts


class ModelError(Exception):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.code, self.status_code = code, status


# --- C: the order and settings revision a route choice used -----------------------------------------------------------

def test_the_order_s_facts_name_where_it_came_from_and_its_revision(tmp_path, monkeypatch):
    from agent_rocko import backup_order
    from agent_rocko.harness_settings import STATUS_ENV, HarnessSettingsStore, defaults
    monkeypatch.setenv(backup_order.ORDER_ENV, "")
    monkeypatch.delenv(STATUS_ENV, raising=False)
    fabric = NS(workspace_experiments=NS(database_path=tmp_path / "workspaces" / "x.sqlite3"))
    HarnessSettingsStore(tmp_path).save({**defaults(), "backup_order": "free_first"}, expected_revision=0,
                                        command_id="order", actor_id="user")
    facts = {}
    assert backup_order.saved(fabric, facts=facts) == backup_order.saved(fabric) == backup_order.PRESETS["free_first"]
    assert facts == {"backup_order": list(backup_order.PRESETS["free_first"]), "order_from": "settings",
                     "settings_revision": 1}
    monkeypatch.setenv(backup_order.ORDER_ENV, "no_spending")
    monkeypatch.setenv(STATUS_ENV, json.dumps({"revision": 4, "overridden": ["backup_order"]}))
    facts = {}
    backup_order.saved(fabric, facts=facts)
    assert facts == {"backup_order": list(backup_order.PRESETS["no_spending"]), "order_from": "start_override",
                     "settings_revision": 4}
    monkeypatch.delenv(STATUS_ENV)
    facts = {}
    assert backup_order.saved(NS(workspace_experiments=None), facts=facts) == backup_order.PRESETS["no_spending"]
    assert facts == {"backup_order": list(backup_order.PRESETS["no_spending"]), "order_from": "start_value"}


# --- C: why a new agent got its route ---------------------------------------------------------------------------------

def test_a_new_agent_s_route_row_names_the_rule_and_each_login_weighed(monkeypatch):
    from agent_rocko import cli_route_spread as spread
    from .test_cli_route_spread import CLAUDE, CODEX, GROK, RUNTIME, _capsule, _fabric, _routes, _statuses
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    monkeypatch.setenv(spread.SAVE_FOR_LAST_ENV, CLAUDE)
    monkeypatch.setattr(spread, "cooling_left", lambda provider, model=None: 60 if provider == GROK else 0)
    agents = [_capsule("a", "worker", 30)]
    facts = {}
    plain = spread.choose(role="worker", routes=_routes(), statuses=_statuses(), capsules=agents, runtime=RUNTIME,
                          last=frozenset({CLAUDE}))
    assert spread.choose(role="worker", routes=_routes(), statuses=_statuses(), capsules=agents, runtime=RUNTIME,
                         last=frozenset({CLAUDE}), facts=facts) == plain is None, "the same answer"
    assert facts["rule"] == "default_first_in_order" and facts["default_provider"] == CODEX
    assert [(row["provider_id"], row.get("left_out"), row.get("state"), row.get("saved_for_last"))
            for row in facts["weighed"]] == [(GROK, "cooling", None, None), (CODEX, None, "default", False),
                                             (CLAUDE, None, "free", True)]
    fabric = _fabric(agents)
    rows = []
    fabric._emit = lambda **fields: rows.append(fields)
    assert spread.route_for_new_agent(fabric, {"capsule_id": "n", "capsule_kind": "worker"}) is None
    row, = rows
    assert (row["event_type"], row["outcome"], row["details"]["rule"], row["details"]["chosen_route_ref"]) == (
        "orchestrator.route_spread.chosen", "chosen", "default_first_in_order", None)
    assert row["details"]["save_for_last_from"] == "start_value" and row["details"]["capsule_id"] == "n"


# --- B6: read-only page polls go to their own log; changes and failures stay ------------------------------------------

def _service_event(**changes):
    return {"event_type": "capability.invoke.completed", "request_id": "poll-1", "capability_id": "product.state",
            "principal_id": "first-party-ui:s", "operation_id": None, "transport": "http", "remote": False,
            "elapsed_ms": 2, "request_method": "GET", **changes}


def _logs(tmp_path):
    main, reads = OperationDebugLog(tmp_path / "main"), OperationDebugLog(tmp_path / "main" / "reads")
    incidents = []
    main.add_record_sink(incidents.append)  # Where the observability sink (observability.py:1549) is attached.
    return main, reads, incidents


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_a_successful_local_read_goes_to_the_read_log(tmp_path, method):
    from agent_rocko.cli import _combined_application_service_audit_sink
    main, reads, _ = _logs(tmp_path)
    observations = Mock()
    sink = _combined_application_service_audit_sink(main, observations, read_log=reads)
    for phase in ("invoke.started", "invoke.completed", "stream.started", "stream.completed"):
        sink(_service_event(event_type=f"capability.{phase}", request_method=method))
    sink(_service_event(capability_id="models.fleet", request_method=method))  # Not a routine poll: observed too.
    assert not _rows(tmp_path / "main") and len(_rows(tmp_path / "main" / "reads")) == 5
    assert observations.application_service_audit_sink.return_value.call_count == 1, "observability as before"


@pytest.mark.parametrize("changes", [
    {"request_method": "POST"}, {"request_method": "PUT"}, {"request_method": "DELETE"}, {"request_method": None},
    {"event_type": "capability.invoke.failed", "error_code": "storage.failed"},
    {"event_type": "capability.invoke.rejected", "error_code": "policy.denied"},
    {"error_code": "late"}, {"remote": True}, {"operation_id": "op-1"}, {"transport": "internal"},
], ids=["post_send_or_save", "put", "delete", "no_method", "failed", "rejected", "error_code", "remote",
        "operation", "internal"])
def test_a_change_a_failure_or_any_other_request_stays_in_the_main_log(tmp_path, changes):
    from agent_rocko.cli import _combined_application_service_audit_sink
    main, reads, incidents = _logs(tmp_path)
    _combined_application_service_audit_sink(main, Mock(), read_log=reads)(_service_event(**changes))
    assert len(_rows(tmp_path / "main")) == 1 and not _rows(tmp_path / "main" / "reads")
    if changes.get("event_type", "").endswith((".failed", ".rejected")):
        incident, = incidents
        assert incident["event_type"] == changes["event_type"], "a failed request still reaches the incident feed"


def test_without_a_read_log_every_row_stays_where_it_was(tmp_path):
    from agent_rocko.cli import _combined_application_service_audit_sink
    main = OperationDebugLog(tmp_path / "main")
    _combined_application_service_audit_sink(main, Mock())(_service_event())
    assert len(_rows(tmp_path / "main")) == 1


@pytest.mark.parametrize("event,where", [
    ({"event_type": "ui.request.admitted", "outcome": "admitted", "details": {"method": "GET", "path": "/api/v1/x"}},
     "reads"),
    ({"event_type": "ui.request.completed", "outcome": "completed", "details": {"status": 200, "method": "GET",
                                                                                "path": "/api/v1/x"}}, "reads"),
    ({"event_type": "ui.request.completed", "outcome": "failed", "details": {"status": 500, "method": "GET",
                                                                             "path": "/api/v1/x"}}, "main"),
    ({"event_type": "ui.request.completed", "outcome": "completed", "details": {"status": 404, "method": "GET",
                                                                                "path": "/api/v1/x"}}, "main"),
    ({"event_type": "ui.request.completed", "outcome": "disconnected", "details": {"status": 499, "method": "GET"}},
     "main"),
    ({"event_type": "ui.request.admitted", "outcome": "admitted", "details": {"method": "POST", "path": "/api/v1/x"}},
     "main"),
    ({"event_type": "ui.request.completed", "outcome": "completed", "details": {"status": 200, "method": "POST"}},
     "main"),
    ({"event_type": "ui.session.created", "outcome": "created", "details": {}}, "main"),
], ids=["read_admitted", "read_done", "read_failed", "read_not_found", "read_disconnected", "send_admitted",
        "send_done", "session"])
def test_page_request_rows_split_by_the_request_s_method_and_end(tmp_path, event, where):
    from agent_rocko.cli import _first_party_ui_audit_sink
    main, reads, incidents = _logs(tmp_path)
    _first_party_ui_audit_sink(main, reads)({"session_id": "s", "request_id": "r", **event})
    assert len(_rows(tmp_path / "main" / ("reads" if where == "reads" else ""))) == 1
    other = tmp_path / "main" / ("" if where == "reads" else "reads")
    assert not [row for row in _rows(other) if row["event_type"].startswith("ui.")]
    if event["outcome"] == "failed":
        assert [row["event_type"] for row in incidents] == ["ui.request.completed"], "reaches the incident feed"


def test_the_page_s_end_row_names_its_method_and_path_and_its_context_names_the_method():
    import threading
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.first_party_ui import FirstPartyUiAdmission
    principal = ApplicationPrincipal("first-party-ui:s", "http", frozenset(), True, False)
    admission = FirstPartyUiAdmission("s", "r", principal, 1, 0, threading.Event(), False, "GET", "/api/v1/x")
    assert (admission.method, admission.path) == ("GET", "/api/v1/x")
    plain = FirstPartyUiAdmission("s", "r", principal, 1, 0, threading.Event())
    assert (plain.method, plain.path) == ("", ""), "every other maker of an admission is unchanged"
    context = ApplicationServiceContext("r", principal, request_method="GET")
    assert context == ApplicationServiceContext("r", principal), "the method changes no comparison"


# --- B4: a reply over the content limit leaves its row; the error is the one raised before -----------------------------

def test_a_reply_over_the_limit_leaves_a_row_with_sizes_only(tmp_path):
    from agent_rocko.native_cli_provider import MAX_MODEL_CONTENT_CHARS, NativeCliModelAdapter
    log = OperationDebugLog(tmp_path)
    adapter = NS(operation_log=log, route=NS(provider_id="openai.codex-cli"))
    NativeCliModelAdapter._record_too_large(adapter, NS(request_id="recursive/9"),
                                            NS(returncode=0, stdout=b"secret reply"), MAX_MODEL_CONTENT_CHARS + 1)
    row, = _rows(tmp_path)
    assert (row["event_type"], row["level"], row["outcome"]) == ("native_cli.response_error", "ERROR", "failed")
    assert row["correlation"] == {"request_id": "recursive/9", "provider_id": "openai.codex-cli"}
    assert row["details"] == {"code": "response_too_large", "content_chars": MAX_MODEL_CONTENT_CHARS + 1,
                              "limit_chars": MAX_MODEL_CONTENT_CHARS, "returncode": 0, "stdout_bytes": 12}
    assert "secret" not in json.dumps(row)
    NativeCliModelAdapter._record_too_large(NS(operation_log=None), None, None, 1)  # No log: nothing, no error.
