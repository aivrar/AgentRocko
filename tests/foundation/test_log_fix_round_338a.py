"""Source338a fix round (L1-L11): a label or a row may never fail, block or change the thing it describes.

One test or more per fix, each on AR's real code: the CLI error keeps its log pointer inside a task block (L1); a
label that can't be made reads 'unknown' and the choice is the same, with no lookup the old checks skipped (L2); an
oversize row the old code could write is still written (L4); the journal's link rows come after its lock (L5); a
lease the broker keeps refusing leaves one row a minute (L6); a job's end row says its private folder was left (L7);
the model's project name enters the rows only once it is a valid name (L8); every GET route of the page's route table
is either a read or a declared GET that changes state, whose rows stay in the main log (L9); a failed GET's main-log
rows say what was asked (L11); and a thread started inside a task block carries none of its IDs (Codex 8).
The job report's words for an exit code (L3) are in test_killed_job_reads_as_killed.py.
"""
from __future__ import annotations

import json
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from agent_rocko import model_call_watch
from agent_rocko.operation_debug_log import OperationDebugLog, current_task_ids, task_ids


def _rows(root):
    path = root / "operations.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _of(root, event_type):
    return [row for row in _rows(root) if row["event_type"] == event_type]


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    root = tmp_path / "app-log"
    monkeypatch.setattr(model_call_watch, "_log", OperationDebugLog(root))
    return root


# --- L1: a CLI response failure inside a step attempt's task block keeps its log pointer --------------------------------

def test_a_cli_failure_inside_a_task_block_keeps_the_pointer_to_its_row(monkeypatch, tmp_path):
    import agent_rocko.native_cli_provider as native_cli_provider
    from agent_rocko.model_provider import ModelProviderError
    from agent_rocko.native_cli_provider import CodexCliModelAdapter
    from .test_native_cli_diagnostics import _adapter, _read
    from .test_native_cli_provider import _captured, _request
    log = OperationDebugLog(tmp_path / "logs")
    adapter = _adapter(CodexCliModelAdapter, tmp_path, log)
    raw = b'{"type":"turn.failed","error":{"code":"overloaded_error","status":503}}\n'
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", lambda *a, **k: _captured(raw))
    with task_ids(workflow_id="wf", operation_id="wf-op-r0", workload_id="edit", attempt=1, lease_id="lease-1"):
        with pytest.raises(ModelProviderError) as caught:
            adapter.execute(_request())
    record, = _read(log, {"request_id": "native-request-1"})
    assert record["correlation"]["workflow_id"] == "wf", "the row carries its task's IDs"
    assert f"diagnostic log {record['event_id']}" in str(caught.value)
    assert "lookup logs.read correlation request_id=native-request-1" in str(caught.value)


# --- L2: a label that can't be made reads 'unknown'; the decision is the same; no lookup the old checks skipped -------

def test_a_recovery_label_that_fails_reads_unknown_and_the_decision_is_the_same(tmp_path, monkeypatch):
    """The real recovery of test_killed_job_reads_as_killed's order test. Every reason label's own cooling read
    raises; every host lookup is noted with who asked for it."""
    from collections import OrderedDict
    from agent_rocko import backup_order, endpoint_model_pool
    from agent_rocko import model_route_cooling as cooling
    from agent_rocko import workflow_failure_recovery as recovery
    from agent_rocko.harness_settings import STATUS_ENV
    from .test_backup_order import Log, _pool
    for name in ("_rows", "_last_failure", "_last_failure_facts", "_ceilings"):
        monkeypatch.setattr(cooling, name, {}, raising=False)
    monkeypatch.setattr(cooling, "_unsaved", [], raising=False)
    monkeypatch.setattr(backup_order, "_open", {}, raising=False)
    monkeypatch.setattr(backup_order, "_waited", OrderedDict(), raising=False)
    cooling.use_path(tmp_path / "route-state.json")
    log = Log()
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setenv(backup_order.ORDER_ENV, "")
    monkeypatch.delenv(STATUS_ENV, raising=False)
    real_left, real_host, hosts = recovery.cooling_left, endpoint_model_pool.route_host, []

    def left(*args):
        if sys._getframe(1).f_code.co_name == "why_left_out":
            raise RuntimeError("a label's own read")
        return real_left(*args)

    def host(resolver, ref):
        hosts.append((sys._getframe(1).f_code.co_name, ref))
        return real_host(resolver, ref)
    monkeypatch.setattr(recovery, "cooling_left", left)
    monkeypatch.setattr(endpoint_model_pool, "route_host", host)
    result, _ = _pool(tmp_path, "strongest_first", held_cli=1200)
    decision, = result["rounds"][1]["recovery"]["decisions"]
    assert (decision["action"], decision["to_route_ref"]) == ("fallback", "endpoint:paid"), "as before"
    round_row, = [row for row in log.rows if row["event_type"] == "workflow.recovery.round"]
    step, = round_row["details"]["steps"]
    passed = {row["route_ref"]: row["reason"] for row in step["passed_over"]}
    assert passed["model-route:cli/held"] == "unknown", "the label failed; the login was still passed over"
    labelled = {ref for name, ref in hosts if name == "why_left_out"}
    assert labelled and not labelled & {ref for ref, reason in passed.items() if reason in ("tried", "provider_held")}


