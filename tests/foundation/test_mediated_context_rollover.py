from __future__ import annotations

import hashlib
import json
import stat
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import ROLLOVER_EVENT, READ_TOOL_ID, READ_TOOL_NAME, encoded, read_artifact
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending, MediatedModelToolTurnIndeterminate
from agent_rocko.mediated_tool_execution import MediatedToolApproval, MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner as _current_turn_runner


def _turn_runner(*args, **kwargs):
    # Keep the original v1 serialization/reader fixtures as upgrade regressions.
    # Only fresh-run policy enrollment is absent, as it was before reader v2.
    runner, executor = _current_turn_runner(*args, **kwargs)
    runner._initialize_context_policy = lambda _run_id, _base_hash: 1
    return runner, executor


def _registry(handler, *, effect="read_only"):
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id="fixture.operation", version="1.0.0", description="Return exact fixture evidence.",
        category="fixture", effect=effect, required_authorities=("repository.read", "tool.invoke"),
        required_skill_ids=("repository.tool-inspect",), approval_required=effect != "read_only",
        max_result_bytes=65536,
        argument_schema={"type": "object", "additionalProperties": False,
                         "properties": {"value": {"type": "integer", "minimum": 1, "maximum": 10}},
                         "required": ["value"]}), handler)
    registry.seal()
    return registry


def _call(index):
    return ModelToolCall(f"call-{index}", "fixture_operation", {"value": index})


def _request(name="rollover"):
    return ModelRequest(name, (
        ModelMessage("system", "Exact immutable instructions: never remove the audit file."),
        ModelMessage("user", "Earlier exact constraint: preserve every unique receipt."),
        ModelMessage("user", "Read the evidence, then finish this exact current task."),
    ), max_output_tokens=512, stream=False)


def _checkpoints(runner, request):
    return [event for event in runner._events(request.request_id) if event.event_type == ROLLOVER_EVENT]


def _approve(executor, environment, pending, index):
    invocation = pending.invocation
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        f"rollover-approval-{index}", invocation.invocation_sha256, "test-operator",
        time.time_ns(), time.time_ns() + 10_000_000_000))


def test_long_chat_rollover_restores_more_than_256_source_rows(tmp_path):
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.harness_routing import compose_routed_model_prompt
    from agent_rocko.model_provider import MAX_MODEL_MESSAGES
    from .test_chat_working_history_target import _tiny_history
    from .test_priority_context_recovery import _accepted, _session, _store

    events, checkpoints = _store(tmp_path / 'history')
    _tiny_history(events, 318)
    _accepted(events, 'count-tool-turn', 'Read these fixtures.')
    corpus = events.read_stream(session_stream_id(_session()))
    history = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024).project_chat(
        corpus, session=_session(), request_id='count-tool-turn')
    environment = _environment(tmp_path / 'tools')
    routed = compose_routed_model_prompt(environment.binding,
        (ModelMessage('system', 'Fixture instructions.'), *history.messages))
    request = ModelRequest('count-tool-turn', routed.messages, max_output_tokens=512, stream=False)
    calls = [
        tuple(ModelToolCall(f'call-{batch}-{index}', 'fixture_operation', {'value': index})
              for index in range(1, 4))
        for batch in range(6)
    ]
    provider = _ScriptedProvider(environment.binding.route,
        [('', batch) for batch in calls] + [('Finished.', ())])
    provider.context_tokens = 32_768
    runner, _ = _current_turn_runner(environment, provider,
        _registry(lambda _context, args: {**args, "evidence": "x" * 26_000}))

    outcome = runner.run(request)
    assert outcome.tool_call_count == 18
    assert len(provider.requests) == 7
    assert all(256 < len(exchange.messages) <= MAX_MODEL_MESSAGES for exchange in provider.requests)
    rollovers = _checkpoints(runner, request)
    assert rollovers
    payload = rollovers[-1].payload
    manifest = json.loads(read_artifact(environment.artifact_store, payload['source_manifest'],
                                       version=payload['context_version']))
    assert 256 < len(manifest['sources']) <= MAX_MODEL_MESSAGES
    assert runner.run(request).replayed and len(provider.requests) == 7


