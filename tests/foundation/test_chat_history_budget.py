"""Exercise chat preparation, verified history, replay and both model-choice boundaries."""
from math import ceil

import pytest

from agent_rocko.chat_history_budget import chat_window_status, checkpoint_bytes, saved_history_budget
from agent_rocko.endpoint_configuration_service import handle_endpoint_configuration
from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.harness_context import _message_bytes
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.harness_settings import defaults, normalize_settings
from agent_rocko.harness_settings_live import restart_fields
from agent_rocko.model_harness_runtime import HarnessChatExecutionPaused
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_route_switching import selection_status
from .test_context_checkpoint import _append, _session as checkpoint_session
from .test_endpoint_configuration_service import context, manager, route, save
from .test_model_harness_runtime import _runtime, _session
from .test_model_route_switching import setup, choose
from .test_priority_context_recovery import _accepted
from .test_settings_live import saved
from .test_workflow_notification_runtime import NotificationHost


@pytest.mark.parametrize("setting", ["auto", "economy", 100_000])
@pytest.mark.parametrize("window", [16_384, 200_000, 1_000_000])
@pytest.mark.parametrize("offset", [-1, 0])
def test_budget_and_actual_checkpoint_boundary(tmp_path, window, setting, offset):
    runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = window
    projector = runtime._chat_context_projector(worker, phase="chat", system_context=None,
                                               history_budget=setting, max_output_tokens=512)
    overhead = runtime._routed_prompt("chat", worker, ()).encoded_bytes
    schema = min(192 * 1024, max(4096, int(window * 3 * .14)))
    room = (window - 1024) * 3 - overhead - schema
    old = min(room, 256 * 1024)
    if setting == "economy" or (setting == "auto" and room * 3 // 5 <= old):
        cap, target = old, 192 * 1024
    else:
        cap = min(room, (768 * 1024 - overhead - schema - 847) * 3 // 5, room * 3 // 5 if setting == "auto" else setting * 3)
        target = cap * 3 // 4
    assert (projector.max_bytes, projector.working_target_bytes) == (cap, target)
    trigger = ceil(min(cap, target) * .75)
    assert checkpoint_bytes(cap, target) == trigger
    # A one-byte change at exactly this size must change the real checkpoint decision.
    stream = session_stream_id(checkpoint_session())
    current_size = _message_bytes(ModelMessage("user", "x"))
    remaining = trigger + offset - current_size
    index = 0
    while remaining:
        size = min(40_000, remaining)
        if 0 < remaining - size < 100:
            size -= 100
        content = "a" * (size - _message_bytes(ModelMessage("assistant", "a")) + 1)
        _append(runtime.store, index=index, event_type="chat.assistant.message", content=content)
        remaining -= size
        index += 1
    _accepted(runtime.store, "current", "x")
    corpus = runtime.store.read_stream(stream)
    assert projector(corpus).projected_bytes == trigger + offset
    projector.project_chat(corpus, session=checkpoint_session(), request_id="current", working_target_bytes=target)
    assert bool(runtime.store.read_stream_events_by_type(stream, "context.checkpoint.committed", limit=1)) == (offset == 0)


@pytest.mark.parametrize("setting", ["auto", "economy", 16385])
def test_saved_live_budget(saved, setting):
    assert saved_history_budget() == "auto"
    settings = saved.save(chat_history_budget=setting)["settings"]
    assert saved_history_budget() == setting
    assert "chat_history_budget" not in restart_fields(defaults(), settings)


@pytest.mark.parametrize("bad", [True, False, 0, 1, 2047, -3, 3.4, None, "8192", "large"])
def test_setting_is_validated(bad):
    with pytest.raises(ValueError, match="history budget"):
        normalize_settings({**defaults(), "chat_history_budget": bad})


@pytest.mark.parametrize("notification", [False, True])
def test_resume_keeps_route_ratio_setting_and_projection(tmp_path, monkeypatch, notification):
    runtime, worker, _ = _runtime(tmp_path, [HarnessChatExecutionPaused("approval", "Waiting", {}), "done"])
    worker.context_tokens = 200_000
    monkeypatch.setenv("AR_HARNESS_CHAT_HISTORY_BUDGET", "50000")
    monkeypatch.setattr("agent_rocko.model_context_budget.route_bytes_per_token", lambda *_: 2.5)
    host = NotificationHost(runtime, worker) if notification else None
    call = host.call if host else lambda: runtime.chat(_session(), request_id="pause", prompt="Hello")
    with pytest.raises(HarnessChatExecutionPaused):
        call()
    session = host.session if host else _session()
    bound = runtime.store.read_stream_events_by_type(session_stream_id(session), "model.execution.routing-bound", limit=1)[0]
    budget = bound.payload["context_budget"]
    assert (budget["chat_history_budget"], budget["bytes_per_token"], budget["history_ceiling_bytes"],
            budget["working_target_bytes"]) == (50000, 2.5, 125000, 93750)
    monkeypatch.setattr("agent_rocko.model_harness_runtime.saved_history_budget", lambda: pytest.fail("live resume read"))
    monkeypatch.setattr("agent_rocko.model_context_budget.route_bytes_per_token", lambda *_: 1.5)
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
    from agent_rocko.model_request_context import route_bytes_per_token
    dispatch = worker.execute
    def dispatch_with_saved_ratio(request, **kwargs):
        assert route_bytes_per_token(worker.route) == 2.5
        return dispatch(request, **kwargs)
    monkeypatch.setattr(worker, "execute", dispatch_with_saved_ratio)
    caps = []
    project = CheckpointAwareContextProjector.__call__
    def observe(projector, events):
        caps.append((projector.max_bytes, projector.working_target_bytes))
        return project(projector, events)
    monkeypatch.setattr(CheckpointAwareContextProjector, "__call__", observe)
    assert call().status == "completed"
    assert worker.requests[0] == worker.requests[1]
    assert caps == [(125000, 93750)]


@pytest.mark.parametrize("rate", [1.5, 1.75, 2.55, 3, 3.6])
def test_minimum_matches_real_projector_and_failure(tmp_path, monkeypatch, rate):
    runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = 8192
    monkeypatch.setattr("agent_rocko.model_context_budget.route_bytes_per_token", lambda *_: rate)
    fit = chat_window_status(worker)
    worker.context_tokens = fit["minimum_chat_tokens"] - 1
    with pytest.raises(ModelProviderError) as exc:
        runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=512)
    assert exc.value.chat_window_message == f"This model has {worker.context_tokens:,} tokens, chat needs about {worker.context_tokens+1:,}."
    worker.context_tokens += 1
    assert runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=512).max_bytes >= 1024
    assert not worker.requests


