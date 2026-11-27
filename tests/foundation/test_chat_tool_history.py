"""Chat tool evidence at dispatch, restart and archive authority boundaries."""
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.chat_history_budget import saved_earlier_tool_results
from agent_rocko.chat_tool_history import canonical_history, project_tool_history
from agent_rocko.harness_context import HarnessContextProjection, _message_bytes
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.harness_settings import defaults, normalize_settings
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.native_cli_provider import _prompt_payload
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_model_harness_runtime import _runtime, _session
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor
from .test_settings_live import saved


@pytest.mark.parametrize("mode", ["references", "off"])
def test_three_turn_projection_and_wire(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("AR_HARNESS_CHAT_EARLIER_TOOL_RESULTS", mode)
    runtime, worker, _ = _runtime(tmp_path, ["one", "two", "three"])
    session = _session()
    def lookup(event, binding):
        return ["Host record for this turn: fixture call " + event.correlation_id]
    for turn in ("1", "2", "3"):
        runtime.chat(session, request_id=turn, prompt="question " + turn, earlier_tool_results=lookup)
    request = worker.requests[-1]
    plain = tuple(ModelMessage(role, content) for role, content in (
        ("user", "question 1"), ("assistant", "one"), ("user", "question 2"),
        ("assistant", "two"), ("user", "question 3")))
    original = replace(request, messages=runtime._routed_prompt("chat", worker, plain).messages)
    wire = encode_http_model_request(worker.route, request)
    cli = _prompt_payload(request)
    for doc in (json.loads(wire), json.loads(cli)):
        actual = doc["messages"]
        assert [m["role"] for m in actual] == ["system", "user", "assistant", "user", "assistant", "user"]
        assert all("tool_calls" not in m and "tool_call_id" not in m for m in actual)
        for pos, turn in ((2, "1"), (4, "2")):
            assert ("fixture call " + turn in actual[pos]["content"]) == (mode != "off")
            assert ("full result " + turn in actual[pos]["content"]) is False
    if mode == "off":
        assert wire == encode_http_model_request(worker.route, original) and cli == _prompt_payload(original)
    budget = runtime.store.read_stream_events_by_type(session_stream_id(session), "model.execution.routing-bound",
                                                       newest=True, limit=1)[0].payload["context_budget"]
    assert budget.get("chat_earlier_tool_results", "off") == mode
    assert budget.get("tool_references", 0) == (0 if mode == "off" else 2)


@pytest.mark.parametrize("mode", ["references", "off"])
def test_paused_and_completed_replay(tmp_path, monkeypatch, mode):
    runtime, worker, _ = _runtime(tmp_path, ["earlier", HarnessChatExecutionPaused("approval", "wait", {}), "done"])
    session = _session()
    runtime.chat(session, request_id="one", prompt="first")
    monkeypatch.setenv("AR_HARNESS_CHAT_EARLIER_TOOL_RESULTS", mode)
    def send(lookup=lambda *_: ["Host record for this turn: fixture"]):
        return runtime.chat(session, request_id="two", prompt="second", earlier_tool_results=lookup)
    with pytest.raises(HarnessChatExecutionPaused):
        send()
    monkeypatch.setattr("agent_rocko.model_harness_runtime.saved_earlier_tool_results",
                        lambda: pytest.fail("resumed or replayed turn read live settings"))
    assert send(lambda *_: pytest.fail("resume queried revoked authority")).status == "completed"
    assert worker.requests[1] == worker.requests[2]
    assert send().replayed and len(worker.requests) == 3


@pytest.mark.parametrize("pressure", ["bytes", "messages", "checkpoint"])
def test_pressure_preserves_entire_conversation(monkeypatch, pressure):
    history = (ModelMessage("user", "first"), ModelMessage("assistant", "answer"), ModelMessage("user", "next"))
    context = HarnessContextProjection(history, ("answer",), {}, sum(map(_message_bytes, history)))
    event = SimpleNamespace(event_type="chat.assistant.message", sequence=2, event_id="answer",
                            correlation_id="old", payload={"content":"answer"})
    if pressure == "messages":
        monkeypatch.setattr("agent_rocko.mediated_model_tools.CHAT_HISTORY_MAX_MESSAGES", len(history))
    result, counts = project_tool_history(context, [event], mode="references", cap=1024 if pressure == "bytes" else 8192,
        target=None, checkpointed=pressure == "checkpoint", lookup=lambda _: [
            "Host record for this turn: " + "x" * 800])
    assert result is context and counts["tool_references"] == 0


def test_live_setting(saved):
    assert saved_earlier_tool_results() == "references"
    for mode in ("off", "references"):
        saved.save(chat_earlier_tool_results=mode)
        assert saved_earlier_tool_results() == mode
    for invalid in (None, True, 1, "auto", "recent", {}):
        with pytest.raises(ValueError, match="Earlier tool results"):
            normalize_settings({**defaults(), "chat_earlier_tool_results":invalid})


def test_capsule_can_save_setting_through_fleet_service(tmp_path, saved):
    from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
    from .test_endpoint_configuration_service import manager
    m = manager(tmp_path)
    ctx = ApplicationServiceContext("change-setting", ApplicationPrincipal.internal("capsule/rocko", ("models:fleet",)))
    status = handle_endpoint_configuration(m, ctx, {"action": "endpoints.status"})["harness"]
    assert "chat_earlier_tool_results" in status["unsaved_fields"]
    old = status["saved"]
    result = handle_endpoint_configuration(m, ctx, {"action": "endpoints.harness_save",
        "settings": {**old["settings"], "chat_earlier_tool_results": "off"},
        "expected_revision": old["revision"], "command_id": "save-earlier-results"})
    assert result["apply_mode"] == "live" and saved_earlier_tool_results() == "off"
    assert "chat_earlier_tool_results" not in m.status()["harness"]["unsaved_fields"]


def test_saved_result_read_after_restart_and_denied_caller(tmp_path, monkeypatch):
    # Real chat, executor, completion, event and artifact stores. Replace the fabric
    # and every SQLite reader before resolving the coordinates from the new projection.
    worker = _ToolExecutor([("", (
        ModelToolCall("health", "application_system_health", {"payload": {"detail": "summary"}}),
        ModelToolCall("rejected", "application_system_health", {"password": "private-argument"}))),
        ("Checked.", ()), ("Checked.", ())])
    fabric, _, _ = _mediated_chat_fabric(tmp_path, worker)
    fabric.chat(capsule_id="rocko", request_id="first", prompt="Inspect system health.")
    fresh = _ToolExecutor([("Done.", ())] * 4)
    fabric, _, _ = _mediated_chat_fabric(tmp_path, fresh)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    fabric.reconcile_capabilities(services, refresh_source=False)
    fabric.chat(capsule_id="rocko", request_id="second", prompt="What did you inspect?")
    answer = next(m.content for m in fresh.requests[0].messages if m.role == "assistant")
    assert "application_system_health" in answer and "succeeded" in answer and '"observed"' not in answer
    assert 'application_system_health {"password":"[REDACTED]"} [failed' in answer
    assert "private-argument" not in answer
    args = json.loads(answer.split("Read saved evidence: application_history_read(")[1].splitlines()[0][:-1])
    def recall(caller):
        return services.invoke("history.read", ApplicationServiceContext("read-page",
            ApplicationPrincipal.internal(caller, ("history:read",))), args["payload"])
    page = recall("capsule/rocko")
    assert page.ok and json.loads(page.result["content"])["result"]["observed"]["detail"] == "summary"
    assert recall("capsule/unrelated").status == 403
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    binding = fabric.harness.runtime.routing_policy.bind("chat", fresh.route, core_system_prompt="Core")
    version = tool_discovery_version_for_binding(binding)
    catalog = fabric._chat_application_catalog(fabric._chat_capsule("rocko"), discovery_version=version)
    tools = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
    schema = tools.schema("application.history.read", binding)
    entry = tools.resolve("application.history.read", schema["version"])
    ctx = MediatedToolContext(workspace_root=tmp_path, operation_id="test-read", workload_id="test-turn",
        invocation_id="read-result", lease_id="test-lease", fencing_token=1,
        started_at_ns=time.time_ns(), routing_binding=binding)
    recalled = entry.handler(ctx, entry.definition.validate_arguments(args))
    assert recalled["result"]["content"] == page.result["content"]
    _reference = fabric._chat_reference_cache.reference
    misses = _reference.cache_info().misses
    fabric.chat(capsule_id="rocko", request_id="third", prompt="Which check succeeded?")
    request = next(r for r in fresh.requests if r.request_id == "third")
    assert answer in [m.content for m in request.messages]
    assert _reference.cache_info().misses == misses
    assert request.messages[-1].role == "user"


def test_projection_receipts_cost_the_same_history_read_bytes_as_off():
    from agent_rocko.context_history_window import _history_event_bytes
    def size(**payload):
        return _history_event_bytes(SimpleNamespace(event_type="model.execution.routing-bound", payload=payload))
    common = {"chat_history_budget": "economy", "bytes_per_token": 2.4}
    off = size(context_budget=common, context_receipt={"projected_bytes": 99}, routing_receipt={"message_bytes": 991})
    assert size(context_budget={**common, "chat_earlier_tool_results": "references", "tool_references": 20,
        "tool_reference_artifact": {"size_bytes": 512}, "tool_history_bytes": 5467}, context_receipt={"projected_bytes": 5566},
        routing_receipt={"message_bytes": 6458}) == off


@pytest.mark.parametrize("pressure", ["bytes", "messages"])
def test_optional_evidence_never_commits_a_checkpoint(tmp_path, monkeypatch, pressure):
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
    counts = []
    for mode in ("off", "references"):
        monkeypatch.setenv("AR_HARNESS_CHAT_EARLIER_TOOL_RESULTS", mode)
        runtime, _, _ = _runtime(tmp_path / mode, ["answer"] * 3)
        runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store,
            max_bytes=1024 if pressure == "bytes" else 4096)
        if pressure == "messages":
            monkeypatch.setattr("agent_rocko.mediated_model_tools.CHAT_HISTORY_MAX_MESSAGES", 9)
        for turn in ("one", "two", "three"):
            outcome = runtime.chat(_session(), request_id=turn, prompt=turn, earlier_tool_results=lambda *_: [
                "Host record for this turn: " + ("x" * (120 if pressure == "bytes" else 4))] * 16)
        refs = sum(m.content.count("Host record for this turn: ") for m in outcome.context.messages)
        assert (0 < refs < 32) if mode == "references" else refs == 0
        assert outcome.context.projected_bytes == sum(map(_message_bytes, outcome.context.messages))
        if mode == "references":
            if pressure == "messages":
                assert refs == 9 - len(outcome.context.messages)
            else:
                from agent_rocko.chat_history_budget import checkpoint_bytes
                budget = runtime.store.read_stream_events_by_type(session_stream_id(_session()),
                    "model.execution.routing-bound", newest=True, limit=1)[0].payload["context_budget"]
                limit = checkpoint_bytes(budget["history_ceiling_bytes"], budget["working_target_bytes"])
                next_cost = len(json.dumps("\nHost record for this turn: " + "x" * 120).encode()) - 2
                assert outcome.context.projected_bytes < limit <= outcome.context.projected_bytes + next_cost
        counts.append(len(runtime.store.read_stream_events_by_type(session_stream_id(_session()),
                                                                   "context.checkpoint.committed")))
        assert [m.content for m in outcome.context.messages if m.role == "user"] == ["one", "two", "three"]
    assert counts == [0, 0]


