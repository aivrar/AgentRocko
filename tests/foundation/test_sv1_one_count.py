"""sv1 (the auditor's word, 2026-11-21): three rows that counted one failure twice, or a decision as a failure.
K1: a local route's failed call (inference.fleet.invoke.failed) counts once: the watched HTTP call's row first, the
    fleet's row passes it on; with no watched row (a failure before the call) the fleet's row counts and marks the
    error. Never the error's text in the row (its class, a sha256 and a byte length).
K2: a context phase whose error its caller catches and recovers from is not a failure; a phase whose error goes on
    counts once and marks the error.
K3: a reviewer's verdict is a decision: workflow.review.recorded is not counted, the verdict stays in its key."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent_rocko import failure_mark
from agent_rocko import inference_model_fleet as fleet_module
from agent_rocko import model_call_watch
from agent_rocko.log_failure import failure_of
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.operation_debug_log import OperationDebugLog

SECRET = "engine-said-PRIVATE-WORDS-do-not-log"


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def _counted(rows):
    return [(row["event_type"], failure_of(row)["code"]) for row in rows if failure_of(row)]


def _ready_manager(tmp_path, monkeypatch, adapter=None):
    from .test_inference_model_fleet import _composition, _configuration, _manager, _port, _ready_record
    configuration = _configuration(_port())
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(configuration)
    monkeypatch.setattr(manager, "_record_for_route", lambda _route_ref: record)
    monkeypatch.setattr(manager, "status", lambda _instance_id, *, probe_health=True: {
        "published": True, "active_health": True if probe_health else None,
        "request_context_tokens": configuration.request_context_tokens,
        "worker_generation": record["worker_generation"], "configuration_sha256": record["configuration_sha256"]})
    if adapter is not None:
        monkeypatch.setattr(fleet_module, "OpenAICompatibleModelAdapter", adapter)
    return manager, configuration


@pytest.fixture
def failing_engine():
    """A local stand-in engine whose chat completions answer HTTP 500 with words that must never reach a row."""
    servers = []

    def start(port):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                body = json.dumps({"error": {"message": SECRET}}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


# K1 -------------------------------------------------------------------------------------------------------------

def test_k1_a_local_route_s_failed_call_through_the_real_fleet_counts_once_and_keeps_no_text(
        tmp_path, monkeypatch, failing_engine):
    manager, configuration = _ready_manager(tmp_path, monkeypatch)
    failing_engine(configuration.port)
    log = _Log()
    manager.operation_log = log
    monkeypatch.setattr(model_call_watch, "_log", log)
    request = ModelRequest("sv1-k1", (ModelMessage("user", "respond"),), stream=True)
    with pytest.raises(ModelProviderError) as failed:
        manager.infer(configuration.route_ref, request, idempotency_scope="sv1-k1")
    watched = [row for row in log.rows if row["event_type"] == "model_call.watched"]
    fleet, = [row for row in log.rows if row["event_type"] == "inference.fleet.invoke.failed"]
    assert len(watched) == 1 and log.rows.index(watched[0]) < log.rows.index(fleet), "the watch writes first"
    counted = _counted(log.rows)
    assert counted == [("model_call.watched", failed.value.code)], counted
    details = fleet["details"]
    assert details["failure_passed_on"] is True and details["passed_on_code"] == failed.value.code
    assert "error_message" not in details and details["error_type"] == type(failed.value).__name__
    encoded = str(failed.value).encode("utf-8", errors="replace")
    assert details["exception_message_bytes"] == len(encoded) and len(details["exception_message_sha256"]) == 64
    assert SECRET not in json.dumps(log.rows, default=str)
    assert failure_mark.mark_of(failed.value) is not None  # the rows above pass it on


def test_k1_a_failure_before_any_watched_call_counts_on_the_fleet_s_row_and_marks_the_error(tmp_path, monkeypatch):
    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens, **_kwargs):
            pass

        def execute(self, _request, *, cancellation=None, on_stream_event=None):
            raise ModelProviderError("provider_unavailable", SECRET)

    manager, configuration = _ready_manager(tmp_path, monkeypatch, _Adapter)
    log = _Log()
    manager.operation_log = log
    request = ModelRequest("sv1-k1b", (ModelMessage("user", "respond"),), stream=False)
    with pytest.raises(ModelProviderError) as failed:
        manager.infer(configuration.route_ref, request, idempotency_scope="sv1-k1b")
    assert _counted(log.rows) == [("inference.fleet.invoke.failed", "provider_unavailable")]
    assert failure_mark.mark_of(failed.value) == ("provider_unavailable", failure_of(
        [row for row in log.rows if row["event_type"] == "inference.fleet.invoke.failed"][0])["kind"])
    assert SECRET not in json.dumps(log.rows, default=str)


def test_k1_a_fleet_row_that_could_not_be_written_leaves_no_mark(tmp_path, monkeypatch):
    class _Adapter:
        def __init__(self, _route, *, timeout_seconds, context_tokens, **_kwargs):
            pass

        def execute(self, _request, *, cancellation=None, on_stream_event=None):
            raise ModelProviderError("provider_unavailable", "no room")

    class _Broken:
        def emit(self, **_row):
            raise OSError("the log cannot write")

    manager, configuration = _ready_manager(tmp_path, monkeypatch, _Adapter)
    manager.operation_log = _Broken()
    with pytest.raises(ModelProviderError) as failed:
        manager.infer(configuration.route_ref, ModelRequest("sv1-k1c", (ModelMessage("user", "x"),), stream=False),
                      idempotency_scope="sv1-k1c")
    assert failure_mark.mark_of(failed.value) is None


# K2 -------------------------------------------------------------------------------------------------------------

def _rollover_runner(tmp_path, text="x" * 6000, current=False):
    """The rollover fixture's real runner; `current`: a fresh run's own context policy (the fixture keeps v1)."""
    from . import test_mediated_context_rollover as fixtures
    from .test_mediated_tool_execution import _turn_runner as current_turn_runner
    environment = fixtures._environment(tmp_path)
    provider = fixtures._ScriptedProvider(environment.binding.route, [
        ("", (fixtures._call(1),)), ("", (fixtures._call(2),)), ("done", ()),
    ])
    provider.context_tokens = 8192
    registry = fixtures._registry(lambda _context, _args: {"text": text})
    runner, _ = (current_turn_runner if current else fixtures._turn_runner)(environment, provider, registry)
    runner.debug_log = OperationDebugLog(tmp_path / "logs")
    return runner, fixtures._request("sv1-k2")


def _rows(runner):
    return runner.debug_log.tail(limit=1000)


def test_k2_a_catalog_fit_its_caller_recovers_from_is_not_a_failure(tmp_path, monkeypatch):
    """The real runner, small tool results (so a later turn's messages fit and the catalog fit is tried): the
    catalog's own check refuses once with context_budget_exhausted, which _context_messages catches and goes on."""
    runner, request = _rollover_runner(tmp_path, text="small", current=True)
    real_catalog = runner._turn_catalog
    refused = []

    def turn_catalog(*args, **kwargs):
        if "preferred_tool_ids" not in kwargs and not refused:  # the fit check's call, not the turn's own
            refused.append(True)
            raise ModelProviderError("context_budget_exhausted", "the catalog does not fit here")
        return real_catalog(*args, **kwargs)

    monkeypatch.setattr(runner, "_turn_catalog", turn_catalog)
    outcome = runner.run(request)
    assert refused, " ".join(sorted({f'{row["details"]["turn"]}:{row["details"]["phase"]}' for row in _rows(runner)
                                     if row["event_type"] == "harness.model_tools.context.phase"}))
    assert outcome.final_result.content == "done"
    ended = [row for row in _rows(runner) if row["event_type"] == "harness.model_tools.context.phase"
             and row["outcome"] not in ("started", "completed")]
    assert [(row["details"]["phase"], row["outcome"], row["details"].get("ended_code")) for row in ended] == [
        ("catalog_fit", "recovered", "context_budget_exhausted")]
    assert ended[0]["level"] == "INFO" and "failure" not in ended[0]["details"]
    assert _counted(_rows(runner)) == []


def test_k2_a_phase_whose_error_goes_on_counts_once_and_marks_it(tmp_path, monkeypatch):
    runner, request = _rollover_runner(tmp_path)

    def no_budget(*_args, **_kwargs):
        raise ModelProviderError("context_budget_exhausted", "PRIVATE no room at /home/x")

    monkeypatch.setattr(runner, "_context_message_budget", no_budget)
    with pytest.raises(ModelProviderError) as failed:
        runner.run(request)
    rows = _rows(runner)
    counted = _counted(rows)
    assert counted == [("harness.model_tools.context.phase", "context_budget_exhausted")], counted
    assert failure_mark.mark_of(failed.value) == ("context_budget_exhausted", "resource")
    assert "/home/x" not in json.dumps(rows)


def test_k2_an_exact_catalog_fit_its_caller_recovers_from_is_not_a_failure(tmp_path, monkeypatch):
    """The real _context_messages with the exact-first catalog (test_exact_context_headroom's boundary, policy v35):
    the exact fit refuses once with context_budget_exhausted, which its caller catches and goes on."""
    import hashlib
    from agent_rocko.mediated_tool_contracts import _canonical_json
    from .test_exact_context_headroom import OPTIONS, boundary
    runner, _provider, base, messages, _tools = boundary(tmp_path, monkeypatch)
    runner.debug_log = OperationDebugLog(tmp_path / "logs")
    digest = hashlib.sha256(_canonical_json(base.as_dict(), name="base")).hexdigest()
    runner._initialize_context_policy(base.request_id, digest)
    real_catalog, refused = runner._turn_catalog, []

    def turn_catalog(*args, **kwargs):
        if not refused:
            refused.append(True)
            raise ModelProviderError("context_budget_exhausted", "the exact catalog does not fit here")
        return real_catalog(*args, **kwargs)

    monkeypatch.setattr(runner, "_turn_catalog", turn_catalog)
    try:
        runner._context_messages(base, messages, digest, 2, set(), context_version=35, exact_catalog_options=OPTIONS)
    except ModelProviderError:
        pass  # What follows the recovery may refuse on its own; that is not this phase.
    exact = [row for row in _rows(runner) if row["event_type"] == "harness.model_tools.context.phase"
             and row["details"]["phase"] == "exact_catalog_fit" and row["outcome"] != "started"]
    assert refused and [(row["outcome"], row["level"], row["details"].get("ended_code")) for row in exact] == [
        ("recovered", "INFO", "context_budget_exhausted")]
    assert not [row for row in _rows(runner) if failure_of(row) and row["event_type"] ==
                "harness.model_tools.context.phase" and row["details"]["phase"] == "exact_catalog_fit"]


def test_k2_a_phase_whose_error_a_row_further_in_already_counted_passes_it_on(tmp_path, monkeypatch):
    """The real runner's phase writer around work that makes a model call: the call's own row (model_call.watched, by
    the real record_call, as a route writes it at the call's end) is written first, counts and marks the error; the
    phase row then passes it on. No mark is set by hand. (No phase in today's code calls a model; this is the inner
    row the phase writer has to honour when one does, the same way step1g's runner test drives it.)"""
    runner, _request = _rollover_runner(tmp_path)
    monkeypatch.setattr(model_call_watch, "_log", runner.debug_log)
    inner = ModelProviderError("provider_server_error", "the engine failed", status_code=503)

    def work_with_a_model_call():
        model_call_watch.record_call(model_call_watch.CallWatch(model_call_watch.HOSTED_LIMITS),
                                     provider_id="sv1-route", request_id="sv1-k2c", error=inner)
        raise inner

    with pytest.raises(ModelProviderError) as raised:
        runner._context_call("run-k2c", 3, "catalog_fit", work_with_a_model_call)
    assert raised.value is inner
    rows = _rows(runner)
    ended, = [row for row in rows if row["event_type"] == "harness.model_tools.context.phase"
              and row["outcome"] == "failed"]
    assert ended["details"]["failure_passed_on"] is True and "failure" not in ended["details"]
    assert ended["details"]["passed_on_code"] == "provider_server_error"
    assert _counted(rows) == [("model_call.watched", "provider_server_error")]


# L1 (review): projected_catalog_fit, recovered through the fallback from v21 ---------------------------------------

def _projected_refused(tmp_path, monkeypatch, swaps):
    """The real runner, current policy, large tool results (so a later turn archives and the projected catalog is
    checked): projected_catalog_fit refuses once with context_budget_exhausted; `swaps` replaces the work of the
    named fallback phases once (each a function). Returns the runner, the outcome or the error raised, and the
    phases seen."""
    runner, request = _rollover_runner(tmp_path, current=True)
    real_call, seen, done = runner._context_call, [], set()

    def context_call(run_id, turn, name, function, *args, **kwargs):
        seen.append(name)
        if name == "projected_catalog_fit" and name not in done:
            done.add(name)

            def function(*_a, **_k):
                raise ModelProviderError("context_budget_exhausted", "the projected catalog does not fit here")
        elif name in swaps and name not in done:
            done.add(name)
            function = swaps[name]
        return real_call(run_id, turn, name, function, *args, **kwargs)

    monkeypatch.setattr(runner, "_context_call", context_call)
    try:
        return runner, runner.run(request), seen
    except Exception as error:  # noqa: BLE001 - the way out under test
        return runner, error, seen


def _ended(runner, phase):
    return [(row["outcome"], row["level"]) for row in _rows(runner)
            if row["event_type"] == "harness.model_tools.context.phase" and row["details"]["phase"] == phase
            and row["outcome"] != "started"]


def test_l1_a_projected_fit_the_fallback_recovers_is_not_a_failure(tmp_path, monkeypatch):
    runner, outcome, seen = _projected_refused(tmp_path, monkeypatch, {})
    assert "fallback_catalog_fit" in seen, seen
    assert not isinstance(outcome, Exception), repr(outcome)
    assert outcome.final_result.content == "done"
    assert _ended(runner, "projected_catalog_fit") == [("fallback_tried", "INFO")]
    assert _counted(_rows(runner)) == []


def test_l1_below_v21_a_projected_fit_refusal_has_no_fallback_and_counts_on_its_phase(tmp_path, monkeypatch):
    """The rollover fixture's own v1 policy: its caller re-raises (no fallback before v21), so the phase failed and
    counts once."""
    runner, request = _rollover_runner(tmp_path, text="x" * 42000)  # v1, large enough to archive
    real_call, seen = runner._context_call, []

    def context_call(run_id, turn, name, function, *args, **kwargs):
        seen.append(name)
        if name == "projected_catalog_fit":
            def function(*_a, **_k):
                raise ModelProviderError("context_budget_exhausted", "the projected catalog does not fit here")
        return real_call(run_id, turn, name, function, *args, **kwargs)

    monkeypatch.setattr(runner, "_context_call", context_call)
    try:
        outcome = runner.run(request)
    except ModelProviderError:
        outcome = None
    assert outcome is None, (seen, _ended(runner, "projected_catalog_fit"))
    assert _ended(runner, "projected_catalog_fit") == [("failed", "INFO")]
    assert _counted(_rows(runner)) == [("harness.model_tools.context.phase", "context_budget_exhausted")]


def test_l1_a_failing_fallback_catalog_counts_once_on_its_own_phase(tmp_path, monkeypatch):
    def still_too_big(*_a, **_k):
        raise ModelProviderError("context_budget_exhausted", "the fallback catalog does not fit either")

    runner, raised, _seen = _projected_refused(tmp_path, monkeypatch, {"fallback_catalog_fit": still_too_big})
    assert isinstance(raised, ModelProviderError) and raised.code == "context_budget_exhausted"
    assert _ended(runner, "projected_catalog_fit") == [("fallback_tried", "INFO")]
    assert _counted(_rows(runner)) == [("harness.model_tools.context.phase", "context_budget_exhausted")]
    assert failure_mark.mark_of(raised) == ("context_budget_exhausted", "resource")  # the rows out pass it on


def test_l1_no_fallback_projection_re_raises_the_unmarked_refusal_and_the_end_row_counts_it(tmp_path, monkeypatch):
    """create_projection gives no fallback: the same refusal is raised again. Its phase row was "recovered" and set no
    mark, and on a hosted route no runner row writes it, so the row further out counts it: the supervisor's end row
    (a failed step whose error carries no mark counts there; G)."""
    from types import SimpleNamespace
    from agent_rocko import recursive_operation_supervisor as sup
    runner, raised, _seen = _projected_refused(tmp_path, monkeypatch,
                                               {"fallback_projection_build": lambda *_a, **_k: None})
    assert isinstance(raised, ModelProviderError) and raised.code == "context_budget_exhausted"
    assert _ended(runner, "projected_catalog_fit") == [("fallback_tried", "INFO")]
    assert _counted(_rows(runner)) == [] and failure_mark.mark_of(raised) is None
    sup._COUNTED_STEPS.clear()
    reason = "executor_error:context_budget_exhausted"
    sup._keep_counted(("op-l1", 7, "wa", 1, reason), raised, "executor")
    step = SimpleNamespace(workload_id="wa", state="failed", attempt=1, failure_reason=reason, updated_at_ns=1)
    snapshot = SimpleNamespace(workloads=(step,), created_at_ns=7)
    end = sup._terminal_failure("failed", None, snapshot, {}, counted=sup._counted_steps("op-l1", snapshot))
    assert "failure_passed_on" not in end
    assert failure_of({"event_type": "harness.supervisor.terminal", "outcome": "failed", "details": end})
    sup._COUNTED_STEPS.clear()


# K3 -------------------------------------------------------------------------------------------------------------

def test_k3_a_rejected_review_is_a_decision_not_a_counted_failure(tmp_path, monkeypatch):
    from .test_invalid_review_fallback import setup
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = setup(tmp_path, monkeypatch, reject=True, rounds=0)
    emitted, original = [], scenario.fabric._emit

    def emit(**values):
        emitted.append(values)
        return original(**values)

    monkeypatch.setattr(scenario.fabric, "_emit", emit)
    result = scenario.run()
    assert result["status"] == "blocked" and result["reason"] == "repair_budget_exhausted"
    row, = [values for values in emitted if values["event_type"] == "workflow.review.recorded"]
    assert row["outcome"] == "recorded" and row["details"]["verdict"] == "rejected"
    assert failure_of(row) is None
    # The round's own rows still say how it ended (whatever counts there counts as before).
    assert "workflow.review.recorded" not in [event for event, _ in _counted(emitted)]
    _clear(scenario.broker)