def test_picker_refuses_narrow_route(tmp_path):
    fabric, a, b, routes = setup(tmp_path)
    routes[1]["context_tokens"] = 8192
    row = selection_status(fabric, "rocko")["routes"][1]
    assert row["chat_window_tokens"] == 8192 and row["minimum_chat_tokens"] > 8192
    with pytest.raises(ValueError, match="has 8,192 tokens, chat needs about") as exc:
        choose(fabric, "endpoint:b", "too-small")
    assert str(exc.value) == row["chat_window_message"]
    assert fabric._retained_capsule("rocko").model_route_ref is None


def test_connection_can_be_saved_but_not_promoted(tmp_path):
    m = manager(tmp_path)
    assert save(m, [route(context_tokens=8192)])["saved"]["revision"] == 1
    snapshot = m.harness_settings.snapshot()
    with pytest.raises(ApplicationServiceError, match="has 8,192 tokens, chat needs about") as exc:
        handle_endpoint_configuration(m, context(), {"action":"endpoints.harness_save",
            "settings":{**snapshot["settings"], "primary_route_ref":"endpoint:example"},
            "expected_revision":snapshot["revision"], "command_id":"select-small"})
    assert exc.value.code == "models.endpoints.chat_window"
    assert m.harness_settings.snapshot() == snapshot
    assert len(m.store.snapshot()["routes"]) == 1

