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
