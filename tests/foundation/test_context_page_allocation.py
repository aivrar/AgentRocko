"""Finite-context recall budgets include encoded pages, receipts and schemas."""
import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import READ_TOOL_NAME, ROLLOVER_EVENT, read_artifact, validate_projection
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def _setup(tmp_path, *, mixed=False, version=13, monkeypatch, context_tokens=8192):
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", version)
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or {"text": '\"\\\n?' * 7000})
    reads = tuple(ModelToolCall(f"read-{offset}", READ_TOOL_NAME,
                              {"result": 1, "offset": offset, "limit": 2048})
                  for offset in (0, 2048, 4096, 6144))
    calls = (*reads[:2], _call(2), *reads[2:]) if mixed else reads
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("", calls), ("done", ())])
    provider.context_tokens = context_tokens
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request("page-allocation"), messages=(
        ModelMessage("system", "Preserve all instructions. " + "x" * (6500 + (context_tokens - 8192) * 3)),
        ModelMessage("user", "Read the exact archived evidence and report.")), max_output_tokens=2048)
    return env, provider, registry, runner, request, effects, reads


@pytest.mark.parametrize("context_tokens", [8192, 16384])
@pytest.mark.parametrize("mixed", [False, True])
def test_pages_share_encoded_next_request_capacity_and_replay_exactly(tmp_path, monkeypatch, mixed, context_tokens):
    env, provider, registry, runner, request, effects, reads = _setup(tmp_path, mixed=mixed, monkeypatch=monkeypatch, context_tokens=context_tokens)
    outcome = runner.run(request)
    final = provider.requests[-1]
    pages = {message.tool_call_id: json.loads(message.content)["result"]
             for message in final.messages if message.role == "tool" and message.tool_call_id.startswith("read-")}
    assert set(pages) == {call.call_id for call in reads}
    assert any(len(page["text"]) < 2048 for page in pages.values())
    checkpoint = next(event for event in runner._events(request.request_id)
                      if event.event_type == ROLLOVER_EVENT)
    archived = validate_projection(env.artifact_store, checkpoint.payload, version=13)
    exact = json.loads(read_artifact(env.artifact_store, archived[1][0], version=13))["content"]
    for call in reads:
        page = pages[call.call_id]
        end = page["offset"] + len(page["text"])
        assert page["text"] == exact[page["offset"]:end]
        assert 0 < len(page["text"]) <= 2048
        assert page["next_offset"] == end
        assert page["complete"] is False
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context_tokens
    calls = [call.call_id for message in final.messages for call in message.tool_calls]
    assert [message.tool_call_id for message in final.messages if message.role == "tool"] == calls
    assert effects == ([1, 2] if mixed else [1])
    assert outcome.tool_call_count == (6 if mixed else 5)
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).replayed
    assert len(provider.requests) == 3


def test_legacy_policy_keeps_full_pages_and_the_original_capacity_failure(tmp_path, monkeypatch):
    _env, provider, _registry, runner, request, effects, _reads = _setup(
        tmp_path, monkeypatch=monkeypatch, version=12)
    with pytest.raises(ModelProviderError, match="latest exact reader response") as error:
        runner.run(request)
    assert error.value.code == "context_budget_exhausted"
    assert len(provider.requests) == 2 and effects == [1]


def test_restart_after_first_bounded_page_reuses_exact_receipt_without_repeating_other_tools(tmp_path, monkeypatch):
    from agent_rocko.mediated_tool_execution import MediatedToolExecutor
    env, provider, registry, runner, request, effects, _reads = _setup(tmp_path, mixed=True, monkeypatch=monkeypatch)
    original = MediatedToolExecutor.execute
    class Crash(BaseException):
        pass
    interrupted = False
    interrupted_hash = None
    def execute(self, invocation, *args, **kwargs):
        nonlocal interrupted, interrupted_hash
        outcome = original(self, invocation, *args, **kwargs)
        if invocation.tool_id == "context.read_tool_result" and not interrupted:
            interrupted = True
            interrupted_hash = outcome.receipt.terminal_event_hash
            raise Crash()
        return outcome
    monkeypatch.setattr(MediatedToolExecutor, "execute", execute)
    with pytest.raises(Crash):
        runner.run(request)
    assert effects == [1, 2] and len(provider.requests) == 2
    restarted, _ = _turn_runner(env, provider, registry)
    outcome = restarted.run(request)
    assert outcome.tool_call_count == 6 and effects == [1, 2] and len(provider.requests) == 3
    saved = next(receipt for receipt in outcome.tool_receipts if receipt.terminal_event_hash == interrupted_hash)
    assert saved.replayed
    assert len({receipt.terminal_event_hash for receipt in outcome.tool_receipts}) == 6


def test_invalid_archive_read_has_its_real_failure_reserved_before_valid_pages(tmp_path, monkeypatch):
    _env, provider, _registry, runner, request, _effects, _reads = _setup(tmp_path, monkeypatch=monkeypatch)
    text, calls = provider.responses[1]
    bad = ModelToolCall("missing-result", READ_TOOL_NAME, {"result": 64, "offset": 0, "limit": 2048})
    provider.responses[1] = (text, (*calls[:2], bad, *calls[2:]))
    outcome = runner.run(request)
    failed = next(message for message in provider.requests[-1].messages if message.tool_call_id == bad.call_id)
    payload = json.loads(failed.content)
    assert payload["status"] == "failed" and "not archived" in payload["failure"]
    assert sum(receipt.status == "failed" for receipt in outcome.tool_receipts) == 1
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, provider.requests[-1]), 2048) <= 8192