def test_full_owner_tool_allowance_fits_at_the_history_cap(tmp_path):
    from agent_rocko.context_checkpoint import CheckpointAwareContextProjector, ContextMessageCapacityError
    from agent_rocko.harness_event_store import session_stream_id
    from agent_rocko.harness_routing import compose_routed_model_prompt
    from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
    from agent_rocko.mediated_model_tools import MediatedModelToolWorkload
    from .test_chat_working_history_target import _required_rows
    from .test_priority_context_recovery import _accepted, _append, _session, _store

    events, checkpoints = _store(tmp_path / 'history')
    _required_rows(events, 846)
    _accepted(events, 'full-owner-turn', 'Read these fixtures.')
    stream = session_stream_id(_session())
    projector = CheckpointAwareContextProjector(checkpoints, max_bytes=256 * 1024)
    history = projector.project_chat(events.read_stream(stream), session=_session(), request_id='full-owner-turn')
    assert len(history.messages) == 847
    _append(events, index=1, event_type='chat.assistant.message', content='An optional extra row.')
    with pytest.raises(ContextMessageCapacityError, match=r'needs 848 messages including the checkpoint notice.*847'):
        projector.project_chat(events.read_stream(stream), session=_session(), request_id='full-owner-turn')

    environment = _environment(tmp_path / 'tools', lease_seconds=300)
    routed = compose_routed_model_prompt(environment.binding,
        (ModelMessage('system', 'Fixture instructions.'), *history.messages))
    request = ModelRequest('full-owner-turn', routed.messages, max_output_tokens=512, stream=False)
    calls = [tuple(ModelToolCall(f'call-{batch}-{index}', 'fixture_operation', {'value': index})
                   for index in range(1, 4 if batch < 34 else 3))
             for batch in range(47)]
    provider = _ScriptedProvider(environment.binding.route, [('', batch) for batch in calls] + [('Finished.', ())])
    provider.context_tokens = 256_000
    runner = compose_mediated_harness_operation(provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1,
                                 environment.lease_id, environment.fencing_token),
        workspace_root=environment.root, registry=_registry(lambda _context, args: args),
        max_turns=48, max_total_tool_calls=128).runner

    outcome = runner.run(request)
    assert outcome.tool_call_count == 128 and len(provider.requests) == 48
    final = provider.requests[-1].messages
    assert len(final) == 1024
    assert sum(message.role == 'tool' for message in final) == 128
    assert sum(message.role == 'assistant' and bool(message.tool_calls) for message in final) == 47
    assert 'Model turn 48 of 48' in final[-1].content


def test_multiple_rollovers_preserve_exact_base_groups_receipts_and_resume_effects(tmp_path):
    environment = _environment(tmp_path)
    effects = []
    def handler(_context, args):
        effects.append(args["value"])
        return {"value": args["value"], "exact_evidence": "orchid " * 7000}
    registry = _registry(handler, effect="external_effect")
    provider = _ScriptedProvider(environment.binding.route,
        [("", (_call(index),)) for index in range(1, 4)] + [("Finished.", ())])
    provider.context_tokens = 8192
    request = _request()
    runner, executor = _turn_runner(environment, provider, registry)
    for index in range(1, 4):
        with pytest.raises(MediatedModelToolApprovalPending) as pending:
            runner.run(request)
        assert len(provider.requests) == index
        _approve(executor, environment, pending.value, index)
        # Recreate the runner as a process restart would; no in-memory checkpoint state.
        runner, executor = _turn_runner(environment, provider, registry)
    outcome = runner.run(request)
    assert outcome.tool_call_count == 3
    assert effects == [1, 2, 3]
    assert len(provider.requests) == 4
    assert len(_checkpoints(runner, request)) == 3
    source_ids = []
    for event in _checkpoints(runner, request):
        store = environment.artifact_store
        from agent_rocko.mediated_context_rollover import read_artifact
        manifest = json.loads(read_artifact(store, event.payload["source_manifest"]))
        source_ids.append([item["artifact_id"] for item in manifest["sources"]])
    assert source_ids[1][:len(source_ids[0])] == source_ids[0]
    assert source_ids[2][:len(source_ids[1])] == source_ids[1]
    for turn_request in provider.requests:
        assert turn_request.messages[:3] == request.messages
        assert len(encoded(turn_request.as_dict())) < provider.context_tokens * 3
        calls = [call.call_id for message in turn_request.messages for call in message.tool_calls]
        results = [message for message in turn_request.messages if message.role == "tool"]
        assert [message.tool_call_id for message in results] == calls
        for message in results:
            payload = json.loads(message.content)
            assert payload["status"] == "succeeded"
            receipt = outcome.tool_receipts[int(message.tool_call_id[-1]) - 1]
            assert payload["receipt"]["terminal_event_hash"] == receipt.terminal_event_hash
            assert payload["receipt"]["invocation_sha256"] == receipt.invocation_sha256
    assert runner.run(request).replayed
    assert effects == [1, 2, 3] and len(provider.requests) == 4