@pytest.mark.parametrize("master, window, expected_cap", [
    # The large windows hit the 3/5 wire allowance. At the crossover, token room binds first.
    (False, 1_000_000, 341396), (True, 1_000_000, 338964),
    (False, 169361, 415430), (True, 169933, 412853),
])
def test_full_verified_history_at_wire_limit(tmp_path, master, window, expected_cap):
    role = None
    if master:
        from .test_orchestrator_fabric import _capacity_fabric
        fabric, worker = _capacity_fabric(tmp_path)
        runtime = fabric.harness.runtime
        role = fabric._capsule_system_context(fabric._retained_capsule("rocko"))
    else:
        runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = window
    # The adaptive rule and the increasing schema reservation meet at a smaller window.
    adaptive = window < 1_000_000
    content = '"' * 28000 if adaptive else "x"
    size = _message_bytes(ModelMessage("user", content))
    recent = size * (4 if adaptive else 1)
    proj = runtime._chat_context_projector(worker, phase="chat", system_context=role,
        max_output_tokens=1 if adaptive else 32768, recent_input_bytes=recent)
    assert proj.max_bytes == expected_cap
    remaining, index = proj.max_bytes - recent, 0
    group = "pinned-turns" if adaptive else None
    if adaptive:
        for _ in range(3):
            _append(runtime.store, index=index, event_type="chat.user.message", content=content, context_group_id=group)
            index += 1
    # Exact pinned constraints make the soft checkpoint infeasible, so real projection
    # keeps the valid original, right up to the hard cap.
    overhead = _message_bytes(ModelMessage("user", "Exact user constraint:\nx")) - 1
    while remaining:
        amount = min(40_000, remaining)
        if 0 < remaining - amount < 200:
            amount -= 200
        _append(runtime.store, index=index, event_type="operation.constraint.accepted", content="c" * (amount - overhead), context_group_id=group)
        remaining -= amount
        index += 1
    if not adaptive:
        for offset in range(4):
            _append(runtime.store, index=index + offset, event_type="fixture.bookkeeping", content="b" * 50_000)
    _accepted(runtime.store, "full", content)
    stream = session_stream_id(checkpoint_session())
    old = runtime.context_checkpoint_store.read_chat_window(stream)
    assert old.truncated == (not adaptive)
    events, read_bytes = runtime._history_for_projector(stream, old, proj)
    assert not events.truncated
    if not adaptive:
        assert read_bytes == 2 * proj.max_bytes
    projection = proj.project_chat(events, session=checkpoint_session(), request_id="full",
                                   working_target_bytes=proj.working_target_bytes)
    routed = runtime._routed_prompt("chat", worker, projection.messages, system_context=role)
    assert projection.projected_bytes == proj.max_bytes and routed.encoded_bytes <= 768 * 1024

    if master and not adaptive:
        _run_large_tool_batch(tmp_path, routed.messages)