def test_the_round_s_order_label_that_fails_reads_unknown_and_the_order_is_the_same(monkeypatch):
    from agent_rocko import backup_order
    from agent_rocko.harness_settings import STATUS_ENV
    monkeypatch.setenv(backup_order.ORDER_ENV, "no_spending")
    monkeypatch.delenv(STATUS_ENV, raising=False)
    fabric = NS(workspace_experiments=None)

    class Refusing(dict):
        def update(self, *args, **values):
            raise RuntimeError("label")

    class Closed(Refusing):
        def __setitem__(self, key, value):
            raise RuntimeError("label")
    refusing, closed = Refusing(), Closed()
    assert backup_order.saved(fabric, facts=refusing) == backup_order.saved(fabric) == backup_order.PRESETS["no_spending"]
    assert refusing == {"backup_order": "unknown"}
    assert backup_order.saved(fabric, facts=closed) == backup_order.PRESETS["no_spending"] and closed == {}


def test_a_new_agent_s_route_reads_each_login_s_cooling_once(monkeypatch):
    from agent_rocko import cli_route_spread as spread
    from .test_cli_route_spread import CLAUDE, CODEX, GROK, RUNTIME, _capsule, _routes, _statuses
    monkeypatch.delenv(spread.SPREAD_ENV, raising=False)
    read = []
    monkeypatch.setattr(spread, "cooling_left",
                        lambda provider, model=None: read.append(provider) or (60 if provider == GROK else 0))
    agents = [_capsule("a", "worker", 30)]
    plain = spread.choose(role="worker", routes=_routes(), statuses=_statuses(), capsules=agents, runtime=RUNTIME)
    once, read[:] = list(read), []
    facts = {}
    assert spread.choose(role="worker", routes=_routes(), statuses=_statuses(), capsules=agents, runtime=RUNTIME,
                         facts=facts) == plain, "the same answer"
    assert sorted(read) == sorted(once) == sorted({GROK, CODEX, CLAUDE}), "one read for each login, labels or not"
    assert [(row["provider_id"], row.get("left_out")) for row in facts["weighed"]][0] == (GROK, "cooling")


# --- L4: an oversize row the old code could write is still written ------------------------------------------------------

def test_a_row_with_long_detail_keys_is_still_written_with_its_keys_cut_short(tmp_path):
    log = OperationDebugLog(tmp_path)  # The default limit: 64 KiB a row; a key may be 4,096 characters.
    log.emit(level="INFO", event_type="t.keys", component="test", message="m", correlation={"workflow_id": "wf"},
             details={f"{index:02d}" + "k" * 3000: "v" for index in range(40)})
    row, = _rows(tmp_path)
    assert row["truncated"] is True and row["correlation"] == {"workflow_id": "wf"}
    keys = row["details"]["detail_keys"]
    assert len(keys) == 32 and all(len(key) == 64 for key in keys) and keys[0].startswith("00k")


