from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from agent_rocko import mediated_model_tools as runner_module
from agent_rocko import mediated_tool_execution as executor_module
from agent_rocko.harness_artifacts import MAX_HARNESS_ARTIFACT_BYTES
from agent_rocko.mediated_context_rollover import (
    POLICY_EVENT,
    READ_TOOL_NAME,
    create_projection,
    encoded,
    read_artifact,
    validate_projection,
)
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _approve, _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def _answers(request):
    return {message.tool_call_id: message.content for message in request.messages if message.role == "tool"}


def _envelope(receipt, result):
    return {"schema_version": receipt.schema_version, "status": receipt.status, "result": result,
            "receipt": {"invocation_sha256": receipt.invocation_sha256,
                        "terminal_event_hash": receipt.terminal_event_hash,
                        "result_artifact_id": None if receipt.result_artifact is None else receipt.result_artifact.artifact_id,
                        "error_code": receipt.error_code}}


def test_oversized_result_in_batch_keeps_status_number_and_exact_reader(tmp_path):
    environment = _environment(tmp_path)
    leaf = chr(0x1F33F)
    large = {"body": leaf * 26000, "ok": True}
    small = {"value": 1}
    calls = []

    def handler(_context, args):
        calls.append(args["value"])
        return small if args["value"] == 1 else large

    class Reader(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if len(self.requests) == 1:
                assert READ_TOOL_NAME in {tool.name for tool in request.tools}
                overflow = json.loads(_answers(request)["call-2"])
                read = overflow["result_overflow"]["read"]
                assert read == {"name": READ_TOOL_NAME, "arguments": {
                    "result": 2, "offset": 0, "limit": 2048, "view": "exchange"}}
                self.responses[0] = ("", (ModelToolCall("read-2", read["name"], read["arguments"]),))
            return super().execute(request, **kwargs)

    signed = replace(_call(2), thought_signature="OPAQUE_PROVIDER_FIXTURE")
    provider = Reader(environment.binding.route, [("", (_call(1), signed)), None, ("Done.", ())])
    provider.context_tokens = 262144
    runner, _ = _turn_runner(environment, provider, _registry(handler))
    request = _request()
    outcome = runner.run(request)
    messages = (*request.messages, *(message for message in provider.requests[1].messages
                                     if message.role in {"assistant", "tool"}))
    answers = _answers(provider.requests[1])
    assert list(answers) == ["call-1", "call-2"]
    assert answers["call-1"].encode() == encoded(_envelope(outcome.tool_receipts[0], small))
    full = _envelope(outcome.tool_receipts[1], large)
    shortened = json.loads(answers["call-2"])
    metadata = shortened["result_overflow"]
    head = shortened["result_head"].encode()
    assert shortened["status"] == "succeeded" and shortened["receipt"] == full["receipt"]
    assert metadata["execution"] == "Tool execution succeeded." and metadata["result_ok"] is True
    body = encoded(large)
    assert metadata["envelope_bytes"] == len(encoded(full)) > 96 * 1024
    assert 8189 <= metadata["head_bytes"] == len(head) <= 8192 and head.endswith(leaf.encode())
    assert metadata["text_bytes"] == len(body) and body.startswith(head)
    assert metadata["body_sha256"] == hashlib.sha256(body).hexdigest()
    assert len(answers["call-2"].encode()) < 96 * 1024
    evidence = json.loads(environment.artifact_store.read(outcome.tool_receipts[1].result_artifact))
    assert evidence == {"size_bytes": len(body), "sha256": metadata["body_sha256"],
                        "text_head": head.decode(), "ok": True}
    assert calls == [1, 2]

    event, = [event for event in runner._events(request.request_id)
              if event.event_type == "mediated_model_turn.result_overflow"]
    row = json.loads(read_artifact(environment.artifact_store, event.payload["archive"],
                                   version=event.payload["context_version"]))
    exchange = json.loads(row["content"])
    assert json.loads(exchange["tool_result"]["content"]) == {
        "schema_version": full["schema_version"], "result": large, "status": "succeeded",
        "invocation_sha256": full["receipt"]["invocation_sha256"],
    }
    assert exchange["tool_call"] == replace(signed, thought_signature=None).as_provider_dict()
    assert any(signed in message.tool_calls for message in provider.requests[1].messages)
    page = json.loads(_answers(provider.requests[2])["read-2"])["result"]
    assert "OPAQUE_PROVIDER_FIXTURE" not in page["text"]
    assert page["text"] == row["content"][:page["next_offset"]]
    assert page["result"] == 2 and page["offset"] == 0

    # A later rollover of this same group keeps the original reference.
    later = (*messages, ModelMessage("assistant", "", (_call(3),)),
             ModelMessage("tool", answers["call-1"], tool_call_id="call-3"))
    version = event.payload["context_version"]
    projection = create_projection(environment.artifact_store, later, len(request.messages), 2400, version=version)
    assert projection is not None
    archives = validate_projection(environment.artifact_store, projection, version=version)
    assert 1 in archives and 2 not in archives
    projected = validate_projection(environment.artifact_store, projection, messages=later, version=version)
    archived = next(json.loads(message.content)["archived_tool_exchange"]
                    for message in projected[len(request.messages):]
                    if message.role == "assistant" and not message.tool_calls)
    assert archived[1]["archived_result"] == shortened["archived_result"]
    assert archived[1]["result_overflow"]["read"] == metadata["read"]


@pytest.mark.parametrize("refused", [False, True])
def test_oversized_failure_preserves_status_receipt_and_failure_in_archive(tmp_path, monkeypatch, refused):
    from agent_rocko import mediated_failure_progress
    monkeypatch.setattr(runner_module, "MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES", 3072)
    failure = "Failure details: " + chr(0x03A9) * 2100
    monkeypatch.setattr(mediated_failure_progress, "service_failure_detail", lambda _error: failure)
    environment = _environment(tmp_path)
    calls = []

    def handler(_context, args):
        calls.append(args["value"])
        raise ValueError("work failed")

    call = _call(99 if refused else 1)
    provider = _ScriptedProvider(environment.binding.route, [("", (call,)), ("Done.", ())])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(environment, provider, _registry(handler))
    request = _request()
    outcome = runner.run(request)
    reply = json.loads(_answers(provider.requests[-1])[call.call_id])
    receipt, = outcome.tool_receipts
    assert calls == ([] if refused else [1])
    assert reply["status"] == "failed" and reply["receipt"] == _envelope(receipt, None)["receipt"]
    overflow = reply["result_overflow"]
    assert ("refused before execution" if refused else "Partial effects may have occurred") in overflow["execution"]
    assert overflow["text_bytes"] == len(failure.encode()) and overflow["failure_truncated"]
    assert reply["failure"] is None and failure.startswith(reply["result_head"]) and reply["result_head"]
    evidence = next(event for event in runner._events(request.request_id)
                    if event.event_type == "mediated_model_turn.result_overflow")
    base_hash = evidence.payload["base_request_sha256"]
    reader = runner._context_reader(request.request_id, base_hash, context_version=evidence.payload["context_version"])
    entry = reader.registry.resolve("context.read_tool_result", runner._context_read_definitions[evidence.payload["context_version"]].version)
    page = entry.handler(runner.workload, {**overflow["read"]["arguments"], "limit": 8192})
    full = json.loads(json.loads(page["text"])["tool_result"]["content"])
    assert full == {**_envelope(receipt, None), "failure": failure}


@pytest.mark.parametrize("archive_available", [True, False])
def test_oversized_result_after_approval_pause_replays_bytes_and_never_retries_archive(
        tmp_path, monkeypatch, archive_available):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or
                         {"text": "evidence " * 12000 if args["value"] == 1 else "small"}, effect="external_effect")
    provider = _ScriptedProvider(environment.binding.route,
        [("", (_call(1),)), ("", (_call(2),)), ("Done.", ())])
    provider.context_tokens = 8192
    runner, executor = _turn_runner(environment, provider, registry)
    request = _request()
    store = environment.artifact_store
    put = store.put_bytes
    attempts = []
    bounded_records = []

    def checked_put(content, *, media_type):
        if media_type.startswith("application/vnd.agent-rocko.context-rollover") and len(content) > 8192:
            assert len(bounded_records) == 1
            attempts.append(content)
            if not archive_available:
                raise OSError("archive store is full")
        artifact = put(content, media_type=media_type)
        if media_type == "application/vnd.agent-rocko.mediated-tool-result+json" and "text_head" in json.loads(content):
            bounded_records.append(artifact)
        return artifact

    monkeypatch.setattr(store, "put_bytes", checked_put)
    measured_rooms = []

    def measured_room(*args):
        room = type(runner)._tool_page_room(runner, *args)
        measured_rooms.append(room)
        return room

    monkeypatch.setattr(runner, "_tool_page_room", measured_room, raising=False)
    with pytest.raises(MediatedModelToolApprovalPending) as first:
        runner.run(request)
    _approve(executor, environment, first.value, 1)
    with pytest.raises(MediatedModelToolApprovalPending) as second:
        runner.run(request)
    _approve(executor, environment, second.value, 2)
    original = _answers(provider.requests[1])["call-1"]
    reply = json.loads(original)
    overflow = reply["result_overflow"]
    assert reply["status"] == "succeeded" and reply["result_head"]
    assert ("archived_result" in reply) is archive_available
    assert ("read" in overflow) is archive_available
    if not archive_available:
        assert "could not be kept" in overflow["notice"]
        assert READ_TOOL_NAME not in {tool.name for tool in provider.requests[1].tools}
    assert len(attempts) == 1 and effects == [1]
    evidence = next(event for event in runner._events(request.request_id)
                    if event.event_type == "mediated_model_turn.result_overflow")
    room, = measured_rooms
    assert 0 < room // 16 < 8192
    assert evidence.payload["head_limit"] == room // 16

    restarted, _ = _turn_runner(environment, provider, registry)
    # Even fresh room calculations or store availability cannot revise the saved preview.
    def unexpected_room(*_args):
        pytest.fail("replay recalculated preview")
    monkeypatch.setattr(restarted, "_tool_page_room", unexpected_room)
    outcome = restarted.run(request)
    assert outcome.final_result.content == "Done."
    assert len(provider.requests) == 3 and len(attempts) == 1 and effects == [1, 2]
    assert bounded_records == [outcome.tool_receipts[0].result_artifact]
    assert _answers(provider.requests[-1])["call-1"] == original