def _run_large_tool_batch(tmp_path, messages):
    from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
    from agent_rocko.model_provider import ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.model_request_context import encode_http_model_request
    from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner

    env = _environment(tmp_path / "tools")
    calls = tuple(ModelToolCall(f"bulk-{i}", "fixture_operation", {"text": str(i) * 56000}) for i in range(6))
    provider = _ScriptedProvider(env.binding.route, [("", calls), ("Done.", ())])
    provider.context_tokens = 1_000_000
    handled = []
    registry = MediatedToolRegistry()
    def handle(_ctx, args):
        handled.append(len(args["text"]))
        return {"bytes": len(args["text"])}
    registry.register(MediatedToolDefinition(tool_id="fixture.operation", version="1.0.0",
        description="Measure fixture text.", category="fixture", effect="read_only",
        required_authorities=("repository.read", "tool.invoke"), required_skill_ids=("repository.tool-inspect",),
        approval_required=False, max_result_bytes=1024,
        argument_schema={"type":"object", "additionalProperties":False, "properties":{"text":{"type":"string"}},
                         "required":["text"]}), handle)
    registry.seal()
    runner, _ = _turn_runner(env, provider, registry)
    runner.chat_reply = True
    result = runner.run(ModelRequest("full", messages, max_output_tokens=32768, stream=False))
    assert result.tool_call_count == 6 and handled == [56000] * 6
    assert len(provider.requests) == 2 and any(m.tool_calls == calls for m in provider.requests[1].messages)
    assert len(encode_http_model_request(provider.route, provider.requests[1])) <= 1024 * 1024


@pytest.mark.parametrize("kind", ["local", "cli"])
def test_narrow_primary_setup_refused_without_loading(tmp_path, kind):
    from .test_managed_local_primary import settings as local_settings
    settings = local_settings() if kind == "local" else defaults()
    if kind == "local":
        settings["primary_local_setup"]["context_tokens"] = 8192
    else:
        settings["cli"]["worker"] = dict(transport="codex_cli", model="configured-default", reasoning_effort="",
                                         context_tokens=8192, capacity=1)
    m = manager(tmp_path)
    with pytest.raises(ApplicationServiceError, match="has 8,192 tokens, chat needs about"):
        handle_endpoint_configuration(m, context(), {"action":"endpoints.harness_save", "settings":settings,
            "expected_revision":0, "command_id":"small-primary"})
    assert m.harness_settings.snapshot()["revision"] == 0


def test_live_read_and_unsaved_field_via_the_settings_service(tmp_path, saved):
    m = manager(tmp_path)
    status = handle_endpoint_configuration(m, context(), {"action":"endpoints.status"})["harness"]
    assert "chat_history_budget" in status["unsaved_fields"]
    with pytest.raises(ApplicationServiceError, match="at least 2,048 tokens"):
        handle_endpoint_configuration(m, context(), {"action":"endpoints.harness_save",
            "settings":{**status["saved"]["settings"], "chat_history_budget":2047},
            "expected_revision":status["saved"]["revision"], "command_id":"too-little-history"})
    handle_endpoint_configuration(m, context(), {"action":"endpoints.harness_save",
        "settings":{**status["saved"]["settings"], "chat_history_budget":"economy"},
        "expected_revision":status["saved"]["revision"], "command_id":"economy"})
    assert saved_history_budget() == "economy"
    assert "chat_history_budget" not in m.status()["harness"]["unsaved_fields"]

def test_picker_accepts_small_qualified_local_when_its_tokenizer_fits(tmp_path):
    from .test_small_local_chat_projection import local
    runtime, worker = local(tmp_path, 3500)
    fit = chat_window_status(worker)
    assert fit["chat_window_message"] is None and "may be too small for chat" in fit["chat_window_caution"]
    fabric, _, _, routes = setup(tmp_path / "picker")
    fabric.model_route_execution_resolver.chat_window_executor = lambda row, capsule_id: worker
    rows = selection_status(fabric, "rocko")["routes"]
    assert rows[1]["chat_window_caution"] and choose(fabric, routes[1]["route_ref"])["selected_route_ref"] == routes[1]["route_ref"]
    assert worker.counted == []
    assert runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=512).max_bytes >= 1024
    assert not worker.requests


def test_calibrated_auto_output_uses_frozen_ratio(tmp_path):
    from agent_rocko.model_context_budget import context_limits
    runtime, worker, _ = _runtime(tmp_path, [])
    worker.context_tokens = 20000
    limits = context_limits(worker)._replace(bytes_per_token=1.75)
    kwargs = dict(phase="chat", system_context=None, max_output_tokens=512, limits=limits)
    capacity = runtime._chat_context_projector(worker, **kwargs).max_bytes
    expected = 512 + int((capacity - 4096) / 1.75)
    assert 512 < expected < 2048
    assert runtime._chat_output_ceiling(worker, system_context=None, retained_events=(), limits=limits) == expected

