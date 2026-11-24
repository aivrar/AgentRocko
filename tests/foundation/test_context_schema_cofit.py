"""Archival must fit both completed evidence and every required tool schema."""
import json
import hashlib
from dataclasses import replace

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    ROLLOVER_EVENT, create_projection, encoded, read_artifact, validate_projection,
)
from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_context_exact_results import _source
from .test_context_original_exchanges import test_real_runner_history_and_replay_never_repeat_completed_effects as _run_history_replay
from .test_mediated_context_compact import _message
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def _run_fixture(tmp_path):
    env = _environment(tmp_path)
    seen = []
    registry = MediatedToolRegistry()
    for name, description in [('large', 'Large exact schema'), ('small', 'Small exact schema')]:
        registry.register(MediatedToolDefinition(
            tool_id='fixture.' + name, version='1.0.0', description=description,
            category='fixture', effect='read_only', required_authorities=('repository.read', 'tool.invoke'),
            required_skill_ids=('repository.tool-inspect',), approval_required=False, max_result_bytes=65536,
            argument_schema={'type':'object', 'additionalProperties':False,
                'properties':{f'help{i}':{'type':'string','description':'x' * 1000} for i in range(3)} if name=='large' else {},
                'required':[]}),
            lambda _context, _args, name=name: seen.append(name) or {'text': 'z' * 17000 if name=='large' else 'Fresh exact answer ' + 'q' * 3000})
    registry.seal()
    calls = [ModelToolCall('large', 'fixture_large', {}), ModelToolCall('small', 'fixture_small', {})]
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 16384
    runner, _executor = _turn_runner(env, provider, registry)
    request = replace(_request('schema-cofit'), max_output_tokens=2048,
        messages=(ModelMessage('system', 'Immutable authority ' + 's' * 18000), ModelMessage('user', 'Read both once and finish.')))
    version = runner._initialize_context_policy(request.request_id, hashlib.sha256(encoded(request.as_dict())).hexdigest())
    messages = [*request.messages, ModelMessage('assistant','',(calls[0],)), _message(calls[0],{'text':'x'}),
        ModelMessage('assistant','',(calls[1],)), _message(calls[1],{'text':'Fresh exact result'})]
    budget = runner._context_message_budget(request, messages, set(), context_version=version)
    # A completed old result fits the message budget almost exactly. Its large
    # schema also needs room; only the current small call must stay in tool roles.
    filler = budget - len(encoded([m.as_dict() for m in messages])) - 100
    assert filler > 1000
    messages[3] = _message(calls[0],{'text':'z' * (filler+1)})
    return env, provider, registry, runner, request, seen, messages, version, filler+1


def test_archives_completed_calls_only_when_their_schemas_do_not_fit_and_replay_is_exact(tmp_path):
    env, provider, registry, runner, request, seen, messages, version, count = _run_fixture(tmp_path)
    base_hash = hashlib.sha256(encoded(request.as_dict())).hexdigest()
    projected, context_read = runner._context_messages(request, messages, base_hash, 3, set(), context_version=version)
    definitions, _bindings, _visibility = runner._turn_catalog(request, projected, set(), context_read=context_read, context_version=version)
    final = replace(request, messages=tuple(projected), tools=definitions)
    assert final.messages[:2] == request.messages
    assert not any(call.name=='fixture_large' for message in final.messages for call in message.tool_calls)
    # All old text remains available either retained in full or in exact archive.
    assert any('z' * count in message.content for message in final.messages)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, final), final.max_output_tokens) <= provider.context_tokens
    saved = [event for event in runner._events(request.request_id) if event.event_type==ROLLOVER_EVENT]
    assert saved[-1].payload['restore_original_exchanges'] is False
    # Projection replay cannot call the provider or any handler.
    restarted, _executor = _turn_runner(env, provider, registry)
    replay, _read = restarted._context_messages(request, messages, base_hash, 3, set(), context_version=version)
    assert replay == projected and seen == [] and provider.requests == []


def test_saved_version20_keeps_its_previous_schema_capacity_refusal(tmp_path, monkeypatch):
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 20)
    _env, provider, _registry, runner, request, seen, messages, version, _count = _run_fixture(tmp_path)
    with pytest.raises(ModelProviderError, match='required discovery or promoted tool schemas'):
        runner._context_messages(request, messages, hashlib.sha256(encoded(request.as_dict())).hexdigest(), 3, set(), context_version=version)
    assert seen == [] and provider.requests == []


def test_version21_healthy_projection_keeps_original_roles_and_binds_restoration_choice(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=True)
    saved = create_projection(store, messages, 2, 20000, version=21)
    assert saved['restore_original_exchanges'] is True
    assert validate_projection(store, saved, messages=messages, base_count=2, version=21) == messages
    tampered = {**saved, 'restore_original_exchanges':False}
    with pytest.raises(ValueError, match='restoration'):
        validate_projection(store, tampered, messages=messages, base_count=2, version=21)
    rows = json.loads(read_artifact(store, saved['source_manifest'], version=21))
    assert rows['restore_original_exchanges'] is True


def test_version21_archived_choice_retains_exact_results_and_legacy_projection_has_no_new_field(tmp_path):
    store = ImmutableHarnessArtifactStore(tmp_path)
    messages = _source(reader=True)
    saved = create_projection(store, messages, 2, 20000, version=21, restore_original_exchanges=False)
    current = validate_projection(store, saved, messages=messages, base_count=2, version=21)
    assert current[:2] == messages[:2] and current[-2:] == messages[-2:]
    assert not current[2].tool_calls
    body = json.loads(current[2].content)
    assert len(body['archived_tool_exchange']) == 4
    for number, receipt in enumerate(body['archived_tool_exchange']):
        assert receipt['exact_tool_result'] == json.loads(messages[number+3].content)['result']
    legacy = create_projection(store, messages, 2, 20000, version=20)
    assert 'restore_original_exchanges' not in legacy
    assert validate_projection(store, legacy, messages=messages, base_count=2, version=20) == messages
    with pytest.raises(ValueError, match='restoration'):
        create_projection(store, messages, 2, 20000, version=20, restore_original_exchanges=False)


@pytest.mark.parametrize('effect', ['read_only', 'external_effect'])
def test_version21_real_runner_preserves_permission_wait_and_completed_effect_replay(tmp_path, monkeypatch, effect):
    _run_history_replay(tmp_path, monkeypatch, 21, effect)
