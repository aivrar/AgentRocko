"""Exact lookup names aid discovery without authorizing or hiding any tool."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import POLICY_EVENT, MediatedModelToolTurnIndeterminate
from agent_rocko.application_services import ApplicationServiceDefinition, ApplicationServiceRegistry
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_leading_tool_schema_page import setup
from .test_mediated_discovery_versions import _registry
from .test_mediated_tool_execution import _ScriptedProvider, _turn_runner
from .test_orchestrator_tool_preflight import environment


def choices(definitions):
    lookup = next(d for d in definitions if d.name == 'tool_schema')
    return lookup.as_dict()['parameters']['properties']['tool_id'].get('enum')


def test_new_api_run_names_complete_authorized_catalog_without_changing_tools(tmp_path):
    runner, provider, request = setup(tmp_path)
    before, _, _ = runner._turn_catalog(request, request.messages, set(),
                                       context_version=13, fit_leading_tool_schema=2)
    runner.run(request)
    sent = provider.requests[0]
    ids = choices(sent.tools)
    assert ids is not None
    assert ids == sorted(b.tool_id for b in runner.catalog.bindings)
    assert 'application.models.manage' in ids
    assert 'application_models_manage' not in {d.name for d in sent.tools}
    assert {d.name for d in sent.tools} == {d.name for d in before}
    assert [d for d in sent.tools if d.name != 'tool_schema'] == [d for d in before if d.name != 'tool_schema']
    assert choices(runner.catalog.definitions) is None  # Canonical execution catalog is unchanged.
    assert sent.messages[-2] == request.messages[0]
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                        sent.max_output_tokens) <= provider.context_tokens
    assert runner.run(request).replayed and len(provider.requests) == 1


def test_scoped_choices_can_fetch_and_promote_only_a_visible_schema(tmp_path):
    env = environment(tmp_path)
    registry = _registry(43, allowed=('history.read',))
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('lookup', 'tool_schema', {'tool_id': 'application.history.read'}),)),
        ('Schema inspected only.', ()),
        ('Schema inspected only.', ()),  # Source337a triage: Source313a asks once more after a turn that only looked things up.
    ])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    _, _, request = setup(tmp_path / 'request-only')
    request = replace(request, messages=(ModelMessage('user', 'Inspect available history schema.'),))
    result = runner.run(request)
    assert 'application.history.read' in choices(provider.requests[0].tools)
    assert 'application.contracts.read' not in choices(provider.requests[0].tools)
    assert 'application_orchestrators_create' not in {d.name for d in provider.requests[1].tools}
    assert 'application_history_read' in {d.name for d in provider.requests[1].tools}
    assert len(result.tool_receipts) == 1 and result.tool_receipts[0].status == 'succeeded'


def test_crowded_request_omits_entire_index_and_preserves_existing_page(tmp_path):
    runner, provider, request = setup(tmp_path, context=8192)
    request = replace(request, max_output_tokens=512,
        messages=(ModelMessage('system', 'x' * 19900), ModelMessage('user', 'Hello.')))
    before = runner._turn_catalog(request, request.messages, set(), context_version=13)
    after = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                 schema_lookup_choices=True)
    assert choices(after[0]) is None
    assert after == before
    encoded = encode_http_model_request(provider.route, replace(request, tools=after[0]))
    assert estimate_http_context_tokens(encoded, request.max_output_tokens) <= provider.context_tokens


def test_saved_run_without_choice_flag_keeps_exact_old_request_on_resume(tmp_path, monkeypatch):
    runner, provider, request = setup(tmp_path)
    original_append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('schema_lookup_choices', None)
        return original_append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    load = runner._load_task_budget
    def interrupt(*args, **kwargs):
        raise RuntimeError('interrupted before provider call')
    monkeypatch.setattr(runner, '_load_task_budget', interrupt)
    with pytest.raises(RuntimeError, match='interrupted before provider call'):
        runner.run(request)
    monkeypatch.setattr(runner, '_append', original_append)
    monkeypatch.setattr(runner, '_load_task_budget', load)
    runner.run(request)
    assert choices(provider.requests[0].tools) is None
    assert runner.run(request).replayed and len(provider.requests) == 1


def test_enabled_index_reconstructs_exact_next_request_after_lookup(tmp_path, monkeypatch):
    env = environment(tmp_path)
    registry = _registry(43, allowed=('history.read',))
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('lookup-before-restart', 'tool_schema', {'tool_id': 'application.history.read'}),)),
        ('Schema available after restart.', ()),
        ('Schema available after restart.', ()),  # Source337a triage: Source313a asks once more after a turn that only looked things up.
    ])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    from agent_rocko.model_provider import ModelRequest
    request = ModelRequest('resume-index', (ModelMessage('user', 'Inspect history schema.'),), max_output_tokens=512)
    build = runner._turn_request
    captured = []
    def interrupt(base, messages, turn, definitions):
        candidate = build(base, messages, turn, definitions)
        if turn == 2:
            captured.append(encode_http_model_request(provider.route, candidate))
            raise RuntimeError('interrupted after saved schema lookup')
        return candidate
    monkeypatch.setattr(runner, '_turn_request', interrupt)
    with pytest.raises(RuntimeError, match='interrupted after saved schema lookup'):
        runner.run(request)
    assert len(provider.requests) == 1 and choices(provider.requests[0].tools)
    resumed, _ = _turn_runner(env, provider, registry)
    result = resumed.run(request)
    assert encode_http_model_request(provider.route, provider.requests[1]) == captured[0]
    assert len(provider.requests) == 3 and len(result.tool_receipts) == 1
    assert resumed.run(request).replayed and len(provider.requests) == 3


def test_large_catalog_keeps_unrestricted_lookup_instead_of_incomplete_enum(tmp_path):
    services = ApplicationServiceRegistry()
    names = [f'fixture.item{i:02d}.' + 'longname' * 8 for i in range(60)]
    for name in names:
        services.declare(ApplicationServiceDefinition(name, 'Bounded fixture only.'))
    services.freeze()
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko',
        discovery_version=43, catalog_snapshot={'capabilities': [
            {'capability_id': name, 'status': {'accepts_requests': True}} for name in names]})
    registry = default_mediated_tool_registry(application_tool_catalog=catalog,
        include_model_discovery=True, discovery_version=43)
    env = environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    provider.context_tokens = 32768
    runner, _ = _turn_runner(env, provider, registry)
    from agent_rocko.model_provider import ModelRequest
    request = ModelRequest('large-index', (ModelMessage('user', 'Hello.'),), max_output_tokens=512)
    old = runner._turn_catalog(request, request.messages, set(), context_version=13)
    new = runner._turn_catalog(request, request.messages, set(), context_version=13,
                               schema_lookup_choices=True)
    assert len(runner.catalog.bindings) > 60
    assert choices(new[0]) is None and old == new


def test_native_tool_ownership_remains_outside_host_lookup_index(tmp_path):
    runner, provider, request = setup(tmp_path)
    runner.native_tool_owner = True
    old = runner._turn_catalog(request, request.messages, set(), context_version=13)
    new = runner._turn_catalog(request, request.messages, set(), context_version=13,
                               schema_lookup_choices=True)
    assert old == new and new[0] == ()


@pytest.mark.parametrize('flag', [True, 0, 2, '1'])
def test_invalid_saved_choice_policy_rejected_before_provider(tmp_path, monkeypatch, flag):
    runner, provider, request = setup(tmp_path)
    append = runner._append
    def bad_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload']['schema_lookup_choices'] = flag
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', bad_policy)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='schema-lookup'):
        runner.run(request)
    assert not provider.requests