def test_oversized_result_reuses_only_bound_body(tmp_path):
    from agent_rocko.execution_archive_sources import ExecutionSourceReader
    from .test_mediated_context_rollover import _call, _registry, _request
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("Done.", ())])
    provider.context_tokens = 262144
    body = {"text": "secret-free evidence " * 6000}
    runner, _ = _turn_runner(env, provider, _registry(lambda *_: body))
    outcome = runner.run(_request())
    terminal = env.event_store.read_event_by_hash(env.graph.stream_id, outcome.tool_receipts[0].terminal_event_hash)
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    record = reader.resolve(terminal.stream_id, terminal.sequence)
    assert record.overflow and json.loads(reader.content(record)) == body
    page = ExecutionSourceReader(env.event_store, env.artifact_store).recall(
        record, readable_capsule_ids=(record.metadata["capsule_id"],), limit=32)
    assert page["next_offset"] == 32 and page["content"].startswith('{"text":')


def test_service_refusal_cannot_recover_withheld_response(tmp_path):
    from agent_rocko.execution_archive_sources import ExecutionSourceReader
    from agent_rocko.mediated_application_services import _bounded_tool_result
    from .test_mediated_context_rollover import _call, _registry, _request
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("Done.", ())])
    def service(*_):
        return _bounded_tool_result({"ok": True, "result": "WITHHELD" * 12000}, effect="read_only")
    runner, _ = _turn_runner(env, provider, _registry(service))
    receipt, = runner.run(_request()).tool_receipts
    terminal = env.event_store.read_event_by_hash(env.graph.stream_id, receipt.terminal_event_hash)
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    record = reader.resolve(terminal.stream_id, terminal.sequence)
    body = reader.content(record)
    assert json.loads(body)["status"] == 413 and b"WITHHELD" not in body
    visible = next(m for m in provider.requests[-1].messages if m.role == "tool")
    assert json.loads(visible.content)["result"] == json.loads(body)
    from agent_rocko.chat_tool_history import _reference
    line = _reference(SimpleNamespace(event_store=env.event_store, artifact_store=env.artifact_store),
        record.metadata["capsule_id"], terminal.stream_id, terminal.operation_id, record.metadata["workload_id"],
        (terminal.sequence + 1, None), (terminal.event_hash,), terminal.event_hash, True)
    assert "[refused," in line and "WITHHELD" not in line

