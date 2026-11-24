"""Exact reader pages must reach a model before becoming archivable again."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import (
    POLICY_EVENT, ROLLOVER_EVENT, READ_TOOL_NAME, encoded, read_artifact,
    create_projection, validate_projection, reference_row, digest, media_type,
)
from agent_rocko.mediated_model_tools import (
    MediatedModelToolApprovalPending, MediatedModelToolTurnIndeterminate,
)
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _approve, _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


@pytest.fixture(params=[3, 4], autouse=True)
def context_version(request, monkeypatch):
    from .test_stable_host_feedback import pin_legacy_system_feedback
    pin_legacy_system_feedback(monkeypatch)
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", request.param)
    return request.param


def _read(offset=0):
    return ModelToolCall(f"read-{offset}", READ_TOOL_NAME, {"result": 1, "offset": offset, "limit": 2048})


def _large_base(name, size):
    return replace(_request(name), messages=(
        ModelMessage("system", "Keep all exact instructions. " + "x" * size),
        ModelMessage("user", "Read exact evidence and its next page; never repeat an effect."),
    ), max_output_tokens=2048)


def _setup(tmp_path, responses, size=10500):
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or {"text": "needle " + "x" * 45000})
    provider = _ScriptedProvider(env.binding.route, responses)
    provider.context_tokens = 8192
    runner, executor = _turn_runner(env, provider, registry)
    return env, provider, registry, runner, executor, effects, _large_base("reader-delivery", size)


def _events(runner, request, kind):
    return [e for e in runner._events(request.request_id) if e.event_type == kind]


def _artifact_snapshot(env):
    return {p.relative_to(env.artifact_store.root).as_posix(): p.read_bytes()
            for p in env.artifact_store.root.rglob("*") if p.is_file()}


def test_fresh_reader_page_survives_soft_target_and_actual_next_provider_request(tmp_path, context_version):
    env, provider, _reg, runner, _ex, effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(),)), ("done", ())])
    streams = []
    outcome = runner.run(request, on_stream_event=streams.append)
    assert _events(runner, request, POLICY_EVENT)[0].payload["context_version"] == context_version
    next_request = provider.requests[2]
    page = json.loads(next_request.messages[-1].content)["result"]
    assert page["offset"] == 0 and page["next_offset"] == 2048 and "needle" in page["text"]
    checkpoint = _events(runner, request, ROLLOVER_EVENT)[-1]
    projected = json.loads(read_artifact(env.artifact_store, checkpoint.payload["projection_artifact"], version=context_version))
    assert checkpoint.payload["message_budget_bytes"] * 3 // 4 < len(encoded(projected)) <= checkpoint.payload["message_budget_bytes"]
    provider_rows = [m.as_dict() for m in next_request.messages]
    assert provider_rows[0]['role'] == 'system'
    prefix = request.messages[0].content + '\n\n'
    assert provider_rows[0]['content'].startswith(prefix + 'Host execution limits:')
    assert 'Model turn 3 of 8; 62 tool calls remain.' in provider_rows[0]['content']
    provider_rows[0] = request.messages[0].as_dict()
    assert provider_rows == projected
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 8192
        assert sent.messages[0].content.startswith(request.messages[0].content + '\n\nHost execution limits:')
        assert sent.messages[1:len(request.messages)] == request.messages[1:]
    assert [e.sequence for e in streams] == list(range(1, len(streams) + 1))
    manifest = json.loads(read_artifact(env.artifact_store, checkpoint.payload["source_manifest"], version=context_version))
    raw = [json.loads(read_artifact(env.artifact_store, ref, version=context_version)) for ref in manifest["sources"]]
    assert raw[-1] == next_request.messages[-1].as_dict()
    assert outcome.transcript_sha256 == digest(raw + [ModelMessage("assistant", "done").as_dict()])
    # The frozen v2 policy hid this exact same fresh page to reach its soft target.
    legacy = create_projection(env.artifact_store, [ModelMessage(**{
        **row, "tool_calls": tuple(ModelToolCall(c["id"], c["function"]["name"],
                                                json.loads(c["function"]["arguments"]))
                                    for c in row.get("tool_calls", ()))
    }) for row in raw], manifest["base_message_count"], checkpoint.payload["message_budget_bytes"], version=2)
    assert json.loads(read_artifact(env.artifact_store, legacy["projection_artifact"], version=2))[-1]["content"] != raw[-1]["content"]
    before = _artifact_snapshot(env)
    assert runner.run(request).replayed
    assert _artifact_snapshot(env) == before and effects == [1] and len(provider.requests) == 3
    assert outcome.tool_call_count == 2


def test_next_offset_pages_are_visible_and_prior_reader_page_can_then_archive(tmp_path, context_version):
    env, provider, _reg, runner, _ex, effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(),)), ("", (_read(2048),)), ("done", ())], size=9000)
    runner.run(request)
    for request_index, offset in ((2, 0), (3, 2048)):
        page = json.loads(provider.requests[request_index].messages[-1].content)["result"]
        assert page["offset"] == offset and page["next_offset"] == offset + 2048
    last = _events(runner, request, ROLLOVER_EVENT)[-1]
    assert last.payload["turn"] == 4
    archived = validate_projection(env.artifact_store, last.payload, version=context_version)
    assert 2 in archived and 3 not in archived
    assert effects == [1] and len(provider.requests) == 4


def test_reader_in_mixed_latest_tool_group_stays_visible_while_large_other_result_archives(tmp_path):
    _env, provider, _reg, runner, _ex, effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(), _call(2))), ("done", ())], size=9000)
    runner.run(request)
    latest = provider.requests[-1].messages
    assert json.loads(latest[-2].content)["result"]["next_offset"] == 2048
    assert json.loads(latest[-1].content)["result"] is None
    assert effects == [1, 2]


def test_self_consistent_projection_cannot_hide_a_protected_reader_page(tmp_path, context_version):
    env, _provider, _reg, runner, _ex, _effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(),)), ("done", ())])
    runner.run(request)
    payload = dict(_events(runner, request, ROLLOVER_EVENT)[-1].payload)
    store = env.artifact_store
    manifest = json.loads(read_artifact(store, payload["source_manifest"], version=context_version))
    rows = [json.loads(read_artifact(store, ref, version=context_version)) for ref in manifest["sources"]]
    projected = json.loads(read_artifact(store, payload["projection_artifact"], version=context_version))
    latest = len(rows) - 1
    manifest["replaced_indexes"].append(latest)
    projected[latest] = reference_row(rows[latest], manifest["sources"][latest], version=context_version, result_number=2)
    payload["source_manifest"] = store.put_bytes(encoded(manifest), media_type=media_type(context_version)).as_dict()
    payload["projection_artifact"] = store.put_bytes(encoded(projected), media_type=media_type(context_version)).as_dict()
    payload["projection_sha256"] = digest(projected)
    with pytest.raises(ValueError, match="hides the latest exact reader response"):
        validate_projection(store, payload, version=context_version)


def test_irreducible_latest_page_fails_before_preparation_without_replaying_reader_or_effect(tmp_path):
    env, provider, registry, runner, _ex, effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(),))], size=13500)
    with pytest.raises(ModelProviderError, match="latest exact reader response") as failure:
        runner.run(request)
    assert failure.value.code == "context_budget_exhausted"
    assert [e.payload["turn"] for e in _events(runner, request, "mediated_model_turn.model_prepared")] == [1, 2]
    before_events, before_artifacts = runner._events(request.request_id), _artifact_snapshot(env)
    resumed, _ = _turn_runner(env, provider, registry)
    with pytest.raises(ModelProviderError, match="latest exact reader response"):
        resumed.run(request)
    assert resumed._events(request.request_id) == before_events and _artifact_snapshot(env) == before_artifacts
    assert len(provider.requests) == 2 and effects == [1]


def test_prepared_restart_reconstructs_identical_visible_page_without_uncertain_dispatch(tmp_path, monkeypatch):
    env, provider, registry, runner, _ex, effects, request = _setup(
        tmp_path, [("", (_call(1),)), ("", (_read(),))])
    class Crash(BaseException):
        pass
    original = runner._append
    def append(*args, **kwargs):
        event = original(*args, **kwargs)
        if event.event_type == "mediated_model_turn.model_prepared" and event.payload["turn"] == 3:
            raise Crash()
        return event
    monkeypatch.setattr(runner, "_append", append)
    with pytest.raises(Crash):
        runner.run(request)
    before_events, before_artifacts = runner._events(request.request_id), _artifact_snapshot(env)
    resumed, _ = _turn_runner(env, provider, registry)
    captured = []
    original_observed = resumed._observed_turn
    def observed(*args, **kwargs):
        if kwargs["turn"] == 3:
            captured.append(kwargs["request"])
        return original_observed(*args, **kwargs)
    monkeypatch.setattr(resumed, "_observed_turn", observed)
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        resumed.run(request)
    assert json.loads(captured[0].messages[-1].content)["result"]["next_offset"] == 2048
    prepared = _events(runner, request, "mediated_model_turn.model_prepared")[-1]
    import hashlib
    assert hashlib.sha256(encoded(captured[0].as_dict())).hexdigest() == prepared.payload["request_sha256"]
    assert resumed._events(request.request_id) == before_events and _artifact_snapshot(env) == before_artifacts
    assert effects == [1] and len(provider.requests) == 2


@pytest.mark.parametrize("version", [1, 2, 3])
def test_legacy_approval_resume_keeps_original_requests_schemas_and_projections(tmp_path, monkeypatch, version):
    env = _environment(tmp_path)
    effects = []
    registry = _registry(lambda _ctx, args: effects.append(args["value"]) or {"text": "x" * 45000}, effect="external_effect")
    provider = _ScriptedProvider(env.binding.route, [("", (_call(1),)), ("", (_call(2),)), ("done", ())])
    provider.context_tokens = 8192
    runner, executor = _turn_runner(env, provider, registry)
    if version == 1:
        runner._initialize_context_policy = lambda *_: 1
    else:
        monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", version)
    request = _request("legacy-approval")
    for n in (1, 2):
        with pytest.raises(MediatedModelToolApprovalPending) as pending:
            runner.run(request)
        _approve(executor, env, pending.value, n)
    saved = [encoded(r.as_dict()) for r in provider.requests]
    before_checkpoints = _events(runner, request, ROLLOVER_EVENT)
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", 4)
    resumed, _ = _turn_runner(env, provider, registry)
    captured = []
    original = resumed._observed_turn
    def observed(*args, **kwargs):
        captured.append(encoded(kwargs["request"].as_dict()))
        return original(*args, **kwargs)
    monkeypatch.setattr(resumed, "_observed_turn", observed)
    resumed.run(request)
    assert captured[:2] == saved
    assert _events(resumed, request, ROLLOVER_EVENT)[:len(before_checkpoints)] == before_checkpoints
    for event in _events(resumed, request, ROLLOVER_EVENT):
        validate_projection(env.artifact_store, event.payload, version=version)
    assert effects == [1, 2] and len(provider.requests) == 3 and resumed.run(request).replayed


def test_exact_http_context_overhead_fails_before_first_provider_preparation(tmp_path):
    env, provider, registry, _runner, _ex, effects, request = _setup(tmp_path, [], size=8000)
    provider.context_tokens = estimate_http_context_tokens(encode_http_model_request(provider.route, request), request.max_output_tokens) - 1
    runner, _ = _turn_runner(env, provider, registry)
    with pytest.raises(ModelProviderError) as failure:
        runner.run(request)
    assert failure.value.code == "context_budget_exhausted"
    assert not _events(runner, request, "mediated_model_turn.model_prepared")
    assert effects == [] and provider.requests == []
