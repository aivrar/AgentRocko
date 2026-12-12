"""STEP1-D: one counted failure per failed thing (D1), one row per start seeding (D2), a handler error's kind from its
class (D3), true words on the capability's refusal row (D4), the ready line and the summary in the logs answer (D5),
and one shared rule for a person's or caller's cancel on the CLI job's and the supervisor's end rows (D6); with the
fix round (F1-F16)."""
from __future__ import annotations

import json
import sys
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import chat_approval_answer, cli, log_application_services, log_detail, log_failure
from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
                                              ApplicationServiceDefinition, ApplicationServiceError,
                                              ApplicationServiceRegistry)
from agent_rocko.chat_native_turn import first_page
from agent_rocko.chat_tool_server import ChatToolServer
from agent_rocko.cli_job_runner import AR_TOOL_PREFIX, CLI_TOOL_ERROR, _Steps
from agent_rocko.job_tool_server import NO_ROW, EndedCalls, call_key, ended_entry
from agent_rocko.log_failure import (NOT_COMPLETE_WORDS, class_kind, failure_line, failure_of, failure_summary,
                                     passed_on_fields)
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolTurnRunner, MediatedModelToolWorkload, logged_failure
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_execution import _service_failure
from agent_rocko.model_cancellation import ended_by_person_or_ar
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.orchestration_workflow import _cancel_cause
from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor, _end_cause, _terminal_failure
from agent_rocko.start_change import START_CHANGE_DISCOVERY
from .test_chat_own_tools_5a import _fabric, _request, _turn, claude  # noqa: F401
from .test_job_stop_keeps_work import POSIX, project_area  # noqa: F401
from .test_job_vouched_limit import SANDBOX
from .test_log_failures_lf1 import _Context as _LfContext, _clock as _lf_clock, _emit as _lf_emit, _read as _lf_read
from .test_log_failures_lf1 import made, world  # noqa: F401
from .test_mediated_application_services import _status
from .test_mediated_tool_execution import _environment, _ScriptedProvider
from .test_recursive_operation_supervisor import _authority, _clock, _work
from .test_start_change import _chat_binding


class _Log(OperationDebugLog):
    """The app's operation log (the real class, so the real composition takes it), keeping each row in memory as the
    writers give it, to read back."""

    def __init__(self, root):
        super().__init__(root)
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)

    def counted(self):
        return [row for row in self.rows if failure_of(row) is not None]

    def kind(self, event_type):
        return [row for row in self.rows if row["event_type"] == event_type]


# D1: the marker ----------------------------------------------------------------------------------------------------
def test_a_row_with_the_marker_is_not_counted_and_without_it_the_same_row_counts():
    row = {"event_type": "chat_tools.call", "outcome": "failed", "level": "INFO",
           "details": {"tool_id": "application.logs.read", "outcome": "failed", "code": "logs.invalid_request"}}
    assert failure_of(row)["code"] == "logs.invalid_request"
    row["details"].update(passed_on_fields("logs.invalid_request"))
    assert failure_of(row) is None and log_failure.is_failure(row) is False
    assert row["details"]["passed_on_kind"] == "input", "the code and kind stay as plain details: never Unknown"
    row["details"]["failure_passed_on"] = "true"
    assert failure_of(row) is not None, "only the boolean True is the marker"


def test_passed_on_fields_reads_the_kind_from_the_code_and_never_says_nothing():
    assert passed_on_fields("approval_declined") == {"failure_passed_on": True, "passed_on_code": "approval_declined",
                                                     "passed_on_kind": "cancelled"}
    assert passed_on_fields(None) == {"failure_passed_on": True, "passed_on_code": "unstated",
                                      "passed_on_kind": "unknown"}
    assert passed_on_fields("handler_failed", kind="internal")["passed_on_kind"] == "internal", "F10: the given kind"


def _registry(log, calls):
    """A chat catalog over a real application-service registry whose audit goes to the log as the app's sink writes."""
    services = ApplicationServiceRegistry(audit_sink=cli._application_service_audit_sink(log))
    services.declare(ApplicationServiceDefinition("workspaces.read", "Test workspaces.read.",
                                                  required_scopes=("fixture:read",)))

    def handler(context, payload):
        calls.append(dict(payload))
        if payload.get("action") == "refuse":
            raise ApplicationServiceError("fixture.invalid_request", "the fixture refuses this", status=400)
        if payload.get("action") == "break":
            raise ApplicationServiceError("fixture.broken", "the fixture broke", status=503)
        return {"done": True}
    services.bind("workspaces.read", handler, lambda: _status("workspaces.read"))
    services.freeze()
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko", recursive_coordination=False,
                                               discovery_version=START_CHANGE_DISCOVERY)
    return default_mediated_tool_registry(application_tool_catalog=catalog, include_model_discovery=True,
                                          discovery_version=START_CHANGE_DISCOVERY)