@pytest.mark.parametrize(("key", "value"), [
    ("path", "src/agent_rocko/model_provider.py"),
    ("path", r"E:\AgentRocko\docs\my_notes\bugs.md"),
    ("folder", "src/ordinarylowercasefoldername/docs"),
    ("folder", r"E:\AgentRocko\docs\my_notes"),
    ("name", "application_workspace_search_files"),
    ("id", "chat-turn-12345"), ("id", "task-check-history"), ("query", "Find the earlier tool call, please."),
    ("offset", 42), ("ratio", 1.25), ("active", True),
])
def test_argument_preview_shows_ordinary_values(key, value):
    from agent_rocko.operation_debug_log import bounded_tool_arguments
    assert json.loads(bounded_tool_arguments({key: value})) == {key: value}


@pytest.mark.parametrize("token", [
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.fakeSignature",
    "sk-this_would_otherwise_look_like_a_name",
    ("aQ2x" * 4) + "/+" + ("7bYz" * 5) + "42",
    "abcde12345" * 4, "X" * 30,
])
def test_argument_preview_masks_credential_tokens_in_prose(token):
    from agent_rocko.operation_debug_log import bounded_tool_arguments
    assert json.loads(bounded_tool_arguments({"query": "look for " + token})) == {
        "query": f"look for [{len(token)} chars]"}


