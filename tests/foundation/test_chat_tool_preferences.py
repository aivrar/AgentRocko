"""Reuse scoped discovery without widening tools, context or replay budgets."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError
from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending, MediatedModelToolWorkload
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _approve, _request
from .test_mediated_tool_execution import (
    _environment, _fixture_registry, _large_visible_registry, _ScriptedProvider,
)
from .test_orchestrator_fabric import _mediated_chat_fabric, _ToolExecutor


def compose(env, provider, registry, recent):
    return compose_mediated_harness_operation(
        provider, env.graph, env.broker, env.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1,
                                 env.lease_id, env.fencing_token),
        workspace_root=env.root, registry=registry, recent_tool_ids=recent,
    )


def test_real_chat_retains_successful_discovery_within_its_own_conversation(tmp_path, monkeypatch):
    worker = _ToolExecutor([
        ('', (ModelToolCall('known', 'tool_schema', {'tool_id': 'application.system.health'}),
              ModelToolCall('unknown', 'tool_schema', {'tool_id': 'application.nonexistent'}))),
        ('', (ModelToolCall('health', 'application_system_health', {'payload': {}}),)),
        ('Inspected.', ()), ('Inspected.', ()),  # Source313a: a look-only turn is told once, so the answer is sent again.
        ('', (ModelToolCall('again', 'application_system_health', {'payload': {}}),)),
        ('Current health checked.', ()), ('Current health checked.', ()),
        ('Optional history was unavailable.', ()),
    ])
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    fabric.chat(capsule_id='rocko', request_id='first', prompt='Read health.')
    capsule = fabric._chat_capsule('rocko')
    assert fabric._recent_chat_tool_ids(capsule, 'second') == ('application.system.health',)
    foreign = replace(capsule, capsule_id='other', session=replace(capsule.session, session_id='other'))
    assert fabric._recent_chat_tool_ids(foreign, 'second') == ()

    fabric.chat(capsule_id='rocko', request_id='second', prompt='Continue.')
    assert len(worker.requests) == 7 and len(calls) == 2
    request = worker.requests[4]  # The second chat's first call.
    assert 'application_system_health' in {tool.name for tool in request.tools}
    assert any('Invoke those tools directly' in message.content for message in request.messages)
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', 'second')
    markers = fabric.event_store.read_stream_events_by_type(
        fabric._operation_authority(operation_id).stream_id, POLICY_EVENT)
    assert len(markers) == 1
    assert markers[0].payload['preferred_tool_ids'] == ['application.system.health']
    assert markers[0].payload['run_limits']['max_turns'] == 8

    original_read = fabric.event_store.read_stream_events_by_type
    def malformed_old_operation(stream, event_type, **kwargs):
        rows = original_read(stream, event_type, **kwargs)
        if event_type == 'mediated_tool.prepared':
            return tuple(SimpleNamespace(event_hash=row.event_hash,
                         payload={**row.payload, 'invocation': []}) for row in rows)
        return rows
    monkeypatch.setattr(fabric.event_store, 'read_stream_events_by_type', malformed_old_operation)
    assert fabric._recent_chat_tool_ids(capsule, 'third') == ()

    def damaged_old_operation(stream, event_type, **kwargs):
        if event_type == 'mediated_tool.prepared':
            raise HarnessEventStoreIntegrityError('old operation damaged')
        return original_read(stream, event_type, **kwargs)
    monkeypatch.setattr(fabric.event_store, 'read_stream_events_by_type', damaged_old_operation)
    result = fabric.chat(capsule_id='rocko', request_id='third', prompt='Answer only.')
    assert result['result']['content'] == 'Optional history was unavailable.\n\nHost record for this turn: no workflow was started and no file changed.'
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('context_tokens', [8192, 16384])
def test_recent_tools_reach_first_request_without_extra_lookup_or_context_growth(tmp_path, context_tokens):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Done.', ())])
    provider.context_tokens = context_tokens
    registry = _large_visible_registry()
    request = ModelRequest('preferences', (ModelMessage('user', 'Continue the task.'),),
                           max_output_tokens=1024, stream=False)
    cold = compose(env, provider, registry, None).runner
    ordinary, _, _ = cold._turn_catalog(request, request.messages, set(), context_version=13)
    assert 'fixture_tool_047' not in {tool.name for tool in ordinary}
    runner = compose(env, provider, registry, lambda: (
        'application.forbidden', 'fixture.tool_047', 'fixture_tool_046', 'fixture.tool_047',
    )).runner
    outcome = runner.run(request)
    sent = provider.requests[0]
    assert outcome.turn_count == 1 and outcome.tool_call_count == 0
    assert {'fixture_tool_047', 'fixture_tool_046'} <= {tool.name for tool in sent.tools}
    assert not any('forbidden' in tool.name for tool in sent.tools)
    assert len(sent.tools) <= runner._context_tool_limit(context_tokens)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context_tokens
    policy = next(event for event in runner._events(request.request_id) if event.event_type == POLICY_EVENT)
    assert policy.payload['preferred_tool_ids'] == ['fixture.tool_047', 'fixture.tool_046']


def test_recent_schema_too_large_for_small_context_is_omitted_without_blocking_chat(tmp_path):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Small context still works.', ())])
    provider.context_tokens = 8192
    old = _large_visible_registry()
    registry = MediatedToolRegistry()
    for index in range(48):
        entry = old.resolve(f'fixture.tool_{index:03d}', '1.0.0')
        definition = entry.definition
        if index == 47:
            # The current definition is larger than its previous version. Only
            # its ID is remembered; the old, smaller schema cannot leak back in.
            definition = replace(definition, argument_schema={
                'type': 'object', 'additionalProperties': False,
                'properties': {'choice': {'type': 'string', 'enum': [str(i) + 'x' * 400 for i in range(50)]}},
                'required': ['choice'],
            })
        registry.register(definition, entry.handler, argument_validator=entry.argument_validator)
    registry.seal()
    runner = compose(env, provider, registry, lambda: ('fixture.tool_047',)).runner
    result = runner.run(_request('small-context'))
    assert result.final_result.content == 'Small context still works.'
    assert 'fixture_tool_047' not in {tool.name for tool in provider.requests[0].tools}
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, provider.requests[0]),
                                        provider.requests[0].max_output_tokens) <= 8192


def test_new_explicit_tool_outranks_unrelated_history_within_small_page(tmp_path):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Done.', ())])
    provider.context_tokens = 8192
    runner = compose(env, provider, _large_visible_registry(),
                     lambda: tuple(f'fixture.tool_{i:03d}' for i in range(20, 32))).runner
    runner.run(ModelRequest('new-task', (ModelMessage('user', 'Use fixture.tool_009.'),),
                            max_output_tokens=512, stream=False))
    names = {tool.name for tool in provider.requests[0].tools}
    assert 'fixture_tool_009' in names
    assert len(names) <= 8


@pytest.mark.parametrize('retain_preferences,saved_page', [(False, False), (True, False), (True, True)])
def test_resume_keeps_saved_schema_preference_and_permission_exactly(tmp_path, monkeypatch, retain_preferences, saved_page):
    env = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda _context, args: effects.append(args['value']) or args,
                                 effect='workspace_write')
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('write', 'fixture_operation', {'value': 5}),)), ('Complete.', ()),
    ])
    provider.context_tokens = 65536
    first = compose(env, provider, registry, (lambda: ('fixture.operation',)) if retain_preferences else None)
    append = first.runner._append
    def record_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT and not saved_page:
            kwargs['payload'].pop('recent_schema_page_bytes', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(first.runner, '_append', record_policy)
    with pytest.raises(MediatedModelToolApprovalPending) as pending:
        first.runner.run(_request('saved-preferences'))
    assert effects == []  # A preference never supplies write approval.
    assert first.runner.last_tool_visibility['optional_schema_target_bytes'] == (32768 if saved_page else 24576)
    _approve(first.executor, env, pending.value, 1)
    def must_not_rescan():
        pytest.fail('Resumed or completed work must use its saved preference snapshot')
    resumed = compose(env, provider, registry, must_not_rescan)
    result = resumed.runner.run(_request('saved-preferences'))
    assert effects == [5] and result.final_result.content == 'Complete.'
    assert resumed.runner.last_tool_visibility['optional_schema_target_bytes'] == 24576  # Used preference consumed.
    assert len(provider.requests) == 2
    for request in provider.requests:
        assert any('Invoke those tools directly' in m.content for m in request.messages) == retain_preferences
    assert resumed.runner.run(_request('saved-preferences')).replayed
    assert effects == [5] and len(provider.requests) == 2


@pytest.mark.parametrize('context_tokens,complete', [(16384, False), (32768, True), (65536, True)])
def test_recent_orchestration_schemas_fit_without_repeated_discovery(tmp_path, context_tokens, complete):
    from agent_rocko.application_services import ApplicationServiceRegistry
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service, _status
    from agent_rocko.harness_routing import default_harness_routing_policy

    services = ApplicationServiceRegistry()
    for capability in ('orchestrators.read', 'orchestrators.manage', 'contracts.read', 'models.fleet'):
        fixture = _specialist_service(capability, [])
        definition = fixture.definition(capability)
        services.declare(definition)
        services.bind(capability, lambda _context, payload: payload, lambda cap=capability: _status(cap))
    services.freeze()
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id='capsule/rocko', discovery_version=39), discovery_version=39)
    preferred = ('application.orchestrators.read', 'application.orchestrators.create_workflow',
                 'application.models.fleet', 'application.contracts.read',
                 'application.orchestrators.create', 'application.orchestrators.run_workflow')
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        'chat', env.binding.route, core_system_prompt='Core'))
    provider = _ScriptedProvider(env.binding.route, [('Schemas available.', ())])
    provider.context_tokens = context_tokens
    runner = compose(env, provider, registry, lambda: preferred).runner
    request = ModelRequest('recent-page', (ModelMessage('user', 'Continue.'),), max_output_tokens=1024)
    assert set(preferred) <= {binding.tool_id for binding in runner.catalog.bindings}
    legacy, _, _ = runner._turn_catalog(request, request.messages, set(),
        context_version=13, preferred_tool_ids=preferred)
    assert not all(tool.replace('.', '_') in {t.name for t in legacy} for tool in preferred)
    runner.run(request)
    visible = {t.name for t in provider.requests[0].tools}
    assert all(tool.replace('.', '_') in visible for tool in preferred) is complete
    assert runner.last_tool_visibility['optional_schema_target_bytes'] <= (32768 if complete else 24576)
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, provider.requests[0]), 1024) <= context_tokens
