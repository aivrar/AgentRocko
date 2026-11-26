"""Reject observed length-limited responses before dispatching incomplete work."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelUsage
from agent_rocko.model_tool_contracts import ModelToolCall

from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner


@pytest.mark.parametrize(("content", "finish_reason", "expected_code"), [
    ("", "length", "output_budget_exhausted"),
    (" \n\t", "length", "output_budget_exhausted"),
    ("", "stop", "empty_response"),
])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_empty_final_diagnosis_retains_exact_observation_and_never_reexecutes(
    tmp_path, content, finish_reason, expected_code,
):
    environment = _environment(tmp_path)
    calls = []
    registry = _fixture_registry(lambda _context, args: calls.append(args["value"]) or {"value": args["value"]})

    class ObservedProvider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            if not result.tool_calls:
                return replace(result, finish_reason=finish_reason,
                               usage=ModelUsage(1995, request.max_output_tokens, 1995 + request.max_output_tokens))
            return result

    provider = ObservedProvider(environment.binding.route, [
        ("", (ModelToolCall("completed-read", "fixture_operation", {"value": 1}),)),
        (content, ()),
    ])
    request = ModelRequest("empty-output-budget", (ModelMessage("user", "Read once, then return an answer."),),
                           max_output_tokens=1024, stream=False)
    runner, _ = _turn_runner(environment, provider, registry, max_turns=2)
    with pytest.raises(ModelProviderError) as first_error:
        runner.run(request)
    assert first_error.value.code == expected_code
    if expected_code == "output_budget_exhausted":
        assert "output token limit" in str(first_error.value)
    events = runner._events(request.request_id)
    observations = [event for event in events if event.event_type == "mediated_model_turn.model_observed"]
    assert len(observations) == 2
    assert not any(event.event_type in {"mediated_model_turn.completed", "mediated_model_turn.model_failed"}
                   for event in events)
    final = observations[-1]
    artifact_path = environment.artifact_store.root / final.payload["result_artifact"]["relative_path"]
    retained_bytes = artifact_path.read_bytes()
    retained = json.loads(retained_bytes)
    assert retained["content"] == content and retained["tool_calls"] == []
    assert retained["finish_reason"] == finish_reason
    assert retained["usage"] == {"prompt_tokens": 1995, "completion_tokens": 1024, "total_tokens": 3019}
    assert hashlib.sha256(retained_bytes).hexdigest() == final.payload["result_sha256"]

    # Reconstruct a new runner, as a restart/resume would. Neither the completed
    # read nor either provider exchange may happen again to improve the answer.
    restarted, _ = _turn_runner(environment, provider, registry, max_turns=2)
    with pytest.raises(ModelProviderError) as repeated_error:
        restarted.run(request)
    assert repeated_error.value.code == expected_code
    assert len(provider.requests) == 2 and calls == [1]
    assert restarted._events(request.request_id) == events
    assert artifact_path.read_bytes() == retained_bytes


@pytest.mark.parametrize(("content", "tool_calls"), [
    ("", ()),
    ("This incomplete visible answer ends mid", ()),
    ("", (ModelToolCall("truncated-batch", "fixture_operation", {"value": 1}),)),
])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_length_limited_output_never_completes_or_dispatches_even_valid_calls(tmp_path, content, tool_calls):
    environment = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda _context, args: effects.append(args["value"]) or {"value": args["value"]})

    class TruncatedProvider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            return replace(super().execute(request, **kwargs), finish_reason="length")

    provider = TruncatedProvider(environment.binding.route, [(content, tool_calls)])
    request = ModelRequest("truncated-output", (ModelMessage("user", "Read, then answer."),),
                           max_output_tokens=1024, stream=True)
    runner, _ = _turn_runner(environment, provider, registry)
    streamed = []
    with pytest.raises(ModelProviderError) as error:
        runner.run(request, on_stream_event=streamed.append)
    assert error.value.code == "output_budget_exhausted"
    assert [event.delta for event in streamed if event.event_type == "content.delta"] == [content]
    events = runner._events(request.request_id)
    observed = [event for event in events if event.event_type == "mediated_model_turn.model_observed"]
    assert len(observed) == 1
    reference = observed[0].payload["result_artifact"]
    path = environment.artifact_store.root / reference["relative_path"]
    raw = path.read_bytes()
    retained = json.loads(raw)
    assert hashlib.sha256(raw).hexdigest() == observed[0].payload["result_sha256"]
    assert retained["content"] == content and retained["finish_reason"] == "length"
    assert retained["tool_calls"] == [call.as_dict() for call in tool_calls]
    all_events = environment.event_store.read_stream(environment.graph.stream_id)
    assert not any(event.event_type.startswith("mediated_tool.")
                   or event.event_type == "mediated_model_turn.completed" for event in all_events)

    restarted, _ = _turn_runner(environment, provider, registry)
    with pytest.raises(ModelProviderError) as repeated:
        restarted.run(request)
    assert repeated.value.code == "output_budget_exhausted"
    assert len(provider.requests) == 1 and effects == []
    assert environment.event_store.read_stream(environment.graph.stream_id) == all_events
    assert path.read_bytes() == raw


@pytest.mark.parametrize("truncated_turn", [1, 2])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_legacy_completed_truncation_never_requalifies_or_repeats_historical_effects(tmp_path, truncated_turn):
    environment = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda _context, args: effects.append(args["value"]) or {"value": args["value"]})

    class LegacyProvider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            return replace(result, finish_reason="length") if len(self.requests) == truncated_turn else result

    provider = LegacyProvider(environment.binding.route, [
        ("", (ModelToolCall("historical-read", "fixture_operation", {"value": 1}),)),
        ("A visible answer accepted by the old code.", ()),
    ])
    request = ModelRequest("legacy-truncated-completion", (ModelMessage("user", "Read, then answer."),),
                           max_output_tokens=1024, stream=False)
    legacy, _ = _turn_runner(environment, provider, registry)
    # Reproduce pre-fix behavior through the real journal/artifact/effect paths;
    # only the new finish-reason acceptance guard is absent in this fixture.
    legacy._require_complete_result = lambda _result: None
    legacy.run(request)
    events = environment.event_store.read_stream(environment.graph.stream_id)
    completed = next(event for event in events if event.event_type == "mediated_model_turn.completed")
    path = environment.artifact_store.root / completed.payload["outcome_artifact"]["relative_path"]
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == completed.payload["outcome_sha256"]

    restarted, _ = _turn_runner(environment, provider, registry)
    with pytest.raises(ModelProviderError) as error:
        restarted.run(request)
    assert error.value.code == "output_budget_exhausted"
    assert len(provider.requests) == 2 and effects == [1]
    assert environment.event_store.read_stream(environment.graph.stream_id) == events
    assert path.read_bytes() == raw


@pytest.mark.parametrize("first", ["thinking", "tool", "parser"])
@pytest.mark.parametrize("second", ["answer", "empty"])
def test_chat_retry_fits_hosted_limit_and_replays_without_tools(tmp_path, first, second):
    env, governor = _quota_environment(tmp_path, 100000)
    env = replace(env, binding=replace(env.binding, route=replace(env.binding.route, privacy="remote_allowed")))
    effects = []
    registry = _fixture_registry(lambda context, args: effects.append(args))
    class Provider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            return replace(result, finish_reason="length", usage=ModelUsage(10, 50, 60), reasoning_tokens=50)
    first_reply = {"thinking": ("", ()), "tool": ("fragment", (ModelToolCall("cut", "fixture_operation", {"value": 1}),)),
                   "parser": ModelProviderError("output_budget_exhausted", "incomplete tool call")}[first]
    provider = Provider(env.binding.route, [first_reply, ("some text" if second == "answer" else "", ())])
    provider.context_tokens, provider.model_output_tokens = 65536, 3000
    request = ModelRequest("chat-retry", (ModelMessage("user", "Answer"),), max_output_tokens=1000)
    runner, _ = _turn_runner(env, provider, registry)
    runner.chat_reply = True
    runner.retry_governor = governor
    for replay in (False, True):
        if second == "answer":
            outcome = runner.run(request)
            assert outcome.replayed == replay and outcome.final_result.chat_limit_tokens == 3000
            assert outcome.final_result.content == "some text" and outcome.final_result.finish_reason == "length"
        else:
            with pytest.raises(ModelProviderError, match="3000 reply tokens") as failed:
                runner.run(request)
            assert "Chat output limit" in str(failed.value)
            if not replay:
                assert "50 thinking tokens" in str(failed.value)
    assert [r.max_output_tokens for r in provider.requests] == [1000, 3000] and effects == []


@pytest.mark.parametrize("character", [chr(0x1f680), "\x01"])
def test_large_chat_observation_and_outcome_keep_full_text(tmp_path, character):
    from agent_rocko.mediated_model_tools import read_chat_outcome
    env = _environment(tmp_path)
    text = character * (1024 * 1024)
    provider = _ScriptedProvider(env.binding.route, [(text, ())])
    runner, _ = _turn_runner(env, provider)
    runner.chat_reply = True
    request = ModelRequest("large-mediated", (ModelMessage("user", "Answer"),))
    assert runner.run(request).final_result.content == text
    replay = runner.run(request)
    assert replay.replayed and replay.final_result.content == text and len(provider.requests) == 1
    final = next(e for e in runner._events(request.request_id) if e.event_type == "mediated_model_turn.completed")
    assert read_chat_outcome(final, env.artifact_store, env.event_store, legacy_bound=1024**2).final_result.content == text


def test_json_required_partial_at_the_recorded_cap_fails_without_retry(tmp_path):
    env = _environment(tmp_path)
    class Provider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            return replace(result, finish_reason="length", usage=ModelUsage(10, 50, 60), reasoning_tokens=25)
    provider = Provider(env.binding.route, [('{"answer":', ())])
    provider.context_tokens, provider.model_output_tokens = 65536, 1000
    request = ModelRequest("json-limit", (ModelMessage("user", "Answer"),), max_output_tokens=1000,
                           require_json_object=True)
    runner, _ = _turn_runner(env, provider)
    runner.chat_reply = True
    with pytest.raises(ModelProviderError, match="1000 reply tokens") as caught:
        runner.run(request)
    assert "25 thinking tokens" in str(caught.value) and "Chat output limit" in str(caught.value)
    assert len(provider.requests) == 1


def _quota_environment(tmp_path, limit):
    from agent_rocko.global_resource_broker import GlobalResourceBroker
    from agent_rocko.global_resource_contracts import GLOBAL_RESOURCE_SCHEMA_VERSION, MAX_PROVIDER_QUOTA_WINDOW_NS, GlobalProviderQuotaLimit
    from agent_rocko.resource_governed_execution import HarnessResourceGovernor
    from .test_mediated_tool_execution import _budget, _vector
    budget = _budget()
    budget = replace(budget, total=replace(budget.total, provider_slots_by_provider={"worker.test": 2}))
    quota = GlobalProviderQuotaLimit(GLOBAL_RESOURCE_SCHEMA_VERSION, "worker.test", MAX_PROVIDER_QUOTA_WINDOW_NS, limit, 0)
    broker = GlobalResourceBroker(tmp_path / "broker.sqlite3", budget, provider_quota_limits={"worker.test": quota})
    governor = HarnessResourceGovernor(broker, owner_instance_id="capsule-tool-worker",
        phase_resources={phase: _vector(cpu=10, ram=1000, processes=1) for phase in ("chat", "worker", "reviewer")})
    return _environment(tmp_path, broker=broker, reserved_tokens=1500), governor


def test_mediated_retry_cannot_spend_quota_held_by_its_first_exchange(tmp_path):
    env, governor = _quota_environment(tmp_path, 1500)
    class Provider(_ScriptedProvider):
        def execute(self, request, **kwargs):
            return replace(super().execute(request, **kwargs), finish_reason="length",
                           usage=ModelUsage(10, 50, 60), reasoning_tokens=50)
    provider = Provider(env.binding.route, [("", ())])
    provider.context_tokens, provider.model_output_tokens = 65536, 3000
    runner, _ = _turn_runner(env, provider)
    runner.chat_reply, runner.retry_governor = True, governor
    request = ModelRequest("quota-denial", (ModelMessage("user", "Answer"),), max_output_tokens=1000)
    with pytest.raises(ModelProviderError, match="1000 reply tokens") as caught:
        runner.run(request)
    assert "50 thinking tokens" in str(caught.value) and "Chat output limit" in str(caught.value)
    assert len(provider.requests) == 1 and caught.value.__cause__.code == "resource_not_admitted"
    assert env.broker.snapshot()["provider_quota_reservation_count"] == 1


def test_retry_room_propagates_counter_stop_to_saved_turn(tmp_path, monkeypatch):
    from threading import Event
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.model_context_budget import CountedRequestBudget
    from agent_rocko.model_provider import ModelExecutionCancelled
    from .test_model_harness_runtime import _runtime, _session
    runtime, _, _ = _runtime(tmp_path / "session", [])
    env = _environment(tmp_path / "tools")
    env = replace(env, binding=replace(env.binding, route=replace(env.binding.route, privacy="remote_allowed")))
    provider = _ScriptedProvider(env.binding.route, [("", ())])
    provider.context_tokens = 65536
    execute = provider.execute
    monkeypatch.setattr(provider, "execute", lambda req, **kw: replace(execute(req, **kw), finish_reason="length"))
    runner, _ = _turn_runner(env, provider)
    runner.chat_reply = True
    stop = Event()
    counter = CountedRequestBudget(provider, cancellation=stop)
    room = runner._reply_room
    def stopped_room(request, budget):
        stop.set()
        return room(request, counter)
    monkeypatch.setattr(runner, "_reply_room", stopped_room)
    with pytest.raises(ModelExecutionCancelled):
        runtime.chat(_session(), request_id="counter-stop", prompt="Answer",
                     model_execution=lambda req, binding, **kw: runner.run(req).final_result)
    events = runtime.store.read_correlation(session_stream_id(_session()), "counter-stop")
    assert [event.event_type for event in events[-2:]] == ["model.execution.cancelled", "chat.turn.cancelled"]
    assert len(provider.requests) == 1


@pytest.mark.parametrize("outcome_write_recovers", [False, True])
def test_full_artifact_store_retains_mediated_preview_and_receipts(tmp_path, monkeypatch, outcome_write_recovers):
    env = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda ctx, args: effects.append(1) or {"value": 1})
    text = "a" * 60000
    provider = _ScriptedProvider(env.binding.route, [
        ("", (ModelToolCall("read", "fixture_operation", {"value": 1}),)), (text, ())])
    runner, _ = _turn_runner(env, provider, registry)
    runner.chat_reply = True
    put = env.artifact_store.put_bytes
    def full(data, *, media_type):
        if len(provider.requests) >= 2 and not (outcome_write_recovers and "tool-outcome" in media_type):
            raise OSError("artifact store full")
        return put(data, media_type=media_type)
    monkeypatch.setattr(env.artifact_store, "put_bytes", full)
    request = ModelRequest("full-store", (ModelMessage("user", "Answer"),))
    result = runner.run(request)
    replay = runner.run(request)
    assert "The full text could not be kept." in result.final_result.content
    assert replay.final_result == result.final_result and replay.tool_receipts == result.tool_receipts
    assert replay.final_result.chat_archive_failed and result.final_result.chat_archive_failed
    assert replay.replayed and len(provider.requests) == 2 and effects == [1]