def test_argument_preview_bounds_and_redaction():
    from agent_rocko.operation_debug_log import bounded_tool_arguments
    def preview(**args):
        return json.loads(bounded_tool_arguments(args))
    assert preview(url="https://user:pass@example.org/some/file?sig=private#fragment") == {
        "url": "https://example.org/some/file"}
    assert preview(query="Bearer private", password="private") == {
        "query": "Bearer [REDACTED]", "password": "[REDACTED]"}
    assert preview(value="a@b|c") == {"value": "[str, 5 chars]"}
    prose = "find the workspace " * 10
    assert preview(query=prose)["query"] == prose[:61] + "..."
    assert len(bounded_tool_arguments({str(i): prose for i in range(8)}).encode()) <= 240


def test_archive_failure_recalls_exact_delivered_message(tmp_path, monkeypatch):
    from agent_rocko.execution_archive_sources import ExecutionSourceReader
    from .test_mediated_context_rollover import _call, _registry, _request
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("Done.", ())])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, _registry(lambda *_: {"text": "HIDDEN" * 20000}))
    monkeypatch.setattr(runner, "_store_result_archive", lambda *_: None)
    monkeypatch.setattr(runner, "_tool_page_room", lambda *_: 0)
    receipt, = runner.run(_request()).tool_receipts
    terminal = env.event_store.read_event_by_hash(env.graph.stream_id, receipt.terminal_event_hash)
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    record = reader.resolve(terminal.stream_id, terminal.sequence)
    page = reader.recall(record, readable_capsule_ids=(record.metadata["capsule_id"],))
    visible = next(m.content for m in provider.requests[-1].messages if m.role == "tool")
    assert page["content"] == visible and "HIDDEN" not in visible