@pytest.mark.parametrize("context_tokens", [4096, 8192])
def test_archived_result_has_callable_exact_paged_read_and_durable_receipt(tmp_path, context_tokens):
    environment = _environment(tmp_path)
    original = "prefix Ω needle " + "evidence" * 7500
    registry = _registry(lambda _context, _args: {"exact_evidence": original})
    class Reader(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if len(self.requests) == 1:
                assert READ_TOOL_NAME in [tool.name for tool in request.tools]
                message = next(message for message in request.messages if message.role == "tool")
                reference = json.loads(message.content)["archived_result"]
                self.responses[0] = ("", (ModelToolCall("read-1", READ_TOOL_NAME, {
                    "artifact_id": reference["artifact_id"], "sha256": reference["sha256"],
                    "offset": 0, "limit": 1024}),))
            return super().execute(request, **kwargs)
    provider = Reader(environment.binding.route, [("", (_call(1),)), None, ("Read exact evidence.", ())])
    provider.context_tokens = context_tokens
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("exact-read")
    outcome = runner.run(request)
    page = json.loads(provider.requests[-1].messages[-1].content)["result"]
    assert page["offset"] == 0 and page["next_offset"] == 1024
    assert "prefix Ω needle" in page["text"]
    assert page["tool_call_id"] == "call-1"
    assert outcome.tool_call_count == len(outcome.tool_receipts) == 2
    assert all(receipt.status == "succeeded" for receipt in outcome.tool_receipts)
    assert runner.run(request).replayed and len(provider.requests) == 3


@pytest.mark.parametrize("artifact_field", ["source_manifest", "projection_artifact", "source_message", "result_receipt"])
@pytest.mark.usefixtures("blob_files")  # Source279: this test opens the blob file itself
def test_completed_replay_rejects_tampered_rollover_artifacts_before_any_dispatch(tmp_path, artifact_field):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or {"text": "x" * 60000})
    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1),)), ("done", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("tamper")
    outcome = runner.run(request)
    checkpoint = _checkpoints(runner, request)[0]
    if artifact_field == "result_receipt":
        reference = outcome.tool_receipts[0].result_artifact.as_dict()
    elif artifact_field == "source_message":
        manifest_path = environment.artifact_store.root / checkpoint.payload["source_manifest"]["relative_path"]
        reference = json.loads(manifest_path.read_bytes())["sources"][-1]
    else:
        reference = checkpoint.payload[artifact_field]
    path = environment.artifact_store.root / reference["relative_path"]
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_bytes(b"tampered")
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="integrity"):
        runner.run(request)
    assert len(provider.requests) == 2 and effects == [1]


def test_context_read_rejects_uncommitted_artifact_even_inside_same_store(tmp_path):
    environment = _environment(tmp_path)
    secret = environment.artifact_store.put_text("unrelated private evidence")
    registry = _registry(lambda _context, _args: {"text": "x" * 60000})
    provider = _ScriptedProvider(environment.binding.route, [
        ("", (_call(1),)), ("", (ModelToolCall("foreign-read", READ_TOOL_NAME, {
            "artifact_id": secret.artifact_id, "sha256": secret.sha256, "offset": 0, "limit": 50}),)),
        ("Cannot read unrelated artifact.", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, registry)
    outcome = runner.run(_request("foreign"))
    assert outcome.tool_receipts[-1].status == "failed"
    assert "unrelated private evidence" not in provider.requests[-1].messages[-1].content


def test_irreducible_base_context_fails_before_first_provider_dispatch(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    provider.context_tokens = 4096
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {}))
    request = replace(_request("too-small"), messages=(ModelMessage("user", "constraint " * 2000),))
    with pytest.raises(ModelProviderError) as error:
        runner.run(request)
    assert error.value.code == "context_budget_exhausted"
    assert provider.requests == [] and _checkpoints(runner, request) == []


def test_irreducible_assistant_content_never_drops_constraints_or_repeats_tool(tmp_path):
    environment = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _context, args: effects.append(args["value"]) or {"text": "x" * 60000})
    provider = _ScriptedProvider(environment.binding.route, [("required text " * 2500, (_call(1),))])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("irreducible-assistant")
    for _ in range(2):
        with pytest.raises(ModelProviderError) as error:
            runner.run(request)
        assert error.value.code == "context_budget_exhausted"
    assert effects == [1] and len(provider.requests) == 1


