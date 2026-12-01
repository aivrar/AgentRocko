import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

from agent_rocko.model_provider import (
    ModelMessage,
    ModelRequest,
    ModelRoute,
    OpenAICompatibleModelAdapter,
    sent_body,
)
from agent_rocko import model_thinking
from agent_rocko import model_request_context


def _getattr_or_fail(mod, name):
    value = getattr(mod, name, None)
    if value is None:
        raise AssertionError('missing')
    return value


class _Handler(BaseHTTPRequestHandler):
    body = None

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        _Handler.body = json.loads(self.rfile.read(length).decode('utf-8'))
        reply = {
            'id': 'chatcmpl-test',
            'object': 'chat.completion',
            'created': 1,
            'model': 'm',
            'choices': [
                {'index': 0, 'message': {'role': 'assistant', 'content': 'ok'}, 'finish_reason': 'stop'}
            ],
            'usage': {'prompt_tokens': 5, 'completion_tokens': 1, 'total_tokens': 6},
        }
        data = json.dumps(reply).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        return


class _FakeTransport:
    def __init__(self, port):
        self.port = port

    def endpoint(self):
        return 'http://127.0.0.1:%d' % self.port


class Cycle3LmstudioReasoningTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        fake = _FakeTransport(self.port)
        self.route = ModelRoute('lmstudio', 'http://127.0.0.1:1234/v1', 'm', privacy='local_only')
        model_request_context.learn_no_stream(self.route)
        self.adapter = OpenAICompatibleModelAdapter(self.route, context_tokens=4096, local_transport=fake)
        self.adapter.learns_facts = False
        self.req = ModelRequest(
            request_id='r1',
            messages=(ModelMessage('user', 'hi'),),
            max_output_tokens=64,
            stream=False,
        )
        self.patch_bytes = mock.patch.object(model_request_context, 'route_bytes_per_token', return_value=4)
        self.patch_setting = mock.patch.object(model_thinking, 'setting_level')
        self.mock_bytes = self.patch_bytes.start()
        self.mock_setting = self.patch_setting.start()
        self.addCleanup(self.patch_bytes.stop)
        self.addCleanup(self.patch_setting.stop)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _execute(self):
        result = self.adapter.execute(self.req)
        return result

    def test_off_then_low(self):
        self.mock_setting.side_effect = ['off', 'low']
        result = self._execute()
        self.assertEqual(self.mock_setting.call_count, 1)
        self.assertEqual(result.wire_reasoning_effort, 'none')
        self.assertEqual(_Handler.body.get('reasoning_effort'), result.wire_reasoning_effort)
        result = self._execute()
        self.assertEqual(self.mock_setting.call_count, 2)
        self.assertEqual(result.wire_reasoning_effort, 'low')
        self.assertEqual(_Handler.body.get('reasoning_effort'), result.wire_reasoning_effort)

    def test_model_default_then_low(self):
        self.mock_setting.side_effect = ['model_default', 'low']
        result = self._execute()
        self.assertEqual(self.mock_setting.call_count, 1)
        self.assertNotIn('reasoning_effort', _Handler.body)
        result = self._execute()
        self.assertEqual(self.mock_setting.call_count, 2)
        self.assertEqual(_Handler.body.get('reasoning_effort'), 'low')
        self.assertEqual(result.wire_reasoning_effort, 'low')

    def test_explicit_low(self):
        self.req = ModelRequest(
            request_id='r1',
            messages=(ModelMessage('user', 'hi'),),
            max_output_tokens=64,
            stream=False,
            reasoning_effort='low',
        )
        result = self._execute()
        self.assertEqual(self.mock_setting.call_count, 0)
        self.assertEqual(_Handler.body.get('reasoning_effort'), 'low')
        self.assertEqual(result.wire_reasoning_effort, 'low')
        self.assertTrue(model_thinking.honours(self.adapter, 'low'))

    def test_thinking_form_none(self):
        self.adapter.thinking_forms = {'none': 'template_off'}
        self.req = ModelRequest(
            request_id='r1',
            messages=(ModelMessage('user', 'hi'),),
            max_output_tokens=64,
            stream=False,
            reasoning_effort='none',
        )
        result = self._execute()
        self.assertFalse(_Handler.body.get('chat_template_kwargs', {}).get('enable_thinking', True))
        self.assertNotIn('reasoning_effort', _Handler.body)
        self.assertEqual(result.wire_reasoning_effort, 'none')
        self.assertFalse(model_thinking.honours(self.adapter, 'low'))

    def test_hosted_raises(self):
        hosted = ModelRoute('lmstudio', 'https://lms.example.com/v1', 'm', privacy='remote_allowed')
        req_low = ModelRequest(
            request_id='r2',
            messages=(ModelMessage('user', 'hi'),),
            max_output_tokens=64,
            stream=False,
            reasoning_effort='low',
        )
        with self.assertRaises(ValueError):
            sent_body(hosted, req_low)
        self.assertFalse(model_thinking.honours(SimpleNamespace(route=hosted, thinking_forms=None), 'low'))

    def test_deepseek(self):
        ds = ModelRoute('deepseek', 'https://api.deepseek.com', 'deepseek-v4', privacy='remote_allowed')
        body = json.loads(sent_body(ds, self.req, reasoning_effort='low').decode('utf-8'))
        self.assertEqual(body.get('thinking'), {'type': 'enabled'})
        self.assertEqual(body.get('reasoning_effort'), 'low')
        self.assertIsNone(_getattr_or_fail(model_thinking, 'tight_slot_effort')(ds, 4096))


if __name__ == '__main__':
    unittest.main()