def test_v41_oversized_body_past_number_limit_notes_archive_failure(tmp_path, monkeypatch):
    environment = _environment(tmp_path, lease_seconds=120)
    body = {"text": "x" * MAX_HARNESS_ARTIFACT_BYTES}
    registry = _registry(lambda _ctx, args: body if args["value"] == 9 else args)
    batches = [("", tuple(ModelToolCall(f"call-{i + j}", "fixture_operation", {"value": j})
                          for j in range(1, 9))) for i in range(0, 64, 8)]
    large_call = ModelToolCall("call-65", "fixture_operation", {"value": 9})
    provider = _ScriptedProvider(environment.binding.route, [*batches, ("", (large_call,)), ("Done.", ())])
    provider.context_tokens = 262144
    runner, _ = _turn_runner(environment, provider, registry, max_turns=10)
    runner.max_total_tool_calls = 65
    request = _request()
    base_hash = hashlib.sha256(encoded(replace(request, tools=()).as_dict())).hexdigest()
    with monkeypatch.context() as enrollment:
        enrollment.setattr(runner_module, "CURRENT_CONTEXT_VERSION", 41)
        assert runner._initialize_context_policy(request.request_id, base_hash) == 41
    notes = []
    monkeypatch.setattr(executor_module, "note_failure", lambda event, *args, **kwargs: notes.append(event))

    outcome = runner.run(request)
    assert len(outcome.tool_receipts) == 65 and outcome.tool_receipts[-1].status == "succeeded"
    assert notes.count("mediated_model_turn.result_archive_failed") == 1
    events = runner._events(request.request_id)
    policy = next(event.payload for event in events if event.event_type == POLICY_EVENT)
    overflow = next(event.payload for event in events if event.event_type == "mediated_model_turn.result_overflow")
    assert overflow["context_version"] == policy["context_version"] == 41
    assert overflow["result_number"] == 65 and overflow["archive"] is None
    assert set(overflow) == set(runner._result_overflow_binding(base_hash, 41)) | {
        "turn", "tool_call_id", "result_number", "source_sha256", "archive", "head_limit", "message_limit",
    }
    receipt = outcome.tool_receipts[-1]
    bounded = json.loads(environment.artifact_store.read(receipt.result_artifact))
    source = encoded(_envelope(receipt, bounded))
    assert overflow["source_sha256"] == hashlib.sha256(source).hexdigest()
    head = bounded["text_head"][:overflow["head_limit"]]
    full = encoded(body)
    expected = {**_envelope(receipt, None), "result_head": head, "result_overflow": {
        "body_sha256": hashlib.sha256(full).hexdigest(), "text_bytes": len(full),
        "envelope_bytes": len(source) - len(encoded(bounded)) + len(full), "head_bytes": len(head),
        "execution": "Tool execution succeeded.",
        "notice": "The rest exceeded the tool result limit and could not be kept for paging.",
    }}
    reply = _answers(provider.requests[-1])[large_call.call_id]
    assert reply.encode() == encoded(expected)


