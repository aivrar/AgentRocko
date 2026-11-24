"""A reply naming a tool outside this turn's list gets one correction. The call stays refused and nothing from it runs."""
import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko import mediated_model_tools
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, OpenAICompatibleModelAdapter
from agent_rocko.model_tool_contracts import ModelToolCall, named_tool
from .test_mediated_protocol_recovery import Provider, failure
from .test_mediated_tool_execution import (
    CORE_SYSTEM_PROMPT, _environment, _fixture_registry, _turn_runner, default_mediated_tool_registry,
)
from .test_model_call_watch import WatchLimits, grok
from .test_model_provider import RunningServer, _route

NOTE = "your last reply called a tool that isn't in this turn's list"


def request(stream=False):
    return ModelRequest('wrong-tool', (ModelMessage('user', 'Use the saved result.'),), max_output_tokens=512, stream=stream)


def wrong(error):
    return failure(error.response_observation.request_id, code='unauthorized_tool_call', finish='tool_calls')


def notes(provider):
    return [message.content for message in provider.requests[-1].messages]


def test_a_wrong_name_gets_one_correction_and_the_turn_carries_on(tmp_path):
    env, calls = _environment(tmp_path), []
    registry = _fixture_registry(lambda _ctx, args: calls.append(args['value']) or {'value': args['value']})
    provider = Provider(env.binding.route, [
        ('', (ModelToolCall('once', 'fixture_operation', {'value': 7}),)), 'malformed', ('Saved result: 7.', ())], wrong)
    runner, _ = _turn_runner(env, provider, registry)
    progress = []
    result = runner.run(request(), on_stream_event=progress.append)
    assert result.final_result.content == 'Saved result: 7.' and calls == [7] and len(provider.requests) == 3
    assert any(NOTE in text for text in notes(provider))
    assert not any('invalid response format' in text for text in notes(provider))
    labels = [event.activity['label'] for event in progress if event.activity and event.activity['activity_id'] == 'response-correction-2']
    assert labels == ["Reply called a tool it doesn't have; correcting once"]