def _composition(tmp_path, log, calls, *, debug_log=True, responses=()):
    """The chat's composition, as the fabric composes it: the executor gets the app's log (orchestrator_fabric passes
    debug_log=self.operation_log), here the test's."""
    environment = replace(_environment(tmp_path), binding=_chat_binding())
    return compose_mediated_harness_operation(
        _scripted(environment.binding.route, responses), environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload("operation-tool-1", "tool-workload-1", 1, environment.lease_id,
                                  environment.fencing_token),
        workspace_root=environment.root, registry=_registry(log, calls), recent_tool_ids=lambda: (),
        debug_log=log if debug_log else None)


def _scripted(route, responses):
    provider = _ScriptedProvider(route, list(responses))
    provider.context_tokens = 16384
    return provider


def _chain(tmp_path, *, debug_log=True, **more):
    """The real chain of one chat tool call: the chat tool server, the mediated executor, the application service."""
    log, calls = _Log(tmp_path / "logs"), []
    composition = _composition(tmp_path, log, calls, debug_log=debug_log)
    runner = composition.runner
    server = ChatToolServer(
        tmp_path / "s.sock", capsule_id="rocko", request_id="turn-1d", executor=composition.executor,
        routing_binding=runner.routing_binding, workload=runner.workload, page=first_page(runner, _request())[:2],
        catalog=runner.catalog,
        record=lambda kind, row: log.emit(level="INFO", event_type=kind, component="orchestrator.chat",
                                          message="An AR tool call from Rocko's turn on its CLI's own tools.",
                                          correlation={}, details=row, outcome=row.get("outcome")), **more)
    reply, _ = server.call("tool_schema", {"tool_id": "application.workspaces.read"})  # On the page, or added now.
    assert reply["isError"] is False
    name = next(n for n in server._bindings if n.endswith("workspaces_read"))
    return log, calls, server, name