@pytest.mark.parametrize("over_by", [0, 1])
def test_production_body_boundary_records_exact_or_bounded_evidence(tmp_path, over_by):
    environment = _environment(tmp_path)
    expected = {"text": "x" * (64 * 1024 + over_by - len(encoded({"text": ""})))}
    effects = []

    def handler(_ctx, args):
        effects.append(args["value"])
        return expected

    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1),)), ("Done.", ())])
    provider.context_tokens = 131072
    runner, executor = _turn_runner(environment, provider, _registry(handler))
    request = _request()
    receipt, = runner.run(request).tool_receipts
    invocation = runner._invocation(request.request_id, 1, _call(1),
        runner.catalog.binding_by_provider_name[_call(1).name], provider_result_completed_at(runner, request))
    terminal = next(event for event in executor.events_for_invocation(invocation.invocation_id)
                    if event.event_type == "mediated_tool.succeeded")
    assert terminal.event_hash == receipt.terminal_event_hash
    assert terminal.payload["result_artifact"] == receipt.result_artifact.as_dict()
    saved = environment.artifact_store.read(receipt.result_artifact)
    assert receipt.result_artifact.sha256 == hashlib.sha256(saved).hexdigest()
    original = encoded(expected)
    reply = _answers(provider.requests[-1])["call-1"].encode()
    if over_by:
        bounded = json.loads(saved)
        assert bounded == {"size_bytes": len(original), "sha256": hashlib.sha256(original).hexdigest(),
                           "text_head": original[:8192].decode()}
        assert terminal.payload["result_overflow"]["archive"] is not None
        assert json.loads(reply)["result_overflow"]["body_sha256"] == bounded["sha256"]
    else:
        assert "result_overflow" not in terminal.payload
        assert saved == original
        assert reply == encoded(_envelope(receipt, expected))
    assert effects == [1]


