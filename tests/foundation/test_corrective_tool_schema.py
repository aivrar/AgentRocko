"""A rejected generic call reveals one authorized exact schema, never an effect."""
from dataclasses import replace
import json

import pytest

from agent_rocko.corrective_tool_schema import corrective_tool_id, SOURCE_TOOL, SOURCE_VERSION
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate, POLICY_EVENT
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _executor, _turn_runner, _ScriptedProvider
from .test_orchestrator_tool_preflight import environment, registry_for, invocation


TARGET = 'application.orchestrators.create_workflow'
BAD = {'payload_json': '{"action":"create_workflow","tasks":[]}'}


def rejected_receipt(env, registry):
    with pytest.raises(MediatedToolExecutionError) as caught:
        _executor(env, registry).execute(invocation(env, BAD['payload_json'], version=SOURCE_VERSION), env.binding)
    return caught.value.receipt


def test_exact_schema_is_offered_once_and_reconstructed_after_interruption(tmp_path, monkeypatch):
    env, calls = environment(tmp_path), []
    registry = registry_for(42, calls)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('bad-first', 'application_orchestrators_manage', BAD),)),
        ('', (ModelToolCall('typed-attempt', 'application_orchestrators_create_workflow', {}),)),
        ('', (ModelToolCall('bad-repeat', 'application_orchestrators_manage', BAD),)),
        ('No workflow was created.', ()),
    ])
    provider.context_tokens = 16384
    request = replace(_request('corrective-schema'), max_output_tokens=2048)
    runner, _ = _turn_runner(env, provider, registry)
    append = runner._append
    def corrective_only_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            # Preserve the existing C236 policy: discovery repair must still
            # work when the later first-page sizing option was never saved.
            kwargs['payload'].pop('fit_leading_tool_schema', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', corrective_only_policy)
    original = runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            assert promoted == {TARGET}
            raise RuntimeError('interrupted after durable rejection')
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = interrupt
    with pytest.raises(RuntimeError, match='interrupted after durable rejection'):
        runner.run(request)
    assert len(provider.requests) == 1
    assert 'application_orchestrators_create_workflow' not in {t.name for t in provider.requests[0].tools}
    runner, _ = _turn_runner(env, provider, registry)
    original = runner._context_messages
    offers = []
    def observe(base, messages, sha, turn, promoted, **kwargs):
        offers.append(set(promoted))
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = observe
    result = runner.run(request)
    assert offers == [set(), {TARGET}, set(), set()]
    assert len(provider.requests) == 4 and not calls
    assert result.tool_receipts[0].replayed
    assert all(r.decision == 'deny' and r.prepared_event_hash is None and r.approval_id is None
               for r in result.tool_receipts)
    tool = next(t for t in provider.requests[1].tools if t.name == 'application_orchestrators_create_workflow')
    expected = registry.schema(TARGET, env.binding)['argument_schema']
    assert tool.as_dict()['parameters'] == expected
    assert all(estimate_http_context_tokens(encode_http_model_request(provider.route, r), r.max_output_tokens)
               <= provider.context_tokens for r in provider.requests)
    assert runner.run(request).replayed and len(provider.requests) == 4


def test_old_saved_policy_without_flag_does_not_change_requests(tmp_path, monkeypatch):
    env, calls = environment(tmp_path), []
    registry = registry_for(42, calls)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('bad-old', 'application_orchestrators_manage', BAD),)),
        ('No workflow created.', ()),
    ])
    provider.context_tokens = 16384
    runner, _ = _turn_runner(env, provider, registry)
    append = runner._append
    def old_append(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'] = {k: v for k, v in kwargs['payload'].items() if k not in {'corrective_tool_schema', 'fit_leading_tool_schema'}}
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_append)
    request = replace(_request('old-policy'), max_output_tokens=2048)
    original = runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            assert not promoted
            raise RuntimeError('saved old policy')
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = interrupt
    with pytest.raises(RuntimeError, match='saved old policy'):
        runner.run(request)
    resumed, _ = _turn_runner(env, provider, registry)
    result = resumed.run(request)
    assert result.tool_receipts[0].replayed and not calls
    assert all('application_orchestrators_create_workflow' not in {t.name for t in r.tools}
               for r in provider.requests)