def test_a_real_refused_call_through_the_real_chain_counts_once_and_every_row_reads_its_kind(tmp_path):
    log, calls, server, name = _chain(tmp_path)
    before = len(log.rows)
    arguments = {"payload": {"action": "refuse"}}
    reply, _ = server.call(name, arguments)
    assert reply["isError"] is True and calls == [{"action": "refuse"}]
    rows = log.rows[before:]
    assert {row["event_type"] for row in rows} >= {"capability.invoke.rejected", "harness.tool.failed",
                                                   "chat_tools.call"}
    counted = [row for row in rows if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["harness.tool.failed"], "ONE counted failure"
    assert failure_of(counted[0]) == {"kind": "input", "code": "fixture.invalid_request",
                                      "words": "A tool's service refused or could not do the call",
                                      "facts": {"http_status": 400}}
    chat_row = log.kind("chat_tools.call")[-1]["details"]
    assert chat_row["failure_passed_on"] is True and chat_row["passed_on_code"] == "fixture.invalid_request"
    assert chat_row["passed_on_kind"] == "input"
    service_row = [row for row in rows if row["event_type"] == "capability.invoke.rejected"][-1]
    assert service_row["details"]["failure_passed_on"] is True
    assert service_row["details"]["passed_on_code"] == "fixture.invalid_request"
    assert service_row["message"] == "An application service refused the request (fixture.invalid_request)."
    assert "the fixture refuses this" not in json.dumps(service_row, default=str)
    assert server.ended.take(call_key(name, arguments)) == {
        "word": "failed", "counted": True, "quiet": False, "code": "fixture.invalid_request", "kind": "input"}


def test_a_service_s_5xx_reads_internal_on_every_row_never_unknown(tmp_path):
    """F10: the passed-on rows carry the counted row's kind (the executor's status rule), not one read from the code."""
    log, _, server, name = _chain(tmp_path)
    before = len(log.rows)
    server.call(name, {"payload": {"action": "break"}})
    rows = log.rows[before:]
    counted = [row for row in rows if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["harness.tool.failed"]
    assert failure_of(counted[0])["kind"] == "internal"
    for event in ("capability.invoke.failed", "chat_tools.call"):
        details = [row for row in rows if row["event_type"] == event][-1]["details"]
        assert (details["passed_on_code"], details["passed_on_kind"]) == ("fixture.broken", "internal"), event


def test_without_the_executor_s_log_the_chat_row_counts_itself_with_the_same_code_and_kind(tmp_path):
    """F15: no executor log, no inner row: nothing to pass on to."""
    log, _, server, name = _chain(tmp_path, debug_log=False)
    before = len(log.rows)
    server.call(name, {"payload": {"action": "refuse"}})
    counted = [row for row in log.rows[before:] if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["chat_tools.call"]
    assert (failure_of(counted[0])["code"], failure_of(counted[0])["kind"]) == ("fixture.invalid_request", "input")


def test_a_stopped_call_and_one_over_the_limit_each_get_their_row(tmp_path):
    """F3: a Stop's row is no failure and its entry is quiet; F9: AR's own call limit is counted on the server's row."""
    stop = threading.Event()
    log, _, server, name = _chain(tmp_path, cancellation=stop)
    stop.set()
    server.call(name, {"payload": {"action": "ok"}})
    stopped = log.kind("chat_tools.call")[-1]
    assert stopped["details"]["outcome"] == "stopped" and failure_of(stopped) is None
    assert server.ended.take(call_key(name, {"payload": {"action": "ok"}})) == {
        "word": "stopped", "counted": False, "quiet": True}
    log, _, server, name = _chain(tmp_path / "limit")
    server.max_calls = server.counts["calls"]
    server.call(name, {"payload": {"action": "ok"}})
    over = log.kind("chat_tools.call")[-1]
    assert (failure_of(over)["kind"], failure_of(over)["code"]) == ("resource", "over_limit")
    entry = server.ended.take(call_key(name, {"payload": {"action": "ok"}}))
    assert entry["counted"] is True and (entry["code"], entry["kind"]) == ("over_limit", "resource")


def test_an_unknown_tool_leaves_its_own_entry_so_nothing_shifts(tmp_path):
    _, _, server, _ = _chain(tmp_path)
    answers = server._handle(json.dumps({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                         "params": {"name": "no_such_tool", "arguments": {"a": 1}}}).encode())
    assert answers[0]["error"]["code"] == -32602
    assert server.ended.take(call_key("no_such_tool", {"a": 1})) == NO_ROW


def test_a_call_ar_cannot_confirm_counts_once_and_an_unnamed_word_makes_the_cli_row_count(tmp_path, monkeypatch):
    """K1: not_confirmed (MediatedToolIndeterminate) is counted on its own row, the CLI's row passes it on; a word
    outside QUIET_WORDS (one added later) is no quiet end: the CLI's failed row counts."""
    from agent_rocko.mediated_tool_contracts import MediatedToolIndeterminate
    log, _, server, name = _chain(tmp_path)

    def unknown(*args, **more):
        raise MediatedToolIndeterminate("no safe terminal observation")
    monkeypatch.setattr(server.executor, "execute", unknown)
    arguments = {"payload": {"action": "ok"}}
    before = len(log.rows)
    reply, _ = server.call(name, arguments)
    assert reply["isError"] is True
    written = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "_write", lambda event, words, details, outcome, *rest: written.append(
        {"event_type": event, "details": details, "outcome": outcome, "level": "INFO"}))
    steps = _Steps()
    steps.ended = server.ended
    steps.tool_row("t1", AR_TOOL_PREFIX + name, failed=True, step=call_key(name, arguments), is_error=True)
    counted = [row for row in log.rows[before:] + written if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["chat_tools.call"], "exactly once"
    assert (failure_of(counted[0])["kind"], failure_of(counted[0])["code"]) == ("internal", "not_confirmed")
    assert written[0]["details"]["passed_on_code"] == "not_confirmed"
    steps.ended.add("k", ended_entry("chat_tools.call", {"outcome": "invented_later"}))
    steps.tool_row("t2", AR_TOOL_PREFIX + "app_x", failed=True, step="k", is_error=True)
    assert written[1]["outcome"] == "failed" and failure_of(written[1]) is not None


def test_the_entry_rules_read_the_row_as_the_log_keeps_it():
    assert ended_entry("chat_tools.call", {"tool_id": "x", "outcome": "succeeded"}) == {
        "word": "succeeded", "counted": False, "quiet": False}
    assert ended_entry("chat_tools.call", {"outcome": "declined", "code": "approval_declined"}) == {
        "word": "declined", "counted": False, "quiet": True}
    assert ended_entry("chat_tools.call", {"outcome": "needs_card"})["quiet"] is True
    assert ended_entry("job_tools.image", {"outcome": "failed", "error": "OSError"})["counted"] is True
    assert ended_entry("job_tools.image", {"outcome": "made", "bytes": 4}) == {
        "word": "made", "counted": False, "quiet": False}


def test_ended_calls_pair_by_key_oldest_first_and_bounded():
    ended = EndedCalls()
    for index in range(EndedCalls.LIMIT + 5):
        ended.add("a", {"word": f"w{index}"})
    ended.add("b", {"word": "only"})
    ended.add(None, {"word": "x"})
    assert ended.take("b") == {"word": "only"} and ended.take("b") is None
    assert ended.take("a") == {"word": "w6"}, "the oldest kept entry (bounded to LIMIT)"


def test_the_pairing_key_is_the_worker_s_own_step_digest():
    from agent_rocko.claude_sdk_worker import _digest
    assert call_key("tool_x", {"payload": {"a": 1}}) == _digest("mcp__ar__tool_x", {"payload": {"a": 1}})
    assert call_key(None, {}) is None


# The real server and runner path: a stand-in Claude that calls AR's server through the bridge, its tool_done lines
# carrying the step digest the real worker writes (claude_sdk_worker: _digest(block.name, block.input)).
PAIRING_CLAUDE = r'''#!{python} -I
import hashlib, json, os, subprocess, sys
sys.stdin.read()
def out(**doc):
    print(json.dumps(doc), flush=True)
out(type="job", event="model")
args = sys.argv
tools = args[args.index("--chat-tools") + 1]
bridge = subprocess.Popen([tools, "-I", "/run/ar-job/tools-bridge.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def ask(number, method, params):
    bridge.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": number, "method": method, "params": params}}).encode() + b"\n")
    bridge.stdin.flush()
    while True:
        answer = json.loads(bridge.stdout.readline())
        if answer.get("id") == number:
            return answer
def use(number, name, arguments):
    full = "mcp__ar__" + name
    step = hashlib.sha256(json.dumps([full, arguments], sort_keys=True, default=str).encode()).hexdigest()[:24]
    out(type="job", event="tool_start", id="t%d" % number, label="x", name=full)
    answer = ask(number, "tools/call", {{"name": name, "arguments": arguments}})["result"]
    out(type="job", event="tool_done", id="t%d" % number, step=step, result="r", label="x", name=full,
        is_error=answer["isError"])
    return answer["isError"]
ask(1, "initialize", {{"protocolVersion": "2025-11-25", "capabilities": {{}}, "clientInfo": {{"name": "f", "version": "1"}}}})
ask(2, "tools/list", {{}})
use(3, "tool_schema", {{"tool_id": "application.workspaces.read"}})
name = [t["name"] for t in ask(4, "tools/list", {{}})["result"]["tools"] if t["name"].endswith("workspaces_read")][0]
order = json.load(open(os.path.join(os.path.dirname(sys.argv[0]), "order.json")))
errors = [use(5 + index, name, {{"payload": {{"action": action}}}}) for index, action in enumerate(order)]
bridge.stdin.close()
bridge.wait(10)
out(type="job", event="result", text=json.dumps({{"errors": errors}}))
out(job=True, result_shape={{}}, usage={{"input_tokens": 1, "output_tokens": 1}})
'''


@POSIX
@SANDBOX
@pytest.mark.parametrize("order", [["ok", "refuse"], ["refuse", "ok"]])
def test_two_calls_of_one_tool_pair_each_cli_row_with_its_own_call(claude, monkeypatch, tmp_path, order):
    """F2, F16: through the real server, bridge and runner (run_cli_job wires the server's entries itself): the bad
    use's cli_job.tool row passes on, the good one is completed, and the turn counts exactly one failure."""
    fake = claude.cli.adapter.executable
    open(fake, "w").write(PAIRING_CLAUDE.format(python=sys.executable))
    (claude.root / "prog" / "bin" / "order.json").write_text(json.dumps(order))
    written = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "_write", lambda event, words, details, outcome, *rest: written.append(
        {"event_type": event, "message": words, "details": details, "outcome": outcome, "level": "INFO"}))
    log, calls = _Log(tmp_path / "logs"), []
    composition = _composition(tmp_path / "c", log, calls)
    fabric = _fabric(claude)
    fabric.operation_log = log
    outcome = _turn(claude, monkeypatch, composition, fabric)
    facts = json.loads(outcome.final_result.content.partition("\n\n")[0])
    assert facts["errors"] == [action == "refuse" for action in order]
    tool_rows = [row for row in written if row["event_type"] == "cli_job.tool"
                 and row["details"]["tool"].endswith("workspaces_read")]
    assert len(tool_rows) == 2
    by_action = dict(zip(order, tool_rows))
    assert by_action["ok"]["outcome"] == "completed" and "failure_passed_on" not in by_action["ok"]["details"]
    bad = by_action["refuse"]["details"]
    assert (bad["failure_passed_on"], bad["passed_on_code"], bad["passed_on_kind"]) == (
        True, "fixture.invalid_request", "input")
    counted = [row for row in log.rows + written if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["harness.tool.failed"], "exactly one counted failure"


def test_a_cli_s_own_tool_ending_with_an_error_is_no_failure_and_a_quiet_end_carries_its_word(monkeypatch):
    """F4: the CLI's own tool; F9: a declined card's use carries the server's word; with no entry an AR tool counts."""
    written = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "_write", lambda event, words, details, outcome, *rest: written.append(
        {"event_type": event, "details": details, "outcome": outcome, "level": "INFO"}))
    steps = _Steps()
    steps.ended = EndedCalls()
    steps.ended.add(call_key("app_x", {"a": 1}), ended_entry("chat_tools.call", {"outcome": "declined",
                                                                               "code": "approval_declined"}))
    steps.tool_row("t1", "Bash", failed=True, exit_code=1, is_error=True)
    steps.tool_row("t2", AR_TOOL_PREFIX + "app_x", failed=True, step=call_key("app_x", {"a": 1}), is_error=True)
    steps.tool_row("t3", AR_TOOL_PREFIX + "app_x", failed=True, step=call_key("app_x", {"a": 2}), is_error=True)
    own, declined, unpaired = written
    assert own["outcome"] == CLI_TOOL_ERROR and failure_of(own) is None and own["details"]["exit_code"] == 1
    assert declined["outcome"] == "declined" and failure_of(declined) is None
    assert unpaired["outcome"] == "failed" and failure_of(unpaired) is not None, "in doubt, count"


def test_the_runner_takes_its_entry_even_when_log_detail_is_off(monkeypatch):
    """F9: a use while log detail is not full still takes its own entry, so a later use never takes it."""
    steps = _Steps()
    steps.ended = EndedCalls()
    key = call_key("app_x", {})
    steps.ended.add(key, {"word": "failed", "counted": True, "quiet": False, "code": "c", "kind": "input"})
    monkeypatch.setattr(log_detail, "FULL", False)
    steps.tool_row("t1", AR_TOOL_PREFIX + "app_x", failed=True, step=key)
    assert steps.ended.take(key) is None


def test_ar_s_own_loop_tool_row_passes_on_the_executor_s_row(monkeypatch):
    """F11: harness.model_tools.tool for a fresh failed receipt passes on the executor's harness.tool.failed."""
    written = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "_write", lambda event, words, details, outcome, *rest: written.append(
        {"event_type": event, "details": details, "outcome": outcome, "level": "INFO"}))
    receipt = SimpleNamespace(result_artifact=None, completed_at_ns=2, started_at_ns=1, status="failed",
                              error_code="handler_failed", replayed=False)
    runner = SimpleNamespace(_detail_ids=lambda run_id: {})
    MediatedModelToolTurnRunner._detail_tool_row(runner, "r", 1, 1, "application.x", receipt, {}, failed=True,
                                                 passed={"code": "fixture.invalid_request", "kind": "input"})
    MediatedModelToolTurnRunner._detail_tool_row(runner, "r", 1, 2, "application.x", receipt, {}, failed=True)
    passed, own = written
    assert passed["details"]["passed_on_code"] == "fixture.invalid_request" and failure_of(passed) is None
    assert failure_of(own) is not None
    error = ApplicationServiceError("fixture.invalid_request", "no", status=400)
    wrapped = RuntimeError("outer")
    wrapped.__cause__ = error
    assert logged_failure(wrapped, None)["code"] == "fixture.invalid_request"
    assert logged_failure(RuntimeError("no cause"), None) == {}


# D3 + F12: a handler error's kind from its class --------------------------------------------------------------------
def test_a_handler_s_lookup_error_reads_input_but_the_shared_table_does_not_know_it():
    block = _service_failure(LookupError("no such name: secret-path"), None)["failure"]
    assert (block["kind"], block["code"], block["error_class"]) == ("input", "handler_failed", "LookupError")
    assert "secret-path" not in json.dumps(block)
    assert class_kind("LookupError") is None, "F12: other places' LookupError keep their own reading"

    class Odd(Exception):
        pass
    assert _service_failure(Odd("x"), None) == {}, "a class the table does not know: as before"

    class WorkCancelled(Exception):
        pass
    assert _service_failure(WorkCancelled("x"), None) == {}, "a cancel stays undeclared"


def test_tool_schema_for_a_name_that_is_no_tool_counts_once_as_input(tmp_path):
    """Slice 7 group A (3): tool.schema raises LookupError for a name that is not a tool ID."""
    log, _, server, _ = _chain(tmp_path)
    before = len(log.rows)
    reply, _ = server.call("tool_schema", {"tool_id": "logs.read"})
    assert reply["isError"] is True
    counted = [row for row in log.rows[before:] if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["harness.tool.failed"]
    assert failure_of(counted[0])["kind"] == "input" and failure_of(counted[0])["code"] == "handler_failed"
    chat_row = log.kind("chat_tools.call")[-1]["details"]
    assert (chat_row["passed_on_code"], chat_row["passed_on_kind"]) == ("handler_failed", "input")


# D4 + F1: the capability row ---------------------------------------------------------------------------------------
def test_the_capability_s_refusal_row_says_what_happened_and_a_sent_request_id_passes_nothing_on(tmp_path):
    log = _Log(tmp_path / "logs")
    sink = cli._application_service_audit_sink(log)
    sink({"event_type": "capability.invoke.rejected", "request_id": "tool/forged", "error_code": "logs.invalid_request",
          "capability_id": "logs.read"})
    sink({"event_type": "capability.invoke.failed", "request_id": "page/8", "error_code": "free text <b>"})
    sink({"event_type": "capability.invoke.completed", "request_id": "page/9"})
    refused, failed, done = log.rows
    assert refused["message"] == "An application service refused the request (logs.invalid_request)."
    assert failure_of(refused)["code"] == "logs.invalid_request", "a caller's own 'tool/' ID: still counted"
    assert "failure_passed_on" not in refused["details"]
    assert failed["message"] == "An application service could not do the request (unstated)."
    assert done["message"] == "Processed one bounded application-service lifecycle event."


def test_only_the_mediated_execution_identity_may_carry_the_tool_call_flag():
    principal = ApplicationPrincipal.internal("capsule/rocko", ("fixture:read",))
    with pytest.raises(ValueError):
        ApplicationServiceContext(request_id="tool/x", principal=principal, mediated_tool_call=True)
    with pytest.raises(ValueError):
        ApplicationServiceContext(request_id="x", principal=principal, mediated_tool_call="yes")
    assert ApplicationServiceContext(request_id="tool/x", principal=principal).mediated_tool_call is False


# D5 + F5: the ready line and the summary -------------------------------------------------------------------------
def test_the_line_says_kind_code_words_and_facts_as_the_page_words_them():
    failure = {"kind": "input", "code": "logs.invalid_request",
               "words": "A tool's service refused or could not do the call", "facts": {"http_status": 400}}
    assert failure_line(failure) == ("input · logs.invalid_request · A tool's service refused or could not "
                                     "do the call · HTTP status 400")
    assert failure_line({"kind": "process", "code": "unstated", "facts": {"signal": 9, "returncode": -9,
                                                                         "stopped_by": "not_recorded"}}) == \
        "process · unstated · exit code -9, signal 9, stopped by not_recorded"
    assert failure_line(None) is None and failure_line({}) is None

    class Breaks(dict):
        def get(self, *args):
            raise RuntimeError("no")
    assert failure_line(Breaks(kind="x")) is None


def test_the_summary_is_one_plain_sentence_and_says_when_it_may_be_short():
    assert failure_summary({"total": 13, "by_kind": {"input": 9, "unknown": 4}}) == \
        "13 failures: input 9, unknown 4."
    assert failure_summary({"total": 1, "by_kind": {"cancelled": 1}}) == "1 failure: cancelled 1."
    assert failure_summary({"total": 0, "by_kind": {}}) == "0 failures."
    assert failure_summary({"total": 2, "by_kind": {"input": 2}}, cut=True) == "2 failures: input 2. " + \
        NOT_COMPLETE_WORDS
    assert failure_summary({"total": "3"}) is None and failure_summary(None) is None


def test_the_answer_s_failure_carries_the_line_and_a_fault_in_the_line_loses_nothing(monkeypatch):
    record = {"event_type": "harness.tool.failed", "outcome": "failed", "level": "ERROR",
              "details": {"error_code": "handler_failed", "failure": {
                  "kind": "input", "code": "logs.invalid_request", "facts": {"http_status": 400},
                  "words": "A tool's service refused or could not do the call"}}}
    answered = log_application_services._with_failure(dict(record))
    assert answered["failure"]["line"] == failure_line(answered["failure"])
    assert "HTTP status 400" in answered["failure"]["line"]

    def broken(failure):
        raise RuntimeError("no")
    monkeypatch.setattr(log_application_services, "failure_line", broken)
    answered = log_application_services._with_failure(dict(record))
    assert answered["failure"]["code"] == "logs.invalid_request" and "line" not in answered["failure"]


# D2 + F7 + F14: one row per seeding --------------------------------------------------------------------------------
def _seeding(monkeypatch, chats, *, waiting=lambda fabric, capsule: []):
    noted = []
    monkeypatch.setattr(chat_approval_answer, "note_failure", lambda event, words, **more: noted.append(
        {"event_type": event, "words": words, **more}))
    monkeypatch.setattr(chat_approval_answer, "session_stream_id", lambda session: "stream")
    monkeypatch.setattr(chat_approval_answer, "_waiting_turns", waiting)

    class Unreadable(RuntimeError):
        pass

    class Other(RuntimeError):
        pass

    def prior(fabric, capsule, request_id):
        raise (Other if request_id == "r0" else Unreadable)("recorded authority differs")
    monkeypatch.setattr(chat_approval_answer, "_prior", prior)
    turns = [SimpleNamespace(correlation_id=f"r{index}") for index in range(8)]
    fabric = SimpleNamespace(
        event_store=SimpleNamespace(read_stream_events_by_type=lambda *args, **more: turns),
        agent_graph=SimpleNamespace(snapshot=lambda: SimpleNamespace(capsules=[
            SimpleNamespace(capsule_id=f"c{index}", session=object()) for index in range(chats)])))
    return chat_approval_answer.ApprovalAnswerSweep(fabric), noted


def test_the_seeding_writes_one_row_for_all_unreadable_turns_with_its_class_list(monkeypatch):
    sweep, noted = _seeding(monkeypatch, 3)
    sweep._seed()
    assert len(noted) == 1, "one row for the seeding, not one per turn"
    row = noted[0]
    assert row["event_type"] == "chat_approval_answer.left_cards_failed" and row["code"] == "left_cards_unreadable"
    assert (row["turns_unreadable"], row["turns_looked_at"], row["chats_read"]) == (24, 24, 3)
    assert (row["error_class"], row["error_classes"]) == ("Unreadable", 2)
    assert (row["error_class_1"], row["error_class_2"]) == ("Unreadable:21", "Other:3"), "F7: a second cause is seen"
    assert sweep._seeded is True
    sweep._seeded = False
    sweep._seed()
    assert len(noted) == 1, "a seeding with nothing unreadable (every chat already read) writes nothing"


def test_a_seeding_of_several_scans_writes_its_one_row_at_its_end(monkeypatch):
    """F14: 40 chats take two scans (32 a scan): no row after the first, one row with all 40 chats after the second."""
    sweep, noted = _seeding(monkeypatch, 40)
    sweep._seed()
    assert noted == [] and sweep._seeded is False
    sweep._seed()
    assert len(noted) == 1 and noted[0]["chats_read"] == 40 and noted[0]["turns_unreadable"] == 320


def test_a_scan_that_raises_part_way_still_writes_its_row(monkeypatch):
    """F16: the seeding leaves early by a raise: the counts so far are written, on the way out."""
    def waiting(fabric, capsule):
        return []
    sweep, noted = _seeding(monkeypatch, 3, waiting=waiting)

    def boom(fabric, capsule_id, request_id):
        raise RuntimeError("no")
    seen = []
    real_settle = chat_approval_answer.settle_left_cards

    def settle(fabric, capsule, tally=None):
        seen.append(capsule.capsule_id)
        if capsule.capsule_id == "c1":
            raise RuntimeError("part way")
        return real_settle(fabric, capsule, tally)
    monkeypatch.setattr(chat_approval_answer, "settle_left_cards", settle)
    with pytest.raises(RuntimeError, match="part way"):
        sweep._seed()
    assert len(noted) == 1 and noted[0]["turns_unreadable"] == 8 and noted[0]["chats_read"] == 2
    assert sweep._seeded is False


def test_without_a_tally_a_turn_still_writes_its_own_row(monkeypatch):
    noted = []
    monkeypatch.setattr(chat_approval_answer, "note_failure", lambda event, words, **more: noted.append(event))
    monkeypatch.setattr(chat_approval_answer, "session_stream_id", lambda session: "stream")
    monkeypatch.setattr(chat_approval_answer, "_prior", lambda *args: (_ for _ in ()).throw(RuntimeError("x")))
    fabric = SimpleNamespace(event_store=SimpleNamespace(
        read_stream_events_by_type=lambda *args, **more: [SimpleNamespace(correlation_id="r1")]))
    assert chat_approval_answer.settle_left_cards(fabric, SimpleNamespace(session=object())) == 0
    assert noted == ["chat_approval_answer.left_cards_failed"]


# D6 + F8: one shared rule for a person's or caller's cancel ----------------------------------------------------------
@pytest.mark.parametrize("cause, theirs", [
    ("user_cancelled", True), ("caller_cancelled", True), ("host_stopping", True), ("cancelled", True),
    ("workflow_deadline", False), ("application_deadline", False), ("looping", False), ("not_recorded", False),
    (None, False), (7, False)])
def test_the_one_rule_says_who_ended_the_work(cause, theirs):
    assert ended_by_person_or_ar(cause) is theirs


def test_the_cli_job_s_end_uses_the_same_rule():
    from agent_rocko import cli_job_fabric
    assert cli_job_fabric._ended_by_person_or_ar({"stopped_by": "user_cancelled"}) is True
    assert cli_job_fabric._ended_by_person_or_ar({"stopped_by": "workflow_deadline"}) is False


class _Signal(threading.Event):
    def __init__(self, reason):
        super().__init__()
        self.reason = reason
        self.set()


def _terminal(tmp_path, name, *, cancellation=None, end_cause=None, cancel_first=True):
    """One real supervisor run (RecursiveOperationSupervisor.run) over an operation, its terminal row as logged."""
    import time
    authority, broker = _authority(tmp_path / name, (_work("parent"),))
    if cancel_first:  # The workflow's cancel-run (F8): the operation was cancelled before this run, no signal set.
        authority.change_status("cancelled", expected_operation_revision=authority.snapshot().revision,
                                observed_at_ns=2_000_000_000, command_id="cancel-" + name)
    debug_log = OperationDebugLog(tmp_path / name / "logs")
    result = RecursiveOperationSupervisor(authority, broker, {"parent": lambda context: None},
                                          debug_log=debug_log, clock_ns=_clock()).run(
        run_id="run-" + name, cancellation=cancellation, end_cause=end_cause)
    assert result.status in {"cancelled", "draining"}
    deadline = time.monotonic() + 2.0
    rows = []
    while time.monotonic() < deadline:
        rows = [item for item in debug_log.tail(limit=20) if item["event_type"] == "harness.supervisor.terminal"]
        if rows:
            break
        time.sleep(0.01)
    row, = rows
    return row


def test_the_supervisor_s_end_row_through_a_real_run_says_who_cancelled(tmp_path):
    person = _terminal(tmp_path, "person", end_cause="user_cancelled")  # A workflow Stop's cancel-run (F8).
    assert failure_of(person) is None and "failure" not in person["details"]
    assert person["details"]["stopped_by"] == "user_cancelled"
    deadline = _terminal(tmp_path, "deadline", end_cause="workflow_deadline")
    assert failure_of(deadline)["kind"] == "cancelled" and deadline["details"]["failure"]["facts"] == {
        "stopped_by": "workflow_deadline"}
    unknown = _terminal(tmp_path, "unknown")  # A cancel through control_operation, no signal, no cause handed over.
    assert failure_of(unknown)["kind"] == "cancelled", "in doubt it stays declared"
    signal = _terminal(tmp_path, "signal", cancellation=_Signal("host_stopping"), cancel_first=False)
    assert failure_of(signal) is None and signal["details"]["stopped_by"] == "host_stopping"


def test_the_workflow_s_cancel_cause_is_its_caller_s_signal_else_its_journal_stop():
    assert _cancel_cause({"desired_control": "cancelled"}, None) == "user_cancelled"
    assert _cancel_cause({"desired_control": "cancelled"}, _Signal("host_stopping")) == "host_stopping"
    assert _cancel_cause({"desired_control": "active", "status": "cancelled"}, None) is None
    assert _cancel_cause({"desired_control": "active"}, _Signal("workflow_deadline")) == "workflow_deadline"


def test_the_end_cause_helper_prefers_the_run_s_own_signal_and_checks_the_given_one():
    assert _end_cause("cancelled", _Signal("user_cancelled"), "workflow_deadline") == "user_cancelled"
    assert _end_cause("cancelled", None, "user_cancelled") == "user_cancelled"
    assert _end_cause("cancelled", None, "made-up") is None
    assert _end_cause("failed", _Signal("user_cancelled"), "user_cancelled") is None
    assert _terminal_failure("cancelled", None, SimpleNamespace(workloads=()), {}, "caller_cancelled") == {
        "stopped_by": "caller_cancelled"}


# The three faults the mutation check left (the auditor's word, tests only) -------------------------------------------
def test_ar_s_own_loop_on_a_refused_call_passes_on_and_exactly_one_failure_counts(tmp_path, monkeypatch):
    """F11 through the real loop (the fixtures' scripted provider, the real composition with the app's log as the
    fabric gives it): the loop's harness.model_tools.tool row for the refused call passes on the executor's row."""
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_mediated_context_rollover import _request as _loop_request
    written = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "_write", lambda event, words, details, outcome, *rest: written.append(
        {"event_type": event, "message": words, "details": details, "outcome": outcome, "level": "INFO"}))
    log, calls = _Log(tmp_path / "logs"), []
    schema = ModelToolCall("d", "tool_schema", {"tool_id": "application.workspaces.read"})
    use = ModelToolCall("c", "application_workspaces_read", {"payload": {"action": "refuse"}})
    # Source313a asks the lead once more after a turn that only looked things up: replies to spare (the fixtures' way).
    composition = _composition(tmp_path, log, calls, responses=[("", (schema,)), ("", (use,))] + [("Done.", ())] * 3)
    composition.runner.run(_loop_request("loop-1d"))
    assert calls == [{"action": "refuse"}]
    loop_row, = [row for row in written if row["event_type"] == "harness.model_tools.tool"
                 and row["details"].get("tool") == "application.workspaces.read"]
    assert loop_row["outcome"] == "failed" and loop_row["details"]["failure_passed_on"] is True
    assert loop_row["details"]["passed_on_code"] == "fixture.invalid_request"
    counted = [row for row in log.rows + written if failure_of(row) is not None]
    assert [row["event_type"] for row in counted] == ["harness.tool.failed"], "exactly one counted failure"


def test_the_logs_answer_says_not_complete_only_when_its_counts_may_be_short(world, made, monkeypatch):
    """F5 through the real logs service: a whole answer's summary is plain; a partial one, or one cut by time, adds
    the page's "Not complete" words."""
    whole = _lf_read(world, {"action": "failures", "allow_partial": True})
    assert whole["state"] == "available" and whole["summary"].startswith(str(whole["failures"]["total"]) + " failure")
    assert NOT_COMPLETE_WORDS not in whole["summary"]
    with open(world.main.path, "a", encoding="utf-8") as file:
        file.write("not json\n")
    partial = _lf_read(world, {"action": "failures", "allow_partial": True}, index=False)
    assert partial["state"] == "partial" and partial["summary"].endswith(NOT_COMPLETE_WORDS)
    cut_world = made("cut", lambda log: [_lf_emit(log, "job.failed", "failed", component="c", pad="x" * 20)
                                         for _ in range(900)], max_file_bytes=100_000)
    active = len(cut_world.main.path.read_text(encoding="utf-8").splitlines())
    clock = _lf_clock(monkeypatch)
    added, real_add = [0], log_application_services._FailureTally.add

    def add(self, record):
        added[0] += 1
        if added[0] == active + 5:  # Inside the next file read: the time runs out there (as lf1's own test).
            clock[0] = 10**15
        real_add(self, record)
    monkeypatch.setattr(log_application_services._FailureTally, "add", add)
    cut = _lf_read(cut_world, {"action": "failures", "allow_partial": True}, index=False,
                   context=_LfContext(deadline_ns=10**12))
    assert cut["searched"]["cut_by_time"] is True and cut["summary"].endswith(NOT_COMPLETE_WORDS)


def test_the_context_line_reaches_the_master_and_a_capsule_with_the_logs_tool_only(monkeypatch):
    """F13 through the real context builder (OrchestratorFabric._capsule_system_context, as test_context_schema_lifetime
    calls it). The line sits in the coordinating capsules' part, so each capsule here coordinates."""
    from agent_rocko.orchestrator_fabric import AGENT_ROCKO_MASTER_CAPSULE_ID, OrchestratorFabric
    from .test_context_schema_lifetime import capsule
    monkeypatch.setattr("agent_rocko.session_isolation.isolation_status",
                        lambda fabric, capsule_id: {"schema_version": 1, "session_state": "private"})
    host = SimpleNamespace(_application_services=object())
    coordinator = replace(capsule(), can_create_children=True, max_descendant_depth=1)
    assert "logs.read" not in coordinator.capability_ids
    line = 'For what failed and why: tool.schema {"tool_id":"application.logs.read"}'

    def text(one):
        return OrchestratorFabric._capsule_system_context(host, one)
    master = replace(coordinator, capsule_id=AGENT_ROCKO_MASTER_CAPSULE_ID, parent_capsule_id=None)
    assert line in text(master), "the master: every tool"
    assert line in text(replace(coordinator, capability_ids=("self_build.manage", "logs.read")))
    assert line not in text(coordinator), "a capsule without the logs tool"