def provider_result_completed_at(runner, request):
    observed = next(event for event in runner._events(request.request_id)
                    if event.event_type == "mediated_model_turn.model_observed")
    return runner._read_observed_result(observed).completed_at_ns


@pytest.mark.parametrize("over_by", [0, 1])
def test_production_envelope_boundary_runs_real_archive_decision(tmp_path, over_by):
    # Valid executor bodies cannot reach the adapter limit. Supply that body
    # directly to the real adapter with a genuinely recorded tool receipt.
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    provider.context_tokens = 131072
    runner, executor = _turn_runner(environment, provider, _registry(lambda *_: {"value": 1}))
    invocation = environment.invocation("adapter-boundary", tool_id="fixture.operation", arguments={"value": 1})
    receipt = executor.execute(invocation, environment.binding).receipt
    request = _request("adapter-boundary")
    base_hash = hashlib.sha256(encoded(request.as_dict())).hexdigest()
    call = _call(1)
    assistant = ModelMessage("assistant", "", (call,))
    version = runner_module.CURRENT_CONTEXT_VERSION
    result = {"text": ""}
    payload = _envelope(receipt, result)
    result["text"] = "x" * (96 * 1024 + over_by - len(encoded(payload)))
    full = encoded(payload)

    def archive(payload, content, receipt, result_overflow):
        return runner._oversized_tool_result(
            request.request_id, base_hash, 1, request, assistant, call, 1, version,
            payload, content, receipt, result_overflow)

    message = runner._tool_message(call, receipt=receipt, result=result, overflow=archive)
    events = runner._events(request.request_id)
    if over_by:
        saved, = events
        assert saved.payload["source_sha256"] == hashlib.sha256(full).hexdigest()
        row = json.loads(read_artifact(environment.artifact_store, saved.payload["archive"], version=version))
        assert json.loads(row["content"])["tool_result"]["content"].encode() == full
        assert runner._tool_message(call, receipt=receipt, result=result, overflow=archive) == message
    else:
        assert not events
        assert message.content.encode() == full


