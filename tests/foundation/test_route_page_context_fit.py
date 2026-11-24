"""Check if a larger discovery result survives the existing model context boundary."""
import json
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_mediated_context_rollover import _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


@pytest.mark.parametrize(('context_tokens', 'instruction_bytes', 'row_bytes'), [(32768, 13000, 470),
    (32768, 60000, 470), (32768, 60000, 750), (131072, 150000, 470)])
def test_route_page_survives_and_stays_in_model_context(tmp_path, context_tokens, instruction_bytes, row_bytes):
    env = _environment(tmp_path)
    page = {'routes': [{'route_ref': f'route:{i:02}', 'metadata': 'r' * row_bytes} for i in range(20)],
            'has_more': False, 'capacity_group_note': 'unknown means unknown'}
    assert 10_000 <= len(json.dumps(page).encode()) < 16_384
    registry = _registry(lambda _ctx, _args: page)
    provider = _ScriptedProvider(env.binding.route, [('', (_call(1),)), ('Done.', ())])
    provider.context_tokens = context_tokens
    runner, _ = _turn_runner(env, provider, registry)
    request = replace(_request('route-page-fit'), messages=(
        ModelMessage('system', 'Required instructions ' + 'x' * instruction_bytes),
        ModelMessage('user', 'Read routes and report their capacity.')), max_output_tokens=4096)
    result = runner.run(request)
    assert result.turn_count == 2
    shown = [json.loads(m.content)['result'] for m in provider.requests[-1].messages if m.role == 'tool']
    assert shown == [page]
    for sent in provider.requests:
        assert estimate_http_context_tokens(encode_http_model_request(provider.route, sent), sent.max_output_tokens) <= context_tokens
