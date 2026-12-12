"""Failed structured responses keep bounded facts without repeating model/tools."""
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, OpenAICompatibleModelAdapter
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner
from .test_model_provider_tool_failures import Response


@pytest.mark.parametrize('finish', ['MALFORMED_FUNCTION_CALL', 'stop'])
def test_missing_content_keeps_terminal_facts_without_acceptance_or_replay(tmp_path, finish):
    environment = _environment(tmp_path)
    registry = _fixture_registry(lambda *_: pytest.fail('No effect may execute'))
    usage = dict(prompt_tokens=12000, completion_tokens=50, total_tokens=12050)
    body = json.dumps({'choices': [{'message': {'content': None},
        'finish_reason': finish}], 'usage': usage, 'private': 'secret'}).encode()

    class RejectedProvider(_ScriptedProvider):
        def execute(self, request, **_kwargs):
            self.requests.append(request)
            return OpenAICompatibleModelAdapter._read_response(Response(body), request=request)

    provider = RejectedProvider(environment.binding.route, [])
    request = ModelRequest('missing-content-observation', (ModelMessage('user', 'Use the tool.'),), stream=False)
    runner, _ = _turn_runner(environment, provider, registry, max_turns=1)
    with pytest.raises(ModelProviderError) as failure:
        runner.run(request)
    assert failure.value.code == 'invalid_response'
    observation = failure.value.response_observation.as_dict()
    assert observation['finish_reason'] == finish and observation['usage'] == usage
    assert observation['response_sha256'] == hashlib.sha256(body).hexdigest()
    assert observation['response_bytes'] == len(body) and observation['content_chars'] == 0
    events = runner._events(request.request_id)
    failed = [e for e in events if e.event_type == 'mediated_model_turn.model_failed']
    assert len(failed) == 1 and dict(failed[0].payload['response_observation']) == observation
    assert 'private' not in json.dumps(dict(failed[0].payload)) and 'secret' not in json.dumps(dict(failed[0].payload))
    restarted, _ = _turn_runner(environment, provider, registry, max_turns=1)
    with pytest.raises(ModelProviderError) as restored:
        restarted.run(request)
    assert restored.value.response_observation.as_dict() == observation
    assert len(provider.requests) == 1 and restarted._events(request.request_id) == events


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('finish,code', [('length', 'output_budget_exhausted'), ('stop', 'invalid_json_output')])
def test_rejected_json_retains_usage_and_hash_through_saved_failure(tmp_path, stream, finish, code):
    environment = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda _context, args: effects.append(args['value']) or args)
    usage = dict(prompt_tokens=1995, completion_tokens=1024, total_tokens=3019)
    content = '{"private":"secret'
    if stream:
        body = b'data: ' + json.dumps({'choices': [{'delta': {'content': content},
            'finish_reason': finish}], 'usage': usage}).encode() + b'\n\ndata: [DONE]\n\n'
    else:
        body = json.dumps({'choices': [{'message': {'content': content},
            'finish_reason': finish}], 'usage': usage}).encode()

    class RejectedProvider(_ScriptedProvider):
        def execute(self, request, **_kwargs):
            self.requests.append(request)
            if stream:
                return OpenAICompatibleModelAdapter._read_stream(Response(body), request=request,
                    cancellation=None, on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
            return OpenAICompatibleModelAdapter._read_response(Response(body), request=request)

    provider = RejectedProvider(environment.binding.route, [])
    request = ModelRequest('failed-json-observation', (ModelMessage('user', 'Return a JSON answer.'),),
                           max_output_tokens=1024, stream=stream, require_json_object=True)
    runner, _ = _turn_runner(environment, provider, registry, max_turns=1)
    with pytest.raises(ModelProviderError) as failure:
        runner.run(request)
    assert failure.value.code == code
    events = runner._events(request.request_id)
    failed = [event for event in events if event.event_type == 'mediated_model_turn.model_failed']
    assert len(failed) == 1
    event = failed[0]
    observation = event.payload['response_observation']
    assert observation['usage'] == usage and observation['finish_reason'] == finish
    assert observation['response_sha256'] == hashlib.sha256(body).hexdigest()
    assert observation['response_bytes'] == len(body) and observation['content_chars'] == len(content)
    assert 'private' not in json.dumps(dict(event.payload)) and 'secret' not in json.dumps(dict(event.payload))
    assert not any(e.event_type in {'mediated_model_turn.model_observed', 'mediated_model_turn.completed'} for e in events)

    restarted, _ = _turn_runner(environment, provider, registry, max_turns=1)
    with pytest.raises(ModelProviderError) as restored:
        restarted.run(request)
    assert restored.value.code == code and restored.value.response_observation.as_dict() == dict(observation)
    assert len(provider.requests) == 1 and effects == []
    assert restarted._events(request.request_id) == events

    # Diagnostic facts must belong to this exact saved provider request and
    # retain bounded types. Invalid facts cannot authorize another model call.
    payload = dict(event.payload)
    for mutation in ({'request_id': 'another-request'}, {'response_bytes': True},
                     {'usage': {**usage, 'completion_tokens': -1}}, {'extra': 'unsupported'}):
        # Exercise the receipt decoder independently. H1's event constructor
        # already rejects changing a payload without changing its hash.
        altered = SimpleNamespace(payload={**payload, 'response_observation': {**observation, **mutation}})
        with pytest.raises(MediatedModelToolTurnIndeterminate, match='response observation'):
            restarted._error_from_failed(altered, base_request_sha256=payload['base_request_sha256'],
                turn=payload['turn'], request=provider.requests[0], request_sha256=payload['request_sha256'])
    assert len(provider.requests) == 1 and environment.event_store.verify_stream(environment.graph.stream_id)


@pytest.mark.parametrize('stream', [False, True])
@pytest.mark.parametrize('finish,code', [('length', 'output_budget_exhausted'), ('tool_calls', 'invalid_response')])
def test_rejected_tool_retains_observation_without_executing_or_replaying(tmp_path, stream, finish, code):
    environment = _environment(tmp_path)
    effects = []
    registry = _fixture_registry(lambda _context, args: effects.append(args['value']) or args)
    usage = dict(prompt_tokens=1000, completion_tokens=500, total_tokens=1500)
    bodies = []

    class RejectedProvider(_ScriptedProvider):
        def execute(self, request, **_kwargs):
            self.requests.append(request)
            call = {'id': 'call-1', 'type': 'function', 'function': {
                'name': request.tools[0].name, 'arguments': '{"private":"secret',
            }}
            if stream:
                body = b'data: ' + json.dumps({'choices': [{'delta': {'tool_calls': [dict(call, index=0)]},
                    'finish_reason': finish}], 'usage': usage}).encode() + b'\n\ndata: [DONE]\n\n'
            else:
                body = json.dumps({'choices': [{'message': {'content': None, 'tool_calls': [call]},
                    'finish_reason': finish}], 'usage': usage}).encode()
            bodies.append(body)
            if stream:
                return OpenAICompatibleModelAdapter._read_stream(Response(body), request=request,
                    cancellation=None, on_stream_event=None, started_monotonic_ns=time.monotonic_ns())
            return OpenAICompatibleModelAdapter._read_response(Response(body), request=request)

    provider = RejectedProvider(environment.binding.route, [])
    request = ModelRequest('failed-tool-observation', (ModelMessage('user', 'Use the authorized tool.'),),
                           max_output_tokens=1024, stream=stream)
    runner, _ = _turn_runner(environment, provider, registry)
    with pytest.raises(ModelProviderError) as failure:
        runner.run(request)
    assert failure.value.code == code
    events = runner._events(request.request_id)
    failed = [event for event in events if event.event_type == 'mediated_model_turn.model_failed']
    assert len(failed) == 1
    observation = dict(failed[0].payload['response_observation'])
    assert observation['usage'] == usage and observation['finish_reason'] == finish
    assert observation['response_sha256'] == hashlib.sha256(bodies[0]).hexdigest()
    assert observation['response_bytes'] == len(bodies[0]) and observation['content_chars'] == 0
    assert 'private' not in json.dumps(observation) and 'secret' not in json.dumps(observation)
    assert not any(event.event_type.startswith('mediated_tool.') or
        event.event_type in {'mediated_model_turn.model_observed', 'mediated_model_turn.completed'} for event in events)
    expected_requests = 2 if (finish == 'tool_calls' and code == 'invalid_response') else 1
    assert len(provider.requests) == expected_requests
    restarted, _ = _turn_runner(environment, provider, registry)
    with pytest.raises(ModelProviderError) as restored:
        restarted.run(request)
    assert restored.value.code == code and restored.value.response_observation.as_dict() == observation
    assert len(provider.requests) == expected_requests and effects == []
    assert restarted._events(request.request_id) == events
