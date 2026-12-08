"""Explicit hosted reasoning is a saved option, not a silent provider default."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.endpoint_configuration import normalize_endpoint_configurations
from agent_rocko.endpoint_model_pool import EndpointModelPool
from agent_rocko.model_provider import ModelMessage,ModelRequest,ModelRoute,OpenAICompatibleModelAdapter
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolDefinition
from agent_rocko.model_provider import ModelProviderError


def config():
    return dict(route_ref='endpoint:fast', provider_id='deepseek', endpoint='https://api.deepseek.com/v1',
        model='deepseek-flash', privacy='remote_allowed', context_tokens=1048576, capacity=1,
        credential_ref=None, timeout_seconds=120)


@pytest.mark.parametrize('effort', [None,'none','low','high','max'])
def test_saved_setting_reaches_exact_wire_body_and_route_identity(effort):
    row = config()
    if effort is not None:
        row['reasoning_effort'] = effort
    saved = normalize_endpoint_configurations([row])[0]
    pool = EndpointModelPool([saved], SimpleNamespace(), provider_limits={'deepseek':1})
    executor = pool.executor(row['route_ref'])
    request = ModelRequest('check', (ModelMessage('user','Return one short tool decision.'),), max_output_tokens=4096)
    raw = executor.adapter._encode_request(request, {})
    body = json.loads(raw)
    assert body['max_tokens'] == 4096 and body['model'] == 'deepseek-flash'
    if effort is None:
        assert raw == encode_http_model_request(executor.route, request, image_content={})
        assert 'reasoning_effort' not in saved
    else:
        assert executor.reasoning_effort == effort
        assert pool.configured_model_routes()[0]['reasoning_effort'] == effort
        assert body['thinking'] == {'type':'disabled' if effort == 'none' else 'enabled'}
        assert body.get('reasoning_effort') == (None if effort == 'none' else effort)


@pytest.mark.parametrize('override', [dict(reasoning_effort='medium'),dict(reasoning_effort=True),
    dict(reasoning_effort='low',provider_id='lmstudio'),dict(reasoning_effort='low',endpoint='https://example.com/v1')])
def test_unsupported_controls_fail_before_transport_or_secret_access(override):
    with pytest.raises(ValueError):
        normalize_endpoint_configurations([{**config(),**override}])


def test_adapter_cannot_apply_hosted_controls_to_an_unrelated_route():
    # 7c87316: a generic hosted route may carry the setting; a local route never does.
    with pytest.raises(ValueError):
        OpenAICompatibleModelAdapter(ModelRoute('lmstudio','http://127.0.0.1:1234/v1','model','local_only'), reasoning_effort='none')


def test_unqualified_thinking_tool_continuity_fails_before_network(monkeypatch):
    import socket
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *args:pytest.fail('No network for unsupported continuation'))
    adapter=OpenAICompatibleModelAdapter(ModelRoute('deepseek','https://api.deepseek.com/v1',
        'deepseek-flash','remote_allowed'), reasoning_effort='low')
    request=ModelRequest('tool-request',(ModelMessage('user','Use a tool.'),),tools=(
        ModelToolDefinition('read_status','Read status',{'type':'object','properties':{},'required':[],'additionalProperties':False}),))
    with pytest.raises(ModelProviderError) as error:
        adapter.execute(request)
    assert error.value.code == 'unsupported_tool_calls'


def test_discovery_retains_only_advertised_supported_reasoning_metadata():
    from agent_rocko.endpoint_model_discovery import _model_choices
    route=ModelRoute('deepseek','https://api.deepseek.com/v1','discovery','remote_allowed')
    row=dict(id='deepseek-flash',context_window=1048576,max_output_tokens=393216,
        effort=dict(supported_levels=['low','high','max'],default_level='high'))
    model=_model_choices([row],route,None)['models'][0]
    assert model['reasoning_levels']==['low','high','max']
    assert model['default_reasoning_level']=='high'
    assert model['context_tokens']==1048576 and model['max_output_tokens']==393216
