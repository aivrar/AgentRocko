"""Explicit optional-field semantics must not change historical wire requests."""
from dataclasses import replace
import json

import pytest

import agent_rocko.mediated_model_tools as mediated
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolDefinition
from .test_model_request_context import _request, _route
from .test_mediated_context_rollover import _request as tool_request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


def test_explicit_flag_round_trips_and_preserves_optional_properties():
    request = _request()
    original = request.tools[0]
    schema = original.as_dict()['parameters']
    schema['properties']['optional'] = {'type': 'string'}
    tool = replace(original, parameters=schema, strict=False)
    assert ModelToolDefinition(**tool.as_dict()) == tool
    body = json.loads(encode_http_model_request(_route(), replace(request, tools=(tool,))))
    function = body['tools'][0]['function']
    assert function['strict'] is False
    assert function['parameters']['required'] == ['query']
    assert 'optional' in function['parameters']['properties']
    assert 'strict' not in original.as_dict()


@pytest.mark.parametrize('invalid', [0, 1, 'false', []])
def test_strict_flag_cannot_be_coerced(invalid):
    with pytest.raises(TypeError, match='strict'):
        ModelToolDefinition(**{**_request().tools[0].as_dict(), 'strict': invalid})


@pytest.mark.parametrize('version', [7, 8, 9])
def test_saved_policy_controls_all_tools_and_completed_reconstruction(tmp_path, monkeypatch, version):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [('Done.', ())])
    runner, _ = _turn_runner(env, provider)
    request = tool_request('strict-policy-' + str(version))
    with monkeypatch.context() as m:
        m.setattr(mediated, 'CURRENT_CONTEXT_VERSION', version)
        runner.run(request)
    definitions = provider.requests[0].tools
    assert definitions and all(t.strict is (False if version >= 8 else None) for t in definitions)
    rows, _, _ = runner._catalog_rows([], set(), context_read=True, context_version=version)
    assert all(t.strict is (False if version >= 8 else None) for _, t in rows)
    before = runner._events(request.request_id)
    reopened, _ = _turn_runner(env, provider)
    assert reopened.run(request).replayed
    assert len(provider.requests) == 1 and reopened._events(request.request_id) == before