def test_followup_spends_no_room_on_references(tmp_path):
    from .test_mediated_context_rollover import _call, _registry, _request
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
    followup_limit = None
    class Provider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if self.requests and followup_limit is not None:
                assert len(encode_http_model_request(self.route, request)) <= followup_limit
            return super().execute(request, **kwargs)

    for enabled in (False, True):
        env = _environment(tmp_path / str(enabled))
        provider = Provider(env.binding.route, [("", (_call(1),)), ("Done.", ())])
        provider.context_tokens = 8192
        runner, _ = _turn_runner(env, provider, _registry(lambda *_: {"text": "e" * 5000}))
        base = _request()
        msg = ModelMessage("assistant", "old" + ("r" * 5000 if enabled else ""),
                           history_reference_start=3 if enabled else None)
        request = replace(base, messages=(*base.messages[:-1], msg, base.messages[-1]))
        assert runner.run(request).tool_call_count == 1
        assert msg in provider.requests[0].messages
        followup = provider.requests[-1]
        if not enabled:
            followup_limit = len(encode_http_model_request(provider.route, followup))
        assert canonical_history((msg,)) == (ModelMessage("assistant", "old"),)
        assert next(m.content for m in followup.messages if m.role == "assistant" and not m.tool_calls) == "old"
        assert any(m.role == "tool" for m in followup.messages)

def test_two_hundred_cached_calls_stop_at_available_slots(monkeypatch):
    from agent_rocko import chat_tool_history as history
    reads = []
    def plan(fabric, capsule, turn, answer_hash):
        return "stream", "operation", turn, (201, answer_hash), tuple(range(100))
    def reference(fabric, capsule, stream, op, turn, completed, hashes, digest, structured):
        reads.append((turn, digest))
        return "Host record for this turn: " + str(digest)
    monkeypatch.setattr(history, "_turn_plan", plan)
    monkeypatch.setattr(history, "_reference", reference)
    cache = history.ChatReferenceCache(None)
    events = [SimpleNamespace(event_type="chat.assistant.message", sequence=i, event_hash=str(i),
        event_id=str(i), correlation_id=str(i), payload={"content":str(i)}) for i in (1, 2)]
    messages = tuple(ModelMessage("assistant", event.correlation_id) for event in events)
    context = HarnessContextProjection(messages, ("1", "2"), {}, sum(map(_message_bytes, messages)))
    def project():
        projection, counts = project_tool_history(context, events, mode="references", cap=100000, target=None,
                                    lookup=lambda event: cache.lines("capsule", event, True))
        plain, _ = project_tool_history(projection, events, mode="off", cap=100000, target=None, lookup=None)
        assert plain == context
        return counts["tool_references"]
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CHAT_HISTORY_MAX_MESSAGES", 7)
    assert project() == 5 and reads == [("2", n) for n in range(5)]
    assert project() == 5 and len(reads) == 5
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CHAT_HISTORY_MAX_MESSAGES", 202)
    assert project() == 200 and len(reads) == 200
    assert project() == 200 and len(reads) == 200
