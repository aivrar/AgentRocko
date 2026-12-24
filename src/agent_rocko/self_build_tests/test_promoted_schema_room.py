"""Discovered (promoted) tool schemas may use the route's ceiling; optional tools keep the working target."""
import json
import tempfile
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from agent_rocko import mediated_model_tools as mm
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition

VERSION = 46
TARGET = 32768
# Bytes the working target leaves for messages and schemas: (32768 - 2048 reply - 512 overhead) * 3.
TARGET_ROOM = 90624
PROMOTED = {"application.apps.actions", "application.apps.read", "application.contracts.read"}
SHA = "0" * 64


def _runner(ceiling=65536):
    tools = [("tool.schema", "tool_schema", 0), ("tool.catalog_page", "tool_catalog_page", 0),
             *((tool, tool.replace(".", "_"), 3500) for tool in sorted(PROMOTED)),
             ("other.lookup", "other_lookup", 0)]
    bindings = tuple(mm.MediatedModelToolBinding(name, tool, "1.0.0", SHA) for tool, name, _ in tools)
    definitions = tuple(ModelToolDefinition(name, "d" * size or name, {
        "type": "object", "properties": {}, "required": [], "additionalProperties": False})
        for _, name, size in tools)
    runner = object.__new__(mm.MediatedModelToolTurnRunner)
    runner.provider = SimpleNamespace(route=ModelRoute("llama.cpp", "http://127.0.0.1:8080/v1", "m"),
                                      context_tokens=TARGET)
    runner.native_tool_owner = False
    runner._context_tokens = TARGET
    runner._reported_ceiling = ceiling
    runner._wire_allowance = 0
    runner.catalog = SimpleNamespace(bindings=bindings, definitions=definitions,
                                     binding_by_provider_name={b.provider_name: b for b in bindings},
                                     catalog_sha256=SHA, routing_receipt_sha256=SHA)
    runner.routing_binding = SimpleNamespace(phase="chat", policy_id="test", role=SimpleNamespace(
        role_id="worker.test", authorities=("tool.invoke",)))
    runner.required_tool_ids = ()
    runner._host_asked_on_page = frozenset()
    runner._context_read_definitions = context_read_definitions()
    runner.workload = SimpleNamespace(workload_id="w", workload_attempt=1)
    runner.debug_log = None
    return runner


def _base(size):
    return ModelRequest(request_id="request-1", messages=(ModelMessage("user", "z" * size),), max_output_tokens=2048)


def _page(runner, size, flag, counted=None):
    base = _base(size)
    return runner._turn_catalog(base, base.messages, set(PROMOTED), context_version=VERSION,
                                promoted_schema_ceiling=flag, counted_budget=counted)


def test_promoted_tools_stay_callable_past_the_working_target():
    definitions, bindings, seen = _page(_runner(), 100_000, True)
    assert PROMOTED <= set(seen["advertised_tool_ids"])
    assert seen["deferred_known_tool_ids"] == []
    assert seen["promoted_over_target_tool_ids"] == sorted(PROMOTED)
    assert seen["schema_budget_bytes"] == 0
    assert seen["promoted_schema_budget_bytes"] > 10_000
    assert {d.name for d in definitions} == set(bindings)
    # Ordinary optional tools never use the ceiling.
    assert "other.lookup" not in seen["advertised_tool_ids"]


def test_without_the_saved_flag_the_page_is_unchanged():
    _, _, seen = _page(_runner(), 100_000, False)
    assert seen["deferred_known_tool_ids"] == sorted(PROMOTED)
    assert "promoted_over_target_tool_ids" not in seen
    assert "promoted_schema_budget_bytes" not in seen


def test_ceiling_equal_to_the_target_still_defers():
    size = TARGET_ROOM - 6_000
    with_flag, _, seen = _page(_runner(ceiling=TARGET), size, True)
    without_flag, _, _ = _page(_runner(ceiling=TARGET), size, False)
    assert seen["deferred_known_tool_ids"]
    assert seen["promoted_over_target_tool_ids"] == []
    assert [d.as_dict() for d in with_flag] == [d.as_dict() for d in without_flag]


def test_only_the_promoted_tools_that_fit_the_ceiling_are_kept():
    ceiling = 40_000
    room = (ceiling - 2048 - 512) * 3
    _, _, seen = _page(_runner(ceiling=ceiling), room - 10_000, True)
    assert seen["deferred_known_tool_ids"] == ["application.contracts.read"]
    assert seen["promoted_over_target_tool_ids"] == ["application.apps.actions", "application.apps.read"]


def test_only_the_promoted_tools_past_the_target_are_reported():
    _, _, seen = _page(_runner(), TARGET_ROOM - 9_000, True)
    assert PROMOTED <= set(seen["advertised_tool_ids"])
    assert seen["promoted_over_target_tool_ids"] == ["application.contracts.read"]
    assert "other.lookup" not in seen["advertised_tool_ids"]


class _Counted:
    """A counted budget: one token for three bytes of messages and schemas."""
    ceiling = 65536
    live_counter_call_count = 0

    def count(self, request):
        return len(json.dumps([[m.as_dict() for m in request.messages],
                               [t.as_dict() for t in request.tools]])) // 3

    def fits(self, request):
        return self.count(request) + request.max_output_tokens + 512 <= TARGET