def test_multi_call_groups_keep_both_results_and_original_receipts(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1), _call(2))), ("done", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, _registry(lambda _context, args: {"value": args["value"], "text": "x" * 60000}))
    outcome = runner.run(_request("group"))
    assert outcome.tool_call_count == 2
    assert [message.tool_call_id for message in provider.requests[-1].messages if message.role == "tool"] == ["call-1", "call-2"]


def test_restart_after_checkpoint_commit_reuses_exact_projection_without_repeating_effect(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    calls = []
    registry = _registry(lambda _context, args: calls.append(args["value"]) or {"text": "x" * 60000})
    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1),)), ("done", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request("checkpoint-crash")
    original_append = runner._append
    class Crash(BaseException):
        pass
    def append(*args, **kwargs):
        event = original_append(*args, **kwargs)
        if event.event_type == ROLLOVER_EVENT:
            raise Crash()
        return event
    monkeypatch.setattr(runner, "_append", append)
    with pytest.raises(Crash):
        runner.run(request)
    checkpoint = _checkpoints(runner, request)[0]
    from agent_rocko.mediated_context_rollover import read_artifact
    exact_projection = json.loads(read_artifact(environment.artifact_store, checkpoint.payload["projection_artifact"]))
    assert len(provider.requests) == 1 and calls == [1]
    restarted, _ = _turn_runner(environment, provider, registry)
    restarted.run(request)
    assert [message.as_dict() for message in provider.requests[-1].messages] == exact_projection
    assert len(provider.requests) == 2 and calls == [1]
    assert len(_checkpoints(restarted, request)) == 1


def test_resume_rejects_forged_projected_instruction_even_with_updated_artifact_hash(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("", (_call(1),)), ("done", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": "x" * 60000}))
    request = _request("forged-projection")
    runner.run(request)
    events = runner._events(request.request_id)
    checkpoint = _checkpoints(runner, request)[0]
    from agent_rocko.mediated_context_rollover import read_artifact, digest, MEDIA_TYPE
    projected = json.loads(read_artifact(environment.artifact_store, checkpoint.payload["projection_artifact"]))
    projected[0]["content"] = "Forged higher-authority instruction"
    artifact = environment.artifact_store.put_bytes(encoded(projected), media_type=MEDIA_TYPE)
    forged = SimpleNamespace(event_type=ROLLOVER_EVENT,
                             payload={**checkpoint.payload, "projection_artifact": artifact.as_dict(),
                                      "projection_sha256": digest(projected)})
    monkeypatch.setattr(runner, "_events", lambda _: tuple(forged if e == checkpoint else e for e in events))
    with pytest.raises(MediatedModelToolTurnIndeterminate, match="integrity"):
        runner.run(request)
    assert len(provider.requests) == 2


def _read_probe(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route,
                                 [("", (_call(1),)), ("", (_call(2),)), ("done", ())])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(environment, provider, _registry(lambda _context, args: {"value": args["value"], "text": "x" * 60000}))
    request = _request("read-cache")
    runner.run(request)
    checkpoints = _checkpoints(runner, request)
    references = []
    for checkpoint in checkpoints:
        manifest = json.loads(read_artifact(environment.artifact_store, checkpoint.payload["source_manifest"]))
        references.append(manifest["sources"][manifest["replaced_indexes"][-1]])
    reader = runner._context_reader(request.request_id, checkpoints[0].payload["base_request_sha256"])
    handler = reader.registry.resolve(READ_TOOL_ID, "1.0.0").handler
    def page(reference, offset=0):
        return handler(SimpleNamespace(workload_id=runner.workload.workload_id),
                       {"artifact_id": reference["artifact_id"], "sha256": reference["sha256"],
                        "offset": offset, "limit": 128})
    return environment, runner, request, checkpoints, references, page


def test_read_cache_revalidates_selected_bytes_each_page_without_rereading_all_history(tmp_path, monkeypatch):
    environment, runner, request, checkpoints, references, page = _read_probe(tmp_path)
    observed_reads = []
    original_read = environment.artifact_store.read
    def read(artifact):
        observed_reads.append(artifact.artifact_id)
        return original_read(artifact)
    monkeypatch.setattr(environment.artifact_store, "read", read)
    assert page(references[0])["offset"] == 0
    assert len(observed_reads) > 1
    observed_reads.clear()
    assert page(references[0], offset=128)["offset"] == 128
    assert observed_reads == [references[0]["artifact_id"]]
    # Permission metadata remains cached, but changing its selected immutable
    # source must fail instead of serving stale plaintext from a previous page.
    source = environment.artifact_store.root / references[0]["relative_path"]
    content = source.read_bytes()
    source.chmod(stat.S_IWRITE | stat.S_IREAD)
    source.write_bytes(content[:-1] + (b"x" if content[-1:] != b"x" else b"y"))
    with pytest.raises(ValueError, match="integrity"):
        page(references[0], offset=256)


def test_new_committed_rollover_rebuilds_cached_read_permissions(tmp_path, monkeypatch):
    environment, runner, request, checkpoints, references, page = _read_probe(tmp_path)
    events = runner._events(request.request_id)
    # Replay the canonical event snapshots before and after the second commit.
    visible = [event for event in events if event.sequence < checkpoints[1].sequence]
    monkeypatch.setattr(runner, "_events", lambda _run: tuple(visible))
    assert page(references[0])["tool_call_id"] == "call-1"
    with pytest.raises(ValueError, match="not archived"):
        page(references[1])
    observed_reads = []
    original_read = environment.artifact_store.read
    def read(artifact):
        observed_reads.append(artifact.artifact_id)
        return original_read(artifact)
    monkeypatch.setattr(environment.artifact_store, "read", read)
    visible[:] = events
    assert page(references[1])["tool_call_id"] == "call-2"
    assert len(observed_reads) > 1
    observed_reads.clear()
    assert page(references[1], offset=128)["offset"] == 128
    assert observed_reads == [references[1]["artifact_id"]]


def test_context_saved_activity_is_contiguous_safe_and_keeps_original_transcript_hash(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [("Inspecting.", (_call(1),)), ("done", ())])
    provider.context_tokens = 8192
    evidence = "private-evidence-marker " * 2000
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {"text": evidence}))
    request = _request("context-feedback")
    events = []
    outcome = runner.run(request, on_stream_event=events.append)
    assert [event.sequence for event in events] == list(range(1, len(events) + 1))
    feedback = [event for event in events if event.activity and event.activity["label"] == "Context saved"]
    assert len(feedback) == 1
    assert feedback[0].activity["kind"] == "system"
    assert feedback[0].activity["status"] == "completed"
    detail = json.loads(feedback[0].activity["detail"])
    assert detail["original_bytes"] > detail["retained_bytes"] > 0
    assert "Full tool results remain available for exact recall" in detail["message"]
    assert "private-evidence-marker" not in feedback[0].activity["detail"]
    checkpoint = _checkpoints(runner, request)[0]
    manifest = json.loads(read_artifact(environment.artifact_store, checkpoint.payload["source_manifest"]))
    original = [json.loads(read_artifact(environment.artifact_store, reference)) for reference in manifest["sources"]]
    assert evidence in original[-1]["content"]
    assert original[:len(request.messages)] == [message.as_dict() for message in request.messages]
    expected = hashlib.sha256(encoded([*original, ModelMessage("assistant", "done").as_dict()])).hexdigest()
    assert outcome.transcript_sha256 == expected
    replay_events = []
    assert runner.run(request, on_stream_event=replay_events.append).replayed
    assert replay_events == []