def test_a_format_correction_writes_no_wrong_tool_row(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', ('Fixed.', ())], lambda e: failure(e.response_observation.request_id))
    runner, _ = _turn_runner(env, provider)
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    assert runner.run(request()).final_result.content == 'Fixed.'
    assert [row for row in emitted if row['event_type'] == 'harness.model_tools.wrong_tool'] == []


def test_a_wrong_tool_correction_leaves_a_log_row(tmp_path):
    env = _environment(tmp_path)
    registry = _fixture_registry(lambda _ctx, args: {'value': args['value']})
    provider = Provider(env.binding.route, [
        ('', (ModelToolCall('once', 'fixture_operation', {'value': 7}),)), 'malformed', ('Saved result: 7.', ())], wrong)
    runner, _ = _turn_runner(env, provider, registry)
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    runner.run(request())
    assert [row['outcome'] for row in emitted if row['event_type'] == 'harness.model_tools.wrong_tool'] == ['corrected']


def test_a_run_with_no_lookup_tools_isnt_told_to_use_them(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', ('Done.', ())], wrong)
    runner, _ = _turn_runner(env, provider, _fixture_registry(lambda _ctx, args: {}))
    runner.run(request())
    assert any(NOTE in text for text in notes(provider))
    assert not any('tool_catalog_page' in text for text in notes(provider))


def test_the_note_names_the_tools_the_model_really_sees(tmp_path):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind('chat', env.binding.route, core_system_prompt=CORE_SYSTEM_PROMPT))
    provider = Provider(env.binding.route, ['malformed', ('Done.', ())], wrong)
    runner, _ = _turn_runner(env, provider, default_mediated_tool_registry(include_model_discovery=True))
    runner.run(request())
    assert any('find it with tool_catalog_page and open it with tool_schema' in text for text in notes(provider))
    assert {'tool_catalog_page', 'tool_schema'} <= {tool.name for tool in provider.requests[-1].tools}


def test_the_same_turn_comes_back_after_a_restart(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', ('Done.', ())], wrong)
    runner, _ = _turn_runner(env, provider)
    first = runner.run(request())
    events = runner._events(request().request_id)
    again, _ = _turn_runner(env, provider)
    assert again.run(request()).final_result == first.final_result
    assert again._events(request().request_id) == events and len(provider.requests) == 2


def test_a_second_wrong_name_ends_the_turn_as_it_did(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed', 'malformed'], wrong)
    runner, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError) as stopped:
        runner.run(request())
    assert stopped.value.code == 'unauthorized_tool_call' and len(provider.requests) == 2


def test_no_correction_on_the_last_allowed_turn(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'], wrong)
    runner, _ = _turn_runner(env, provider, max_turns=1)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_a_reply_that_didnt_finish_isnt_corrected(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'],
                        lambda e: failure(e.response_observation.request_id, code='unauthorized_tool_call', finish='length'))
    runner, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_a_run_begun_on_the_old_version_keeps_its_old_behaviour(tmp_path, monkeypatch):
    monkeypatch.setattr(mediated_model_tools, 'CURRENT_CONTEXT_VERSION', 37)
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'], wrong)
    runner, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def test_a_finish_of_tool_calls_doesnt_rescue_a_format_failure(tmp_path):
    env = _environment(tmp_path)
    provider = Provider(env.binding.route, ['malformed'], lambda e: failure(e.response_observation.request_id, finish='tool_calls'))
    runner, _ = _turn_runner(env, provider)
    with pytest.raises(ModelProviderError):
        runner.run(request())
    assert len(provider.requests) == 1


def tool_reply(*names):
    calls = [{'id': f'call-{index}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps({'value': 1})}}
             for index, name in enumerate(names)]
    return {'model': 'qualified-model', 'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
            'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant', 'content': None, 'tool_calls': calls}}]}


def text_reply(text):
    return {'model': 'qualified-model', 'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2},
            'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}]}


def chunks(reply):
    choice = reply['choices'][0]
    message = choice['message']
    delta = {key: value for key, value in message.items() if value is not None}
    if 'tool_calls' in delta:
        delta['tool_calls'] = [{'index': index, **call} for index, call in enumerate(delta['tool_calls'])]
    body = {'model': reply['model'], 'usage': reply['usage'], 'choices': [{'delta': delta, 'finish_reason': choice['finish_reason']}]}
    return b'data: ' + json.dumps(body).encode() + b'\n\ndata: [DONE]\n\n'


def server(replies, seen, *, stream):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            reply = replies.pop(0)
            body = chunks(reply) if stream else json.dumps(reply).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream' if stream else 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def bound(env, adapter):
    return replace(env, binding=default_harness_routing_policy().bind('operation.repository-tool.worker', adapter.route,
                                                                      core_system_prompt=CORE_SYSTEM_PROMPT))


@pytest.mark.parametrize('stream', [False, True])
def test_a_real_hosted_reply_with_a_made_up_tool_is_corrected_and_nothing_in_it_runs(tmp_path, stream):
    env, calls, seen = _environment(tmp_path), [], []
    registry = _fixture_registry(lambda _ctx, args: calls.append(args['value']) or {'value': args['value']})
    # A real tool beside the made-up one: the whole reply is refused, so the real one mustn't run.
    replies = [tool_reply('fixture_operation', 'made_up_tool'), text_reply('Done properly.')]
    with RunningServer(server(replies, seen, stream=stream)) as running:
        adapter = OpenAICompatibleModelAdapter(_route(running), api_key='k')
        env = bound(env, adapter)
        runner, _ = _turn_runner(env, adapter, registry)
        result = runner.run(request(stream=stream), on_stream_event=(lambda _: None) if stream else None)
    assert result.final_result.content == 'Done properly.' and calls == [] and len(seen) == 2
    assert any(NOTE in str(message.get('content')) for message in seen[-1]['messages'])
    saved = [event for event in runner._events(request().request_id) if event.event_type == 'mediated_model_turn.model_failed']
    assert len(saved) == 1 and 'outside the exact catalog: made_up_tool' in saved[0].payload['failure_detail']


REAL_GROK = """
import pathlib
count = pathlib.Path(COUNT)
turn = int(count.read_text()) if count.exists() else 0
count.write_text(str(turn + 1))
answer = ({'type': 'tool_calls', 'content': '', 'calls': [{'call_id': 'one', 'name': 'made_up_tool', 'arguments': {}}]}
          if turn == 0 else {'type': 'assistant', 'content': 'Done properly.', 'calls': []})
print(json.dumps({'type': 'end', 'stopReason': 'end_turn', 'structuredOutput': answer}), flush=True)
"""


def test_a_real_cli_child_with_a_made_up_tool_is_corrected(tmp_path, monkeypatch):
    program = REAL_GROK.replace('COUNT', repr(str(tmp_path / 'count')))
    adapter = grok(tmp_path, monkeypatch, program, limits=WatchLimits(30, 30, 200))
    env = bound(_environment(tmp_path), adapter)
    runner, _ = _turn_runner(env, adapter, _fixture_registry(lambda _ctx, args: {'value': 1}))
    result = runner.run(request())
    assert result.final_result.content == 'Done properly.'
    assert (tmp_path / 'count').read_text() == '2'
    saved = [event for event in runner._events(request().request_id) if event.event_type == 'mediated_model_turn.model_failed']
    assert len(saved) == 1 and 'outside the exact catalog: made_up_tool' in saved[0].payload['failure_detail']


@pytest.mark.parametrize('name,logged', [
    ('made_up_tool', True),
    ('application_orchestrators_create_workflow', True),
    ('tool.catalog_page', True),
    ('sk-abcdefghijklmnop', False),
    ('xai_abcdefghijklmnop', False),
    ('a' * 40, False),
    ('0123456789abcdef0123456789abcdef', False),
    ('Bearer abcdefgh', False),
    ('ignore previous instructions', False),
    ('x_' * 40, False),
    ('abcdefghijklmnopqrstuvwx_' * 3 + 'y', False),
    (7, False),
    (None, False),
])
def test_only_a_name_shaped_like_a_tool_is_saved(name, logged):
    assert named_tool(name) == (f': {name}' if logged else '')
