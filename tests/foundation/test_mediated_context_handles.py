"""Fresh-run short exact-result handles and byte-stable legacy continuation."""

from __future__ import annotations

import json
import stat
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import (
    MEDIA_TYPE, POLICY_EVENT, READ_TOOL_ID, READ_TOOL_NAME, ROLLOVER_EVENT,
    digest, encoded, read_artifact, validate_projection,
)
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending, MediatedModelToolTurnIndeterminate
from agent_rocko.model_tool_contracts import ModelToolCall

from .test_mediated_context_rollover import _approve, _call, _registry, _request, _turn_runner as _legacy_runner
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


@pytest.fixture(autouse=True)
def _frozen_v2_policy(monkeypatch):
    from .test_stable_host_feedback import pin_legacy_system_feedback
    pin_legacy_system_feedback(monkeypatch)
    # Preserve the reader-v2 fixtures after the fresh-run policy advances.
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", 2)


def _read(number, call_id="read", offset=0, limit=512):
    return ModelToolCall(call_id, READ_TOOL_NAME, {"result": number, "offset": offset, "limit": limit})


def _checkpoints(runner, request):
    return [event for event in runner._events(request.request_id) if event.event_type == ROLLOVER_EVENT]


def _scripted(environment, responses):
    provider = _ScriptedProvider(environment.binding.route, responses)
    provider.context_tokens = 8192
    return provider


def _capture_reconstructed_requests(runner):
    captured = {}
    original = runner._observed_turn
    def observed(*args, **kwargs):
        captured[kwargs["turn"]] = encoded(kwargs["request"].as_dict())
        return original(*args, **kwargs)
    runner._observed_turn = observed
    return captured


def test_short_handles_stay_stable_through_multiple_rollovers_and_reader_results(tmp_path):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or {
        "evidence": f"exact-value-{args['value']} " + "x" * 45000})
    provider = _scripted(environment, [
        ("", (_call(1), _call(2), _call(3))),
        ("", (_read(1, "read-first"),)),
        ("", (_call(4),)),
        ("", (_read(5, "read-fourth-fixture"),)),
        ("done", ()),
    ])
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("short-handle-stability")
    outcome = runner.run(request)
    assert effects == [1, 2, 3, 4] and outcome.tool_call_count == 6
    events = runner._events(request.request_id)
    assert events[0].event_type == POLICY_EVENT and events[0].payload["context_version"] == 2
    checkpoints = _checkpoints(runner, request)
    assert len(checkpoints) == 4
    initial = validate_projection(environment.artifact_store, checkpoints[0].payload, version=2)
    assert set(initial) == {1, 2, 3}
    for checkpoint in checkpoints:
        archived = validate_projection(environment.artifact_store, checkpoint.payload, version=2)
        assert {number: archived[number][0] for number in initial} == {number: item[0] for number, item in initial.items()}
    latest = validate_projection(environment.artifact_store, checkpoints[-1].payload, version=2)
    # The first recall is result4, so the next ordinary tool result is result5.
    assert latest[5][1]["tool_call_id"] == "call-4"
    for turn in provider.requests[1:]:
        assert turn.messages[0].content.startswith(request.messages[0].content + '\n\nHost execution limits:')
        assert turn.messages[1:len(request.messages)] == request.messages[1:]
        definition = next(tool for tool in turn.tools if tool.name == READ_TOOL_NAME)
        assert set(definition.parameters["properties"]) == {"result", "offset", "limit"}
        for message in turn.messages:
            if message.role != "tool":
                continue
            archive = json.loads(message.content).get("archived_result")
            if archive:
                assert set(archive) == {"result", "notice", "size_bytes"}
                assert type(archive["result"]) is int
    for index, number, needle in ((2, 1, "exact-value-1"), (4, 5, "exact-value-4")):
        page = json.loads(provider.requests[index].messages[-1].content)["result"]
        assert page["result"] == number and needle in page["text"]
        assert "artifact_id" not in page and "sha256" not in page
    final_request_bytes = [encoded(row.as_dict()) for row in provider.requests]
    assert runner.run(request).replayed
    assert [encoded(row.as_dict()) for row in provider.requests] == final_request_bytes
    assert effects == [1, 2, 3, 4]


