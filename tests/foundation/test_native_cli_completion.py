"""Native machine output must prove completion before it can request effects."""
import json
import sys
from dataclasses import replace

import pytest

import agent_rocko.native_cli_provider as native
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.harness_routing import default_harness_routing_policy

from .test_native_cli_provider import _captured
from .test_mediated_tool_execution import CORE_SYSTEM_PROMPT, _environment, _fixture_registry, _turn_runner


def _answer(text="final answer", **changes):
    return {"type": "item.completed", "item": {"type": "agent_message", "text": text}, **changes}


def _jsonl(events):
    return b"\n".join(json.dumps(event).encode() for event in events) + b"\n"


@pytest.mark.parametrize("events,code", [
    ([_answer()], "invalid_response"),
    ([_answer(type="item.started"), {"type": "turn.completed"}], "invalid_response"),
    ([{"type": "item.completed", "item": {"type": "reasoning", "text": "private-marker"}},
      {"type": "turn.completed"}], "invalid_response"),
    ([{"type": "item.completed", "item": {"type": "mcp_tool_call", "content": "private-marker"}},
      {"type": "turn.completed"}], "invalid_response"),
    ([_answer(), {"type": "turn.failed", "error": {"message": "private-marker"}}], "provider_failed"),
    ([_answer(), {"type": "error", "message": "private-marker"}, {"type": "turn.completed"}], "provider_failed"),
    ([{"type": "error", "message": "private-marker"}], "provider_failed"),
    ([{"type": "error"}, _answer()], "provider_failed"),
    ([{"type": "error"}, _answer(), {"type": "turn.failed"}], "provider_failed"),
    ([_answer(), {"type": "turn.completed"}, {"type": "error"}], "provider_failed"),
    ([{"type": "turn.completed"}, _answer()], "invalid_response"),
    ([_answer(), {"type": "turn.completed"}, {"type": "turn.completed"}], "invalid_response"),
    ([_answer(), {"type": "turn.completed"}, {"type": "turn.started"}], "invalid_response"),
    ([_answer(), {"type": "turn.completed", "status": "failed"}], "provider_failed"),
    ([_answer(), {"type": "turn.completed", "status": "cancelled"}], "provider_cancelled"),
])
def test_exit_zero_does_not_make_incomplete_or_failed_codex_output_successful(events, code):
    with pytest.raises(ModelProviderError) as caught:
        native._codex_result(_captured(_jsonl(events)), "configured")
    assert caught.value.code == code
    assert "private-marker" not in str(caught.value)


def test_only_completed_agent_text_supplies_codex_answer():
    events = [
        {"type": "turn.started"}, _answer("Working on it"),
        {"type": "item.completed", "item": {"type": "command_execution", "status": "failed", "exit_code": 1}},
        _answer("The command failed; no change was made."),
        {"type": "item.completed", "item": {"type": "reasoning", "text": "private-marker"}},
        {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}},
    ]
    result = native._codex_result(_captured(_jsonl(events)), "configured")
    assert result.content == "The command failed; no change was made."
    assert result.content_observed_monotonic_ns == 2_003_000
    assert result.usage.total_tokens == 15


def test_codex_transport_recovery_requires_fresh_answer_and_terminal_success():
    events = [
        {"type": "thread.started"}, {"type": "turn.started"}, _answer("stale"),
        {"type": "error", "message": "Reconnecting... private-marker"},
        {"type": "error", "message": "another diagnostic"},
        _answer("recovered answer"),
        {"type": "turn.completed", "usage": {"input_tokens": 12, "output_tokens": 3}},
    ]
    result = native._codex_result(_captured(_jsonl(events)), "configured")
    assert result.content == "recovered answer"
    assert result.usage.total_tokens == 15
    assert result.content_observed_monotonic_ns == 2_005_000


