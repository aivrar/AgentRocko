"""A local reviewer can call tools without conflicting response grammars."""
import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler

import pytest

from agent_rocko.model_provider import ModelMessage, ModelProviderError, OpenAICompatibleModelAdapter
from .test_model_provider import RunningServer
from .test_model_request_context import _request, _route


def test_local_tool_review_uses_tool_protocol_and_keeps_final_json_validation():
    replies = [
        {'content': None, 'tool_calls': [{'id': 'evidence-read', 'type': 'function',
          'function': {'name': 'lookup', 'arguments': '{"query":"source"}'}}]},
        {'content': '```json\n{"verdict":"approved"}\n```'},
        {'content': '{"verdict":"rejected","summary":"expiry is inclusive"}'},
    ]
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            bodies.append(body)
            # Mirrors the independently observed llama.cpp 400 at sampler setup.
            conflict = bool(body.get('tools')) and 'response_format' in body
            message = replies.pop(0) if not conflict else None
            data = json.dumps({'error': {'message': 'failed to parse grammar'}} if conflict else {
                'model': 'local', 'choices': [{'message': message,
                    'finish_reason': 'tool_calls' if message.get('tool_calls') else 'stop'}],
                'usage': {'prompt_tokens': 3, 'completion_tokens': 3, 'total_tokens': 6}}).encode()
            self.send_response(400 if conflict else 200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with RunningServer(Handler) as server:
        route = replace(_route(local=True), provider_id='agent-rocko-local',
                        endpoint=f'http://127.0.0.1:{server.server_address[1]}/v1', model='local')
        adapter = OpenAICompatibleModelAdapter(route)
        req = replace(_request(stream=False), messages=(ModelMessage('user', 'Review the evidence.'),))
        result = adapter.execute(req)
        assert result.tool_calls[0].name == 'lookup'
        with pytest.raises(ModelProviderError, match='JSON'):
            adapter.execute(replace(req, request_id='bad-final'))
        result = adapter.execute(replace(req, request_id='good-final'))
        assert json.loads(result.content)['verdict'] == 'rejected'
        assert req.require_json_object
        assert len(bodies) == 3 and all('response_format' not in b and b['tools'] for b in bodies)