def test_counted_budgets_keep_promoted_tools_too():
    _, _, seen = _page(_runner(), 100_000, True, counted=_Counted())
    assert PROMOTED <= set(seen["advertised_tool_ids"])
    assert seen["promoted_over_target_tool_ids"] == sorted(PROMOTED)
    _, _, legacy = _page(_runner(), 100_000, False, counted=_Counted())
    assert legacy["deferred_known_tool_ids"] == sorted(PROMOTED)


def _history():
    """Two finished exchanges whose results have the executor's own saved shape, receipt included."""
    base = _base(100)
    messages = list(base.messages)
    for number, size in enumerate((60_000, 40_000), 1):
        call = ModelToolCall(f"call-{number}", "other_lookup", {})
        messages.append(ModelMessage("assistant", "", (call,)))
        messages.append(mm.MediatedModelToolTurnRunner._tool_result_message(
            call, status="succeeded", result={"text": "a" * size}, receipt={
                "invocation_sha256": str(number) * 64, "terminal_event_hash": SHA,
                "result_artifact_id": "sha256:" + SHA, "error_code": None}))
    return base, messages


def _projecting_runner(store):
    runner = _runner()
    saved = []
    graph = SimpleNamespace(stream_id="stream", artifact_store=store, event_store=SimpleNamespace(
        acquire_execution_lease=lambda key: nullcontext()))
    runner.tool_executor = SimpleNamespace(operation_graph=graph)
    runner._events = lambda run_id: ()
    runner._context_policy_version = lambda events, sha: VERSION
    runner._append = lambda run_id, **event: saved.append(event)
    runner._fresh_archive_row = lambda *args: None
    return runner, saved


def test_older_results_are_archived_before_the_ceiling_is_used():
    base, messages = _history()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = ImmutableHarnessArtifactStore(folder)
        try:
            runner, saved = _projecting_runner(store)
            _, _, before = runner._turn_catalog(base, messages, set(PROMOTED), context_version=VERSION,
                                                promoted_schema_ceiling=True)
            assert before["promoted_over_target_tool_ids"]
            projected, context_read = runner._context_messages(
                base, messages, SHA, 2, set(PROMOTED), context_version=VERSION,
                exact_catalog_options={}, promoted_schema_ceiling=True)
            assert context_read and projected != messages
            assert [event["event_type"] for event in saved] == [mm.ROLLOVER_EVENT]
            # The older result left the request; the latest one is still whole.
            assert messages[2] not in projected and messages[4] in projected
            _, _, after = runner._turn_catalog(base, projected, set(PROMOTED), context_version=VERSION,
                                               context_read=True, promoted_schema_ceiling=True)
            assert PROMOTED <= set(after["advertised_tool_ids"])
            assert after["promoted_over_target_tool_ids"] == []
        finally:
            if hasattr(store, "close"):
                store.close()


def test_a_small_history_page_that_needs_the_ceiling_still_tries_to_archive():
    base, messages = _history()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = ImmutableHarnessArtifactStore(folder)
        try:
            runner, saved = _projecting_runner(store)
            runner._promoted_message_budget = lambda *args, **kwargs: 1_000_000
            with mock.patch.object(mm, "create_projection", return_value=None) as projection:
                result, _ = runner._context_messages(base, messages, SHA, 2, set(PROMOTED),
                                                     context_version=VERSION, promoted_schema_ceiling=True)
            # Nothing to archive: the page is accepted as it is, once.
            assert projection.call_count == 1
            assert result == messages and saved == []
        finally:
            if hasattr(store, "close"):
                store.close()


def test_saved_flag_is_written_and_strictly_checked():
    runner = _runner()
    written = []
    runner.tool_executor = SimpleNamespace(clock_ns=lambda: 1, operation_graph=SimpleNamespace(
        stream_id="stream", event_store=SimpleNamespace(acquire_execution_lease=lambda key: nullcontext())))
    runner._events = lambda run_id: ()
    runner._append = lambda run_id, **event: written.append(event["payload"])
    runner.recent_tool_ids = runner.finish_check = None
    runner.base_evidence_reply_budget = False
    runner.max_turns, runner.max_total_tool_calls = 4, 4
    runner._completion_tool_page_available = lambda: False

    def check(payload):
        marker = SimpleNamespace(event_type=mm.POLICY_EVENT, payload=payload)
        return runner._context_policy_version((marker,), SHA)

    def refused(payload):
        try:
            check(payload)
        except mm.MediatedModelToolTurnIndeterminate:
            return True
        return False

    with mock.patch.object(mm, "tool_discovery_version_for_binding", lambda binding: 142):
        runner._initialize_context_policy("run-1", SHA)
        payload = written[0]
        assert payload["promoted_schema_ceiling"] == 1
        assert check(payload) == mm.CURRENT_CONTEXT_VERSION
        # Runs saved before the flag stay valid.
        assert check({k: v for k, v in payload.items() if k != "promoted_schema_ceiling"})
        for value in (True, 0, 2, "1", None):
            assert refused({**payload, "promoted_schema_ceiling": value})
        old = {**payload, "context_version": 39,
               "read_tool_definition_sha256": runner._context_read_definitions[39].definition_sha256}
        del old["promoted_schema_ceiling"]
        assert check(old) == 39
        assert refused({**old, "promoted_schema_ceiling": 1})
        minimal = {**runner._budget_binding(SHA), "workload_id": "w", "workload_attempt": 1,
                   "context_version": VERSION,
                   "read_tool_definition_sha256": runner._context_read_definitions[VERSION].definition_sha256}
        runner.native_tool_owner = True
        assert check(minimal) == VERSION
        assert refused({**minimal, "promoted_schema_ceiling": 1})
