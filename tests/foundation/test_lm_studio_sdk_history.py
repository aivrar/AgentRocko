"""Real pinned SDK parsing, without a server, model, download or pytest dependency."""
from contextlib import asynccontextmanager
from dataclasses import replace
import importlib.util
from types import SimpleNamespace
import unittest

from agent_rocko.lm_studio import LMStudioManagement, LMStudioModelAdapter
from agent_rocko.model_provider import ModelMessage, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition, ModelToolCall


@unittest.skipUnless(importlib.util.find_spec('lmstudio'), 'LM Studio SDK is installed in the AR Linux runtime')
class RealSDKHistoryTests(unittest.TestCase):
    def adapter(self):
        import lmstudio
        class Info:
            def to_dict(self):
                return {'modelKey': 'model', 'instanceReference': 'reference', 'contextLength': 16384}
        class Model:
            identifier = 'owned'
            async def get_info(self):
                return Info()
            async def get_load_config(self):
                return Info()
            async def get_context_length(self):
                return 16384
            async def apply_prompt_template(self, history, opts):
                # This is the public SDK's real input-normalization path.
                # Old AR supplied raw parts and fails here before a remote RPC.
                chat = lmstudio.Chat.from_history(history)
                assert isinstance(chat, lmstudio.Chat)
                assert opts['toolDefinitions'][0]['function']['name'] == 'read_source'
                return 'complete formatted prompt'
            async def count_tokens(self, text):
                assert text == 'complete formatted prompt'
                return 321
        model = Model()
        async def list_loaded():
            return [model]
        @asynccontextmanager
        async def client(host):
            assert host == '127.0.0.1:1234'
            yield SimpleNamespace(llm=SimpleNamespace(list_loaded=list_loaded))
        return LMStudioModelAdapter(LMStudioManagement('http://127.0.0.1:1234', client_factory=client), 'owned')

    def request(self):
        tool = ModelToolDefinition('read_source', 'Read source.', {
            'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}, strict=False)
        return ModelRequest('sdk-history', (ModelMessage('user', 'Read exact source.'),
            ModelMessage('assistant', '', (ModelToolCall('one', 'read_source', {}), ModelToolCall('two', 'read_source', {}))),
            ModelMessage('tool', 'first "quoted"\nfile', tool_call_id='one'),
            ModelMessage('tool', 'second café file', tool_call_id='two')), tools=(tool,))

    def test_tool_call_parts_and_separate_tool_results_use_real_public_parser(self):
        self.assertEqual(self.adapter().measure_prompt_tokens(self.request()), 321)

    def test_adjacent_system_messages_are_not_rejected_by_convenience_parser(self):
        request = self.request()
        request = replace(request, messages=(ModelMessage('system', 'First system text.'),
            ModelMessage('system', 'Second system text.'), *request.messages))
        self.assertEqual(self.adapter().measure_prompt_tokens(request), 321)


if __name__ == '__main__':
    unittest.main()