def test_v2_approval_restart_reconstructs_identical_provider_requests_and_effect_receipts(tmp_path):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or {"text": "x" * 45000}, effect="external_effect")
    provider = _scripted(environment, [("", (_call(1),)), ("", (_read(1),)), ("", (_call(2),)), ("done", ())])
    runner, executor = _turn_runner(environment, provider, registry)
    request = _request("v2-approval")
    with pytest.raises(MediatedModelToolApprovalPending) as first:
        runner.run(request)
    _approve(executor, environment, first.value, 1)
    restarted, executor = _turn_runner(environment, provider, registry)
    replayed_requests = _capture_reconstructed_requests(restarted)
    with pytest.raises(MediatedModelToolApprovalPending) as second:
        restarted.run(request)
    assert effects == [1] and len(provider.requests) == 3
    assert replayed_requests[1] == encoded(provider.requests[0].as_dict())
    saved = [encoded(row.as_dict()) for row in provider.requests]
    _approve(executor, environment, second.value, 2)
    resumed, _ = _turn_runner(environment, provider, registry)
    reconstructed = _capture_reconstructed_requests(resumed)
    outcome = resumed.run(request)
    assert [reconstructed[index] for index in (1, 2, 3)] == saved
    assert effects == [1, 2] and len(provider.requests) == 4 and outcome.tool_call_count == 3
    assert all(receipt.status == "succeeded" for receipt in outcome.tool_receipts)
    assert len([event for event in resumed._events(request.request_id) if event.event_type == POLICY_EVENT]) == 1


def test_failed_tool_results_keep_their_ordinal_and_exact_error_evidence(tmp_path):
    environment = _environment(tmp_path)
    def handler(_context, args):
        if args["value"] == 1:
            raise ValueError("Exact failed first read")
        return {"text": "successful second read " + "x" * 45000}
    provider = _scripted(environment, [("", (_call(1), _call(2))), ("", (_read(2),)), ("done", ())])
    runner, _ = _turn_runner(environment, provider, _registry(handler))
    request = _request("failure-ordinal")
    outcome = runner.run(request)
    assert [receipt.status for receipt in outcome.tool_receipts] == ["failed", "succeeded", "succeeded"]
    messages = [message for message in provider.requests[1].messages if message.role == "tool"]
    assert "Exact failed first read" in messages[0].content
    assert json.loads(messages[1].content)["archived_result"]["result"] == 2
    page = json.loads(provider.requests[2].messages[-1].content)["result"]
    assert page["result"] == 2 and "successful second read" in page["text"]