@pytest.mark.parametrize('value', [True, 0, 2, '1'])
def test_saved_policy_rejects_unknown_correction_version(tmp_path, value):
    env = environment(tmp_path)
    runner, _ = _turn_runner(env, _ScriptedProvider(env.binding.route, []), registry_for(42, []))
    sha = '1' * 64
    append = runner._append
    def invalid_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'] = {**kwargs['payload'], 'corrective_tool_schema': value}
        return append(*args, **kwargs)
    runner._append = invalid_policy
    runner._initialize_context_policy('policy-check', sha)
    events = runner._events('policy-check')
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='corrective-schema policy'):
        runner._context_policy_version(events, sha)


def test_suggestions_are_from_action_and_allowed_catalog_not_error_text(tmp_path):
    env, calls = environment(tmp_path), []
    registry = registry_for(42, calls)
    receipt = rejected_receipt(env, registry)
    for action, target in [('create', 'application.orchestrators.create'), ('create_workflow', TARGET)]:
        assert corrective_tool_id(SOURCE_TOOL, SOURCE_VERSION,
            {'payload_json': json.dumps({'action': action})}, receipt, {target}) == target
    for raw in ('{', 'null', '[]', '{"action":[]}', '{"action":"delete"}',
                '{"message":"application.orchestrators.create_workflow"}',
                '[' * 1200 + '0' + ']' * 1200, ' ' * 65537):
        assert corrective_tool_id(SOURCE_TOOL, SOURCE_VERSION, {'payload_json': raw}, receipt, {TARGET}) is None
    assert corrective_tool_id(SOURCE_TOOL, SOURCE_VERSION, BAD, receipt, set()) is None
    assert corrective_tool_id(SOURCE_TOOL, '1.1.0', BAD, receipt, {TARGET}) is None
    assert corrective_tool_id('tool.schema', SOURCE_VERSION, BAD, receipt, {TARGET}) is None
    prepared = replace(receipt, decision='allow', prepared_event_hash='2' * 64, error_code='handler_failed')
    assert corrective_tool_id(SOURCE_TOOL, SOURCE_VERSION, BAD, prepared, {TARGET}) is None


def test_routed_catalog_cannot_gain_missing_target(tmp_path):
    env, calls = environment(tmp_path), []
    source = registry_for(42, calls).resolve(SOURCE_TOOL, SOURCE_VERSION)
    registry = MediatedToolRegistry()
    registry.register(source.definition, source.handler, argument_validator=source.argument_validator)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('bad', 'application_orchestrators_manage', BAD),)), ('No effects.', ()),
    ])
    runner, _ = _turn_runner(env, provider, registry)
    runner.run(_request('no-target'))
    assert all({t.name for t in r.tools} == {'application_orchestrators_manage'} for r in provider.requests)
    assert not calls


def test_corrective_schema_that_does_not_fit_is_deferred_and_the_turn_goes_on(tmp_path, monkeypatch):
    # Source337a triage: since context v36 a corrective schema the page deferred for context is not offered, so the
    # turn goes on without it rather than refusing (it was written when the offer overflowed and refused).
    env, calls = environment(tmp_path), []
    full = registry_for(42, calls)
    registry = MediatedToolRegistry()
    for tool in (SOURCE_TOOL, TARGET):
        entry = full._entries[tool]
        registry.register(entry.definition, entry.handler, argument_validator=entry.argument_validator)
    registry.seal()
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('bad', 'application_orchestrators_manage', BAD),)),
        ('No workflow was created.', ()),
    ])
    provider.context_tokens = 8192
    runner, _ = _turn_runner(env, provider, registry)
    context_messages = runner._context_messages
    def advertise_source(base, messages, sha, turn, promoted, **kwargs):
        # This fixture tests corrective overflow, not whether first-page discovery
        # happens to advertise the generic source in the smaller context.
        if turn == 1:
            promoted.add(SOURCE_TOOL)
        return context_messages(base, messages, sha, turn, promoted, **kwargs)
    monkeypatch.setattr(runner, '_context_messages', advertise_source)
    request = replace(_request('small-context'), max_output_tokens=4096,
                      messages=(ModelMessage('user', 'Use application.orchestrators.manage.'),))
    runner.run(request)
    assert list(runner.last_tool_visibility['deferred_known_tool_ids']) == [TARGET]
    sent = provider.requests[-1]
    assert TARGET.replace('.', '_') not in {d.name for d in sent.tools}
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= 8192
    assert len(provider.requests) == 2 and not calls