def test_a_row_whose_task_ids_inflate_the_old_minimum_is_still_written(tmp_path):
    """The old minimum record names the row's ID keys. Inside a task block a row has more of them; at a limit the
    old record of the same row (no block) just fit, the row is still written, its keys then unnamed."""
    probe = OperationDebugLog(tmp_path / "probe", max_record_bytes=4096)
    big = {"blob": "x" * 9000}
    probe.emit(level="INFO", event_type="t.min", component="test", message="m", correlation={"request_id": "r"},
               details=big)
    old_minimum = len(json.dumps({**_rows(tmp_path / "probe")[0], "correlation": {
        "record_truncated": True, "keys": ["request_id"]}, "details": {
        key: value for key, value in _rows(tmp_path / "probe")[0]["details"].items() if key != "detail_keys"}},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    log = OperationDebugLog(tmp_path / "log", max_record_bytes=old_minimum + 40)
    ids = {kind: "i" * 400 for kind in ("workflow_id", "operation_id", "run_id", "lease_id", "invocation_id",
                                        "job_id", "approval_id", "native_call_id")}
    with task_ids(**ids, workload_id="w" * 400, attempt=12):
        log.emit(level="INFO", event_type="t.min", component="test", message="m", correlation={"request_id": "r"},
                 details=big)
    row, = _rows(tmp_path / "log")
    assert row["truncated"] is True and row["correlation"] == {"record_truncated": True, "keys": []}
    assert set(row["details"]) == {"record_truncated", "original_bytes", "sanitized_sha256"}


# --- L5: the journal's link rows are written once its lock is released --------------------------------------------------

def test_the_journal_s_link_rows_are_written_outside_its_lock(tmp_path, monkeypatch):
    from .test_orchestration_workflow_journal import create
    from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
    from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
    from agent_rocko.harness_event_store import HarnessEventStore
    from agent_rocko.orchestration_workflow_journal import WorkflowJournal
    session = SessionIdentity(schema_version=SESSION_IDENTITY_SCHEMA_VERSION, service_id="agent_rocko",
                              build_id="build-test", instance_id="instance-test", session_id="session-test")
    journal = WorkflowJournal(HarnessEventStore(tmp_path / "events"), ImmutableHarnessArtifactStore(tmp_path / "a"),
                              session=session, workflow_id="workflow-test")
    held, real = [], journal._mutation

    @contextmanager
    def watched():
        with real():
            held.append(True)
            try:
                yield
            finally:
                held.pop()
    journal._mutation = watched
    seen = []
    monkeypatch.setattr(model_call_watch, "_log", NS(emit=lambda **row: seen.append(
        (row["details"]["link"], bool(held)))))
    create(journal)
    journal.prepare_round(0, ["work"], {"note": "context"}, created_at_ns=11)
    assert seen == [("workflow", False), ("workflow_round", False)]


# --- L6: a lease the broker keeps refusing leaves at most one row a minute ----------------------------------------------

def test_a_lease_refused_again_and_again_leaves_one_row_a_minute_counting_its_refusals(app_log, monkeypatch):
    from agent_rocko import step_lease
    from agent_rocko.step_lease import StepLease
    monkeypatch.setattr(step_lease, "_REFUSALS", {})

    class Broker:
        def renew(self, **values):
            raise RuntimeError("fenced")

        def lease_view(self, lease_id):
            raise KeyError(lease_id)
    now = 1_000 * 10**9
    lease = StepLease(Broker(), lease_id="lease-9", fencing_token=3, owner_instance_id="o",
                      expires_at_ns=now + 120 * 10**9, clock_ns=lambda: now)
    reach = [lease.cover(now + seconds * 10**9) for seconds in (600, 700, 800)]
    assert reach == [now + 60 * 10**9] * 3, "each refused cover reaches as before"
    first, = _of(app_log, "step_lease.renewal_refused")
    assert first["details"]["refusals"] == 1, "the first refusal is written at once"
    monkeypatch.setattr(step_lease, "REFUSAL_ROW_SECONDS", 0.0)  # The minute has passed.
    lease.cover(now + 900 * 10**9)
    assert [row["details"]["refusals"] for row in _of(app_log, "step_lease.renewal_refused")] == [1, 3], \
        "the next row stands for itself and the two folded since the last"


# --- L7: a job's end row says its private folder was left -------------------------------------------------------------

@pytest.mark.parametrize("left", [True, False])
def test_a_job_s_end_row_says_whether_its_private_folder_was_left(tmp_path, app_log, left):
    from agent_rocko import cli_job_fabric as fab
    area, job = tmp_path / "area", tmp_path / "job"
    area.mkdir()
    job.mkdir()
    if left:
        (job / "home").mkdir()
    run = {"run": 1, "provider": "codex", "ok": False, "code": "cli_exit_error", "job_root": str(job),
           "marker": str(area / "run-1.marker"), "request_id": "r-1", "workflow": "wf", "operation": "edit"}
    claim = Mock()
    fab._end_run(area, {"copy": None, "runs": [run]}, run, claim)
    row, = _of(app_log, "cli_job.run.ended")
    assert row["details"].get("private_folder_left") is (True if left else None)
    assert json.loads((area / "state.json").read_text())["runs"][0].get("private_folder_left") is (
        True if left else None), "the record as before"


# --- L8: the model's project name enters the rows only once it is a valid name -----------------------------------------

@pytest.mark.parametrize("project,kept", [("vme-proof", True), ("Bad Name", False), ("x" * 49, False),
                                         ("-lead", False), ("wf\nforged", False), (7, False), (None, False)])
def test_the_project_name_enters_the_task_ids_only_when_valid(monkeypatch, project, kept):
    from agent_rocko import start_change
    seen = []
    monkeypatch.setattr(start_change, "_handle", lambda context, arguments: seen.append(current_task_ids()) or {})
    start_change.handle(NS(operation_id="op", invocation_id="call-1"), {"project": project})
    ids, = seen
    assert ids.get("workflow_id") == (project if kept else None)
    assert (ids["operation_id"], ids["invocation_id"]) == ("op", "call-1")


# --- L9: every GET route of the page's route table only reads, or is declared ---------------------------------------------

def _get_routes():
    from agent_rocko.application_services import build_application_service_registry
    registry = build_application_service_registry(())  # The full static table the page transport resolves against.
    routes = {}
    for registration in registry._registrations.values():
        for route in registration.definition.routes:
            if route.method in ("GET", "HEAD"):
                routes.setdefault(registration.definition.capability_id, set()).add(route.path)
    return registry, routes


def test_every_get_route_is_a_read_or_a_declared_get_that_changes_state():
    from agent_rocko.cli import GET_CHANGES_STATE, GET_ONLY_READS
    from agent_rocko.first_party_ui import FIRST_PARTY_UI_SESSION_PATH
    registry, routes = _get_routes()
    declared = set(GET_CHANGES_STATE) - {"ui.session"}
    assert not GET_ONLY_READS & set(GET_CHANGES_STATE), "each GET in one list only"
    assert set(routes) == GET_ONLY_READS | declared, "a new GET route is placed in one of the lists by hand"
    for capability_id in declared:
        path, why = GET_CHANGES_STATE[capability_id]
        assert path in routes[capability_id] and why
        assert registry.resolve_route("GET", path).capability_id == capability_id
    assert GET_CHANGES_STATE["ui.session"][0] == FIRST_PARTY_UI_SESSION_PATH, "the page's own GET, outside the table"


@pytest.mark.parametrize("capability_id", ["implementation.read", "history.read", "components.read"])
def test_the_rows_of_a_get_that_changes_state_stay_in_the_main_log(tmp_path, capability_id):
    from agent_rocko.cli import GET_CHANGES_STATE, _combined_application_service_audit_sink, _first_party_ui_audit_sink
    main, reads = OperationDebugLog(tmp_path / "main"), OperationDebugLog(tmp_path / "main" / "reads")
    path = GET_CHANGES_STATE[capability_id][0]
    _combined_application_service_audit_sink(main, Mock(), read_log=reads)(
        {"event_type": "capability.invoke.completed", "request_id": "g-1", "capability_id": capability_id,
         "principal_id": "first-party-ui:s", "operation_id": None, "transport": "http", "remote": False,
         "elapsed_ms": 2, "request_method": "GET"})
    page = _first_party_ui_audit_sink(main, reads)
    page({"event_type": "ui.request.admitted", "session_id": "s", "request_id": "g-1", "outcome": "admitted",
          "details": {"method": "GET", "path": path, "request_bytes": 0}})
    page({"event_type": "ui.request.completed", "session_id": "s", "request_id": "g-1", "outcome": "completed",
          "details": {"status": 200, "request_bytes": 0, "method": "GET", "path": path}})
    assert [row["event_type"] for row in _rows(tmp_path / "main")] == [
        "capability.invoke.completed", "ui.request.admitted", "ui.request.completed"]
    assert not _rows(tmp_path / "main" / "reads")


# --- L11: a failed GET's start is in the read log; the main log alone says what was asked ------------------------------

def test_a_failed_get_s_main_log_rows_say_what_was_asked(tmp_path):
    """The real pair of sinks; the service rows come from AR's real registry invoking a read that fails, the page
    rows in the shapes the page transport writes (first_party_ui.py, ui.request.admitted and ui.request.completed)."""
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceBinding, ApplicationServiceContext, build_application_service_registry)
    from agent_rocko.cli import _combined_application_service_audit_sink, _first_party_ui_audit_sink
    from .test_mediated_application_services import _status
    main, reads = OperationDebugLog(tmp_path / "main"), OperationDebugLog(tmp_path / "main" / "reads")
    service, page = _combined_application_service_audit_sink(main, Mock(), read_log=reads), \
        _first_party_ui_audit_sink(main, reads)

    def broken(context, payload):
        raise OSError("the settings file could not be read")
    registry = build_application_service_registry(
        (ApplicationServiceBinding("settings.read", broken, lambda: _status("settings.read")),), audit_sink=service)
    principal = ApplicationPrincipal("first-party-ui:s", "http", tuple(registry.definition("settings.read")
                                                                      .required_scopes), True, False)
    page({"event_type": "ui.request.admitted", "session_id": "s", "request_id": "get-1", "outcome": "admitted",
          "details": {"method": "GET", "path": "/api/v1/settings", "request_bytes": 0}})
    result = registry.invoke("settings.read", ApplicationServiceContext("get-1", principal, request_method="GET"), {})
    assert not result.ok
    page({"event_type": "ui.request.completed", "session_id": "s", "request_id": "get-1", "outcome": "failed",
          "details": {"status": 500, "request_bytes": 0, "method": "GET", "path": "/api/v1/settings"}})
    assert [row["event_type"] for row in _rows(tmp_path / "main" / "reads")] == [
        "ui.request.admitted", "capability.invoke.started"], "the start of a read is a read"
    failed, ended = _rows(tmp_path / "main")
    assert (failed["event_type"], failed["correlation"]["capability_id"], failed["correlation"]["request_id"]) == (
        "capability.invoke.failed", "settings.read", "get-1")
    assert (ended["event_type"], ended["outcome"], ended["correlation"]["request_id"]) == (
        "ui.request.completed", "failed", "get-1")
    assert (ended["details"]["method"], ended["details"]["path"], ended["details"]["status"]) == (
        "GET", "/api/v1/settings", 500), "what was asked, from the main log alone"


# --- Codex 8: a thread started inside a task block carries none of its IDs --------------------------------------------

def test_a_thread_started_inside_a_task_block_carries_none_of_its_ids():
    seen = []
    with task_ids(workflow_id="wf", operation_id="op", workload_id="edit"):
        thread = threading.Thread(target=lambda: seen.append(current_task_ids()))
        thread.start()
        thread.join()
        assert current_task_ids()["workflow_id"] == "wf"
    assert seen == [{}], "a thread begins with an empty context on this Python"
    assert getattr(sys.flags, "thread_inherit_context", 0) == 0, sys.version
