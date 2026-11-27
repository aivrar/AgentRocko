"""A relevant large schema can use real spare context without changing old runs."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationServiceRegistry, declare_application_service_catalog
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_model_tools import POLICY_EVENT, MediatedModelToolTurnIndeterminate
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_mediated_tool_execution import _ScriptedProvider, _turn_runner
from .test_orchestrator_tool_preflight import environment


PROMPT = (
    'Create a short tasklist and run these two independent checks in parallel with two workers '
    'and an independent reviewer, then report their reviewed answers. Use the configured coding '
    'and review model routes. All input is supplied here; no files, downloads, shell commands '
    'or external actions are needed.\n'
    '1. From RX-104, QZ-208, RX-309, list just the RX codes in their original order.\n'
    '2. From alpha=7, beta=11, gamma=4, identify the largest entry.\n'
    'Keep this small workflow bounded. The expected result should come back to this conversation '
    'when the work finishes.'
)
TARGET = 'application_orchestrators_create_workflow'


def setup(tmp_path, context=32768, discovery=42):
    env = environment(tmp_path)
    services = ApplicationServiceRegistry()
    definitions = declare_application_service_catalog(services)
    services.freeze()
    snapshot = {'capabilities': [
        {'capability_id': d.capability_id, 'status': {'accepts_requests': True}}
        for d in definitions
    ]}
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko',
        discovery_version=discovery, catalog_snapshot=snapshot)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog,
        include_model_discovery=True, discovery_version=discovery)
    provider = _ScriptedProvider(env.binding.route, [('Captured tools only; no work performed.', ())])
    provider.context_tokens = context
    runner, _ = _turn_runner(env, provider, registry)
    # Isolate this schema-page fixture from the later optional self-inspection
    # bootstrap. Real chat bootstrap selection and permissions are covered in
    # test_chat_self_inspection.py using its independent composition fixture.
    runner._initial_self_inspection_available = lambda: False
    request = ModelRequest('initial-page', (ModelMessage('user', PROMPT),),
                           max_output_tokens=1536, stream=False)
    return runner, provider, request


@pytest.mark.parametrize("discovery", [42, 45])
def test_real_workflow_schema_reaches_first_provider_request(tmp_path, discovery):
    runner, provider, request = setup(tmp_path, discovery=discovery)
    old, _, before = runner._turn_catalog(request, request.messages, set(), context_version=13)
    assert TARGET not in {t.name for t in old}
    runner.run(request)
    sent = provider.requests[0]
    assert TARGET in {t.name for t in sent.tools}
    assert "application_orchestrators_create" in {t.name for t in sent.tools}
    assert {'tool_catalog_page', 'tool_schema'} <= {t.name for t in sent.tools}
    after = runner.last_tool_visibility
    page_bytes = after['schema_bytes'] - after.get('schema_lookup_choice_bytes', 0)
    assert before['optional_schema_target_bytes'] < page_bytes <= 32 * 1024
    assert after.get('schema_lookup_choice_bytes', 0) <= 4096
    assert sent.messages[-2] == request.messages[0]
    assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent),
                                        sent.max_output_tokens) <= provider.context_tokens
    assert len(sent.tools) <= runner._context_tool_limit(provider.context_tokens)
    assert len(provider.requests) == 1  # No service calls, model network, or hidden second turn.


@pytest.mark.parametrize('context,reply,padding', [(8192, 1536, 7000), (16384, 8192, 10000), (32768, 1536, 78000)])
def test_small_or_crowded_requests_keep_discovery_and_the_real_bound(tmp_path, context, reply, padding):
    runner, provider, request = setup(tmp_path, context)
    request = replace(request, max_output_tokens=reply,
        messages=(ModelMessage('system', '.' * padding), *request.messages))
    old, _, before = runner._turn_catalog(request, request.messages, set(), context_version=13)
    new, _, after = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                       fit_leading_tool_schema=2)
    # The large schema cannot fit the actual room, so selection stays unchanged.
    assert old == new and before == after
    assert {'tool_catalog_page', 'tool_schema'} <= {t.name for t in new}
    encoded = encode_http_model_request(provider.route, replace(request, tools=new))
    assert estimate_http_context_tokens(encoded, reply) <= context
    assert not provider.requests


@pytest.mark.parametrize('context', [8192, 16384])
def test_small_context_with_actual_room_can_offer_the_complete_schema(tmp_path, context):
    runner, provider, request = setup(tmp_path, context)
    new, _, after = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                       fit_leading_tool_schema=2)
    assert TARGET in {t.name for t in new}
    assert after['schema_bytes'] <= min(24 * 1024, after['schema_budget_bytes'])
    encoded = encode_http_model_request(provider.route, replace(request, tools=new))
    assert estimate_http_context_tokens(encoded, request.max_output_tokens) <= context
    assert not provider.requests


@pytest.mark.parametrize('policy_version', [1, 2])
def test_no_matching_task_does_not_expand_the_optional_page(tmp_path, policy_version):
    runner, provider, request = setup(tmp_path)
    request = replace(request, messages=(ModelMessage('user', 'Hello.'),))
    before = runner._turn_catalog(request, request.messages, set(), context_version=13)
    after = runner._turn_catalog(request, request.messages, set(), context_version=13,
                                 fit_leading_tool_schema=policy_version)
    assert before == after and not provider.requests


def test_saved_policy_without_flag_keeps_prior_page_when_resumed_and_replayed(tmp_path, monkeypatch):
    runner, provider, request = setup(tmp_path)
    append = runner._append
    def old_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('fit_leading_tool_schema', None)
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', old_policy)
    # Interrupt after the durable policy, before any inference. Resume must keep it.
    load = runner._load_task_budget
    def interrupt(*args, **kwargs):
        raise RuntimeError('interrupted after policy')
    monkeypatch.setattr(runner, '_load_task_budget', interrupt)
    with pytest.raises(RuntimeError, match='interrupted after policy'):
        runner.run(request)
    monkeypatch.setattr(runner, '_append', append)
    monkeypatch.setattr(runner, '_load_task_budget', load)
    runner.run(request)
    assert TARGET not in {t.name for t in provider.requests[0].tools}
    assert runner.run(request).replayed and len(provider.requests) == 1


@pytest.mark.parametrize('flag', [True, 0, 3, '1'])
def test_invalid_saved_policy_flag_is_refused_before_provider_call(tmp_path, monkeypatch, flag):
    runner, provider, request = setup(tmp_path)
    append = runner._append
    def invalid_policy(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload']['fit_leading_tool_schema'] = flag
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', invalid_policy)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='leading-schema policy'):
        runner.run(request)
    assert not provider.requests


def test_saved_v1_page_remains_exact_when_resumed(tmp_path, monkeypatch):
    runner, provider, request = setup(tmp_path)
    append = runner._append
    def saved_v1(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload']['fit_leading_tool_schema'] = 1
        return append(*args, **kwargs)
    monkeypatch.setattr(runner, '_append', saved_v1)
    load = runner._load_task_budget
    def interrupt(*args, **kwargs):
        raise RuntimeError('saved v1 before inference')
    monkeypatch.setattr(runner, '_load_task_budget', interrupt)
    with pytest.raises(RuntimeError, match='saved v1 before inference'):
        runner.run(request)
    monkeypatch.setattr(runner, '_append', append)
    monkeypatch.setattr(runner, '_load_task_budget', load)
    runner.run(request)
    sent = provider.requests[0]
    assert TARGET in {tool.name for tool in sent.tools}
    assert 'application_orchestrators_create' not in {tool.name for tool in sent.tools}
    expected, _, _ = runner._turn_catalog(request, request.messages, set(), context_version=13,
        fit_leading_tool_schema=1, schema_lookup_choices=True)
    assert sent.tools == expected
    page = runner.last_tool_visibility
    assert page['schema_bytes'] - page.get('schema_lookup_choice_bytes', 0) <= 24 * 1024
    assert runner.run(request).replayed and len(provider.requests) == 1


@pytest.mark.parametrize('context,reply,padding', [(8192, 1536, 0), (16384, 8192, 10000), (32768, 1536, 78000)])
def test_v2_page_never_expands_small_or_crowded_requests(tmp_path, context, reply, padding):
    runner, provider, request = setup(tmp_path, context)
    request = replace(request, max_output_tokens=reply,
        messages=(((ModelMessage('system', '.' * padding),) if padding else ()) + request.messages))
    old = runner._turn_catalog(request, request.messages, set(), context_version=13,
                               fit_leading_tool_schema=1)
    new = runner._turn_catalog(request, request.messages, set(), context_version=13,
                               fit_leading_tool_schema=2)
    assert old == new
    assert estimate_http_context_tokens(encode_http_model_request(provider.route,
        replace(request, tools=new[0])), reply) <= context
    assert not provider.requests