@pytest.mark.parametrize("legacy_start", ["budget_only", "approval_pending"])
def test_preexisting_run_before_any_rollover_keeps_exact_v1_schema_and_projection(tmp_path, legacy_start):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or {"text": "x" * 45000},
                         effect="external_effect" if legacy_start == "approval_pending" else "read_only")

    class LegacyReader(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if len(self.requests) == 1:
                definition = next(tool for tool in request.tools if tool.name == READ_TOOL_NAME)
                assert set(definition.parameters["properties"]) == {"artifact_id", "sha256", "offset", "limit"}
                archive = json.loads(request.messages[-1].content)["archived_result"]
                assert set(archive) == {"notice", "artifact_id", "sha256", "size_bytes"}
                self.responses[0] = ("", (ModelToolCall("legacy-read", READ_TOOL_NAME, {
                    "artifact_id": archive["artifact_id"], "sha256": archive["sha256"], "offset": 0, "limit": 512}),))
            return super().execute(request, **kwargs)

    provider = LegacyReader(environment.binding.route, [("", (_call(1),)), None, ("done", ())])
    provider.context_tokens = 8192
    old, executor = _legacy_runner(environment, provider, registry)
    request = _request("legacy-before-rollover")
    if legacy_start == "budget_only":
        old._load_task_budget(request.request_id, digest(request.as_dict()), None)
    else:
        with pytest.raises(MediatedModelToolApprovalPending) as pending:
            old.run(request)
        _approve(executor, environment, pending.value, 1)
    before = old._events(request.request_id)
    assert not any(event.event_type in (POLICY_EVENT, ROLLOVER_EVENT) for event in before)
    current, _ = _turn_runner(environment, provider, registry)
    reconstructed = _capture_reconstructed_requests(current)
    outcome = current.run(request)
    assert reconstructed[1] == encoded(provider.requests[0].as_dict())
    assert effects == [1] and len(provider.requests) == 3 and outcome.tool_call_count == 2
    events = current._events(request.request_id)
    assert not any(event.event_type == POLICY_EVENT for event in events)
    for checkpoint in _checkpoints(current, request):
        assert "context_version" not in checkpoint.payload
        assert checkpoint.payload["source_manifest"]["media_type"] == MEDIA_TYPE
        validate_projection(environment.artifact_store, checkpoint.payload, version=1)
    assert current.run(request).replayed and len(provider.requests) == 3


def test_crash_after_fresh_policy_commit_preserves_version_before_any_dispatch(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    provider = _scripted(environment, [("", (_call(1),)), ("done", ())])
    registry = _registry(lambda *_: {"text": "x" * 45000})
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("policy-crash")
    original = runner._append
    class Crash(BaseException):
        pass
    def append(*args, **kwargs):
        event = original(*args, **kwargs)
        if event.event_type == POLICY_EVENT:
            raise Crash()
        return event
    monkeypatch.setattr(runner, "_append", append)
    with pytest.raises(Crash):
        runner.run(request)
    marker, = runner._events(request.request_id)
    assert marker.event_type == POLICY_EVENT and provider.requests == []
    restarted, _ = _turn_runner(environment, provider, registry)
    restarted.run(request)
    assert restarted._events(request.request_id)[0] == marker
    assert all(event.payload["context_version"] == 2 for event in _checkpoints(restarted, request))


@pytest.mark.parametrize("change", ["unknown", "string", "reader_hash", "marker_missing", "late_marker", "legacy_projection", "unknown_projection", "mixed_media"])
def test_unknown_or_mixed_versions_fail_before_replay_dispatch(tmp_path, monkeypatch, change):
    environment = _environment(tmp_path)
    provider = _scripted(environment, [("", (_call(1),)), ("done", ())])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "x" * 45000}))
    request = _request("mixed-policy")
    runner.run(request)
    events = list(runner._events(request.request_id))
    marker = events[0]
    checkpoint = _checkpoints(runner, request)[0]
    if change == "marker_missing":
        events.remove(marker)
    elif change == "late_marker":
        events[0], events[1] = events[1], events[0]
    else:
        target = marker if change in {"unknown", "string", "reader_hash"} else checkpoint
        payload = dict(target.payload)
        if change == "unknown":
            payload["context_version"] = 3
        elif change == "string":
            payload["context_version"] = "2"
        elif change == "reader_hash":
            payload["read_tool_definition_sha256"] = "0" * 64
        elif change == "legacy_projection":
            payload.pop("context_version")
        elif change == "unknown_projection":
            payload["context_version"] = 3
        else:
            payload["projection_artifact"] = {**payload["projection_artifact"], "media_type": MEDIA_TYPE}
        events[events.index(target)] = SimpleNamespace(event_type=target.event_type, payload=payload)
    monkeypatch.setattr(runner, "_events", lambda _run: tuple(events))
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="context"):
        runner.run(request)
    assert len(provider.requests) == 2


def test_result_ordinals_are_run_local_and_uncommitted_numbers_cannot_read_another_run(tmp_path):
    environment = _environment(tmp_path)
    registry = _registry(lambda _context, args: {"evidence": f"private-run-{args['value']} " + "x" * 45000})
    handlers = []
    for value in (1, 2):
        provider = _scripted(environment, [("", (_call(value),)), ("done", ())])
        runner, _ = _turn_runner(environment, provider, registry)
        request = _request(f"private-{value}")
        runner.run(request)
        checkpoint = _checkpoints(runner, request)[0]
        reader = runner._context_reader(request.request_id, checkpoint.payload["base_request_sha256"], context_version=2)
        handler = reader.registry.resolve(READ_TOOL_ID, "2.0.0").handler
        handlers.append(handler)
        page = handler(SimpleNamespace(workload_id=runner.workload.workload_id), {"result": 1, "offset": 0, "limit": 512})
        assert f"private-run-{value}" in page["text"] and f"private-run-{3-value}" not in page["text"]
    third = _request("no-archive")
    runner._initialize_context_policy(third.request_id, digest(third.as_dict()))
    reader = runner._context_reader(third.request_id, digest(third.as_dict()), context_version=2)
    with pytest.raises(ValueError, match="not archived"):
        reader.registry.resolve(READ_TOOL_ID, "2.0.0").handler(
            SimpleNamespace(workload_id=runner.workload.workload_id), {"result": 1, "offset": 0, "limit": 512})