@pytest.mark.skipif(sys.platform != "linux", reason="Managed CLI process recovery requires Linux")
def test_recovered_codex_tool_request_executes_once_and_replays_saved_result(monkeypatch, tmp_path):
    environment = _environment(tmp_path)
    effects, launches = [], []
    registry = _fixture_registry(lambda _context, args: effects.append(args) or args)
    answers = [
        '{"type":"tool_calls","calls":[{"call_id":"recovered-call","name":"fixture_operation","arguments":{"value":1}}]}',
        '{"type":"assistant","content":"verified"}',
    ]

    def run(*args, **kwargs):
        answer = answers[len(launches)]
        launches.append(1)
        return _captured(_jsonl([
            {"type": "error", "message": "Reconnecting... private-marker"},
            _answer(answer), {"type": "turn.completed"},
        ]))

    monkeypatch.setattr(native, '_run_bounded_process', run)
    provider = native.CodexCliModelAdapter(
        executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    environment = replace(environment, binding=default_harness_routing_policy().bind(
        'operation.repository-tool.worker', provider.route, core_system_prompt=CORE_SYSTEM_PROMPT))
    request = ModelRequest('native-recovered-tool', (ModelMessage('user', 'Read once, then answer.'),),
                           max_output_tokens=1024, stream=False)
    runner, _ = _turn_runner(environment, provider, registry)
    outcome = runner.run(request)
    assert outcome.final_result.content == 'verified'
    rebuilt, _ = _turn_runner(environment, provider, registry)
    assert rebuilt.run(request).replayed
    assert effects == [{'value': 1}] and launches == [1, 1]


@pytest.mark.parametrize("adapter_type", [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
@pytest.mark.parametrize("content", [
    "",
    '{"type":"assistant","content":"unfinished"}',
    '{"type":"tool_calls","calls":[{"call_id":"limited","name":"fixture_operation","arguments":{"value":1}}]}',
    '{"type":"tool_calls","calls":[',
])
@pytest.mark.skipif(sys.platform != "linux", reason="Managed CLI process recovery requires Linux")
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_native_output_limit_retained_without_tool_dispatch_or_restart_replay(
    monkeypatch, tmp_path, adapter_type, content,
):
    environment = _environment(tmp_path)
    effects, launches = [], []
    registry = _fixture_registry(lambda _context, args: effects.append(args) or args)
    output = (_jsonl([_answer(content), {"type": "turn.completed", "finish_reason": "length"}])
              if adapter_type is native.CodexCliModelAdapter
              else json.dumps({"content": content, "stopReason": "length"}).encode())

    def run(*args, **kwargs):
        launches.append(1)
        return _captured(output)

    monkeypatch.setattr(native, "_run_bounded_process", run)
    provider = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    environment = replace(environment, binding=default_harness_routing_policy().bind(
        "operation.repository-tool.worker", provider.route, core_system_prompt=CORE_SYSTEM_PROMPT,
    ))
    request = ModelRequest("native-output-limit", (ModelMessage("user", "Read once, then answer."),),
                           max_output_tokens=1024, stream=False)
    runner, _ = _turn_runner(environment, provider, registry)
    for current in [runner, _turn_runner(environment, provider, registry)[0]]:
        with pytest.raises(ModelProviderError) as caught:
            current.run(request)
        assert caught.value.code == "output_budget_exhausted"
    assert launches == [1] and effects == []
    events = runner._events(request.request_id)
    observations = [e for e in events if e.event_type == "mediated_model_turn.model_observed"]
    assert len(observations) == 1
    raw = (environment.artifact_store.root / observations[0].payload["result_artifact"]["relative_path"]).read_bytes()
    saved = json.loads(raw)
    assert saved["content"] == content and saved["finish_reason"] == "length"
    assert saved["tool_calls"] == []
    assert not any(e.event_type.startswith("mediated_tool.") or e.event_type == "mediated_model_turn.completed"
                   for e in environment.event_store.read_stream(environment.graph.stream_id))


@pytest.mark.parametrize("finish", ["failed", "cancelled", "unknown-status"])
def test_structured_tool_output_cannot_overwrite_unsuccessful_finish(finish):
    parsed = native._ParsedCliResult('{"type":"assistant","content":"done"}', "configured", finish, None, 1)
    request = ModelRequest("native-finish", (ModelMessage("user", "Answer"),), tools=(
        ModelToolDefinition("fixture_operation", "Read one value", {
            "type": "object", "properties": {}, "required": [], "additionalProperties": False,
        }),
    ))
    with pytest.raises(ModelProviderError):
        native._normalized_native_tool_response(parsed, request)


@pytest.mark.parametrize("adapter_type", [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
@pytest.mark.parametrize("finish", ["max_turns", "unknown-status", "max_tokens", "refusal"])
@pytest.mark.parametrize("require_json", [False, True])
def test_no_tool_unknown_completion_is_not_a_successful_answer(
    monkeypatch, tmp_path, adapter_type, finish, require_json,
):
    content = '{"approved":true}'
    output = (_jsonl([_answer(content), {"type": "turn.completed", "finish_reason": finish}])
              if adapter_type is native.CodexCliModelAdapter
              else json.dumps({"content": content, "stopReason": finish}).encode())
    prompt_paths = []

    def run(command, **kwargs):
        if "--prompt-file" in command:
            from pathlib import Path
            prompt_paths.append(Path(command[command.index("--prompt-file") + 1]))
            assert prompt_paths[-1].is_file()
        return _captured(output, returncode=0)

    monkeypatch.setattr(native, "_run_bounded_process", run)
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    request = ModelRequest("native-unknown-no-tools", (ModelMessage("user", "Answer"),),
                           require_json_object=require_json, stream=False)
    with pytest.raises(ModelProviderError) as caught:
        adapter.execute(request)
    assert caught.value.code == "invalid_response"
    assert getattr(caught.value, "response_observation", None) is None
    assert all(not path.exists() for path in prompt_paths)