@pytest.mark.parametrize("limit", ["turns", "calls"])
def test_overflow_notice_does_not_offer_a_reader_after_the_budget_ends(tmp_path, limit):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1),)), ("Done.", ())])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "a" * 100000}),
                             max_turns=2 if limit == "turns" else 8)
    if limit == "calls":
        runner.max_total_tool_calls = 1
    outcome = runner.run(_request())
    reply = json.loads(_answers(provider.requests[-1])["call-1"])
    assert outcome.tool_receipts[0].status == "succeeded"
    assert reply["archived_result"]["result"] == 1
    overflow = reply["result_overflow"]
    assert "read" not in overflow
    assert overflow["notice"] == "Full result saved as result 1. It cannot be read in this turn."


def test_two_siblings_can_fit_when_the_overflow_head_is_dropped(tmp_path):
    environment = _environment(tmp_path)
    sibling = {"body": "s" * 7550}
    registry = _registry(lambda _ctx, args: {"body": "a" * 100000} if args["value"] == 2 else sibling)
    provider = _ScriptedProvider(environment.binding.route,
        [("", (_call(1), _call(2), _call(3))), ("Done.", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request()
    outcome = runner.run(request)
    final = provider.requests[-1]
    replies = {call_id: json.loads(content) for call_id, content in _answers(final).items()}
    overflow = replies["call-2"]
    assert overflow["status"] == "succeeded" and overflow["archived_result"]["result"] == 2
    assert "result_head" not in overflow and overflow["result_overflow"]["head_bytes"] == 0
    events = runner._events(request.request_id)
    evidence = next(event for event in events if event.event_type == "mediated_model_turn.result_overflow")
    body_evidence = json.loads(environment.artifact_store.read(outcome.tool_receipts[1].result_artifact))
    head = body_evidence["text_head"][:evidence.payload["head_limit"]]
    assert head
    original = {**overflow, "result_head": head,
                "result_overflow": {**overflow["result_overflow"], "head_bytes": len(head)}}
    with_head = replace(final, messages=tuple(
        replace(message, content=encoded(original).decode()) if message.tool_call_id == "call-2" else message
        for message in final.messages))
    assert runner._estimate_tokens(runner._budget_body(final), final.max_output_tokens) <= provider.context_tokens
    assert runner._estimate_tokens(runner._budget_body(with_head), final.max_output_tokens) > provider.context_tokens
    assert replies["call-1"]["result"] == replies["call-3"]["result"] == sibling
    assert all(receipt.status == "succeeded" for receipt in outcome.tool_receipts)

    choice = next(event for event in events if event.event_type == "mediated_model_turn.result_heads_dropped")
    original_messages = [*request.messages, *(message for message in with_head.messages
                                              if message.role in {"assistant", "tool"})]
    replayed, _ = runner._context_messages(
        request, original_messages, choice.payload["base_request_sha256"], 2, set(),
        context_version=choice.payload["context_version"])
    assert {message.tool_call_id: message.content for message in replayed if message.role == "tool"} == _answers(final)