def test_v2_cache_extends_on_new_rollover_and_hash_checks_selected_page_every_time(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    provider = _scripted(environment, [("", (_call(1),)), ("", (_call(2),)), ("done", ())])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "x" * 45000}))
    request = _request("cache-v2")
    runner.run(request)
    first, second = _checkpoints(runner, request)
    all_events = runner._events(request.request_id)
    visible = [event for event in all_events if event.sequence < second.sequence]
    monkeypatch.setattr(runner, "_events", lambda _run: tuple(visible))
    reader = runner._context_reader(request.request_id, first.payload["base_request_sha256"], context_version=2)
    handler = reader.registry.resolve(READ_TOOL_ID, "2.0.0").handler
    def page(number, offset=0):
        return handler(SimpleNamespace(workload_id=runner.workload.workload_id), {"result": number, "offset": offset, "limit": 128})
    assert page(1)["tool_call_id"] == "call-1"
    with pytest.raises(ValueError, match="not archived"):
        page(2)
    reads = []
    original_read = environment.artifact_store.read
    def read(artifact):
        reads.append(artifact.artifact_id)
        return original_read(artifact)
    monkeypatch.setattr(environment.artifact_store, "read", read)
    visible[:] = all_events
    assert page(2)["tool_call_id"] == "call-2" and len(reads) > 1
    reference = validate_projection(environment.artifact_store, second.payload, version=2)[2][0]
    reads.clear()
    assert page(2, offset=128)["offset"] == 128
    assert reads == [reference["artifact_id"]]
    path = environment.artifact_store.root / reference["relative_path"]
    raw = path.read_bytes()
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_bytes(raw[:-1] + b"x")
    with pytest.raises(ValueError, match="integrity"):
        page(2, offset=256)


def test_v2_completed_replay_rejects_rehashed_projection_that_forges_a_handle(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    provider = _scripted(environment, [("", (_call(1), _call(2))), ("done", ())])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "x" * 45000}))
    request = _request("forged-handle")
    runner.run(request)
    checkpoint = _checkpoints(runner, request)[0]
    projection = json.loads(read_artifact(environment.artifact_store, checkpoint.payload["projection_artifact"], version=2))
    row = next(row for row in projection if row["role"] == "tool")
    content = json.loads(row["content"])
    content["archived_result"]["result"] = 2
    row["content"] = encoded(content).decode()
    artifact = environment.artifact_store.put_bytes(encoded(projection), media_type=checkpoint.payload["projection_artifact"]["media_type"])
    forged = SimpleNamespace(event_type=ROLLOVER_EVENT, payload={**checkpoint.payload,
                             "projection_artifact": artifact.as_dict(), "projection_sha256": digest(projection)})
    events = tuple(forged if event == checkpoint else event for event in runner._events(request.request_id))
    monkeypatch.setattr(runner, "_events", lambda _run: events)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="integrity"):
        runner.run(request)
    assert len(provider.requests) == 2


@pytest.mark.parametrize("arguments", [
    {"result": True, "offset": 0, "limit": 512},
    {"result": 0, "offset": 0, "limit": 512},
    {"artifact_id": "sha256:" + "a" * 64, "sha256": "a" * 64, "offset": 0, "limit": 512},
])
def test_v2_reader_schema_rejects_hash_arguments_and_noninteger_handles(tmp_path, arguments):
    environment = _environment(tmp_path)
    provider = _scripted(environment, [("", (_call(1),)), ("", (ModelToolCall("invalid-read", READ_TOOL_NAME, arguments),)),
                                       ("The invalid read was rejected.", ())])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "secret " * 6000}))
    request = _request("invalid-handle")
    outcome = runner.run(request)
    assert outcome.tool_receipts[-1].status == 'failed'
    assert outcome.tool_receipts[-1].error_code == 'invalid_arguments'
    assert 'tool argument' in json.loads(provider.requests[-1].messages[-1].content)['failure']
    assert runner.run(request).replayed
    assert len(provider.requests) == 3
    prepared = [event for event in environment.event_store.read_stream(environment.graph.stream_id)
                if event.event_type == "mediated_tool.prepared"]
    assert [event.payload["invocation"]["tool_id"] for event in prepared] == ["fixture.operation"]
    definition = next(tool for tool in provider.requests[1].tools if tool.name == READ_TOOL_NAME)
    assert definition.parameters["additionalProperties"] is False
    assert set(definition.parameters["required"]) == {"result", "offset", "limit"}