def test_cli_picker_reads_budgets_without_constructing_an_adapter(tmp_path):
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    fabric, _, _, _ = setup(tmp_path)
    resolver = ProductionModelRouteExecutionResolver(None, None)
    resolver.cli_routes = GatewayCliRoutes(tmp_path, installed=lambda _: True,
        adapter_factory=lambda *_: pytest.fail("picker initialized a CLI adapter"))
    fabric.model_route_execution_resolver = resolver
    rows = selection_status(fabric, "rocko")["routes"]
    assert len(rows) == 4
    assert all(row["chat_window_tokens"] == 32768 and row["minimum_chat_tokens"] > 8192 for row in rows)

@pytest.mark.parametrize("reply", [256, 4096])
def test_saved_reply_boundary_uses_real_preparation(tmp_path, saved, reply):
    runtime, worker, _ = _runtime(tmp_path, [])
    saved.save(chat_max_output_tokens=reply)
    minimum = chat_window_status(worker)["minimum_chat_tokens"]
    for window in (minimum - 1, minimum):
        worker.context_tokens = window
        fit = chat_window_status(worker)
        output = runtime._chat_output_ceiling(worker, system_context=None, retained_events=())
        assert output == reply
        if window < minimum:
            with pytest.raises(ModelProviderError) as error:
                runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=output)
            assert error.value.chat_window_message == fit["chat_window_message"]
        else:
            assert fit["chat_window_message"] is None
            assert runtime._chat_context_projector(worker, phase="chat", system_context=None, max_output_tokens=output).max_bytes >= 1024


def test_grandfathered_tiny_budget_retains_required_input(tmp_path, monkeypatch):
    runtime, worker, _ = _runtime(tmp_path, ["done"])
    worker.context_tokens = 200_000
    monkeypatch.setenv("AR_HARNESS_CHAT_HISTORY_BUDGET", "1")
    runtime._ensure_session(_session())
    grouped = "earlier evidence" * 900
    _append(runtime.store, index=1, event_type="operation.constraint.accepted", content="keep evidence", context_group_id="evidence")
    _append(runtime.store, index=2, event_type="chat.assistant.message", content=grouped, context_group_id="evidence")
    prompt = "large mandatory input" * 700
    assert runtime.chat(_session(), request_id="tiny-history", prompt=prompt).status == "completed"
    receipt = runtime.store.read_stream_events_by_type(session_stream_id(_session()), "model.execution.routing-bound", limit=1)[0]
    budget = receipt.payload["context_budget"]
    assert budget["history_minimum_applied"] and budget["history_ceiling_bytes"] >= len(prompt)
    assert {prompt, grouped} <= {m.content for m in worker.requests[0].messages}


@pytest.mark.parametrize("event_limit", [2048, 3071])
def test_bound_history_survives_appends_at_the_event_limit(tmp_path, event_limit):
    from agent_rocko.harness_event_store import HarnessEventSpec
    runtime, worker, _ = _runtime(tmp_path, [HarnessChatExecutionPaused("approval", "Waiting", {}), "done"])
    worker.context_tokens = 16384 if event_limit == 2048 else 262888
    runtime.chat_max_output_tokens = 512
    stream = session_stream_id(_session())
    runtime._ensure_session(_session())
    def append_rows(name, specs):
        runtime.store.append_command(command_id=name, command={"fixture": name}, stream_id=stream,
            stream_kind="session", session=_session(), operation_id=None, correlation_id=name, events=tuple(specs))
    # The first and last assistant messages differ, so the index pin cannot rescue the oldest.
    append_rows("messages", [HarnessEventSpec("chat.assistant.message", {"content": text}) for text in ("boundary message", "recent message")])
    chunks = (event_limit + 31) // 32
    for i in range(chunks):
        count = event_limit - 7 - 32 * (chunks - 1) if i == chunks - 1 else 32
        append_rows(f"noise-{i}", [HarnessEventSpec("fixture.bookkeeping", {}) for _ in range(count)])
    call = lambda: runtime.chat(_session(), request_id="boundary-turn", prompt="Hello")
    with pytest.raises(HarnessChatExecutionPaused):
        call()
    assert any(m.content == "boundary message" for m in worker.requests[0].messages)
    append_rows("more-bookkeeping", [HarnessEventSpec("fixture.bookkeeping", {}) for _ in range(16)])
    receipt = runtime.store.read_stream_events_by_type(stream, "model.execution.routing-bound", limit=1)[0]
    read_bytes = receipt.payload["context_budget"]["history_read_bytes"]
    assert min(3072, 2048 * read_bytes // (512 * 1024)) == event_limit
    current = runtime.context_checkpoint_store.read_chat_window(stream, max_bytes=read_bytes)
    assert not any(e.payload.get("content") == "boundary message" for e in current)
    assert call().status == "completed" and worker.requests[0] == worker.requests[1]


def test_chat_resume_refuses_another_correlations_message(tmp_path):
    from agent_rocko.model_harness_runtime import IndeterminateModelAttempt
    runtime, worker, _ = _runtime(tmp_path, [HarnessChatExecutionPaused("approval", "Waiting", {}), "done"])
    session = _session()
    with pytest.raises(HarnessChatExecutionPaused):
        runtime.chat(session, request_id="paused", prompt="Hello")
    _append(runtime.store, index=1, event_type="chat.assistant.message", content="Another turn's message")
    before = runtime.store.read_stream(session_stream_id(session))
    with pytest.raises(IndeterminateModelAttempt):
        runtime.chat(session, request_id="paused", prompt="Hello")
    assert len(worker.requests) == 1
    assert runtime.store.read_stream(session_stream_id(session)) == before


def test_backup_skips_a_route_too_small_for_saved_reply(tmp_path, saved):
    from .test_chat_model_backup import answering, host, capsule
    rows = [("endpoint:first", answering("provider.first", "a"), {}),
            ("endpoint:small", answering("provider.small", "b"), {"context_tokens":32768}),
            ("endpoint:large", answering("provider.large", "c"), {})]
    fabric = host(tmp_path, rows)
    saved.save(chat_max_output_tokens=32768)
    facts = {}
    chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref="endpoint:first",
        tried={"provider.first"}, money=True, facts=facts)
    assert chosen["route_ref"] == "endpoint:large"
    assert "is too small" in facts["context_refused"][0]["line"]


def test_custom_checkpoint_projector_obeys_wire_share_with_unknown_window(tmp_path):
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
    from agent_rocko.mediated_model_tools import CHAT_HISTORY_MAX_MESSAGES, mediated_tool_schema_reservation_bytes
    from agent_rocko.harness_routing import MAX_ROUTED_PROMPT_BYTES
    runtime, worker, _ = _runtime(tmp_path, [])
    runtime._adaptive_history = False
    runtime.context_projector = CheckpointAwareContextProjector(runtime.context_checkpoint_store, max_bytes=700000)
    worker.context_tokens = None
    options = dict(phase="chat", system_context=None, max_output_tokens=512)
    wire = MAX_ROUTED_PROMPT_BYTES - runtime._routed_prompt("chat", worker, ()).encoded_bytes - CHAT_HISTORY_MAX_MESSAGES
    tools = mediated_tool_schema_reservation_bytes(worker, max_output_tokens=512)
    for setting in ("auto", 700000):
        assert runtime._chat_context_projector(worker, history_budget=setting, **options).max_bytes == (wire - tools) * 3 // 5
    assert runtime._chat_context_projector(worker, history_budget="economy", **options).max_bytes == 700000
