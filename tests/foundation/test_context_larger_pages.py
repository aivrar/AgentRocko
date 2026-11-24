"""Exact larger recall pages share real context; old runs keep their page bound."""
import json

import pytest

from agent_rocko.mediated_context_rollover import READ_TOOL_NAME, encoded
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner
from .test_mediated_context_rollover import _call, _registry, _request


@pytest.mark.parametrize('version', [18, 19])
@pytest.mark.parametrize('context_tokens,unicode_text,batch', [
    (16384, False, 1), (16384, True, 2), (4096, True, 2),
])
def test_larger_pages_are_exact_and_fit_the_next_request(tmp_path, monkeypatch, version, context_tokens, unicode_text, batch):
    monkeypatch.setattr("agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION", version)
    environment = _environment(tmp_path)
    text = ('🙂' * 15000) if unicode_text else ('line ' * 12000)
    registry = _registry(lambda _context, args: {'value': args['value'], 'text': text})

    class Reader(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if len(self.requests) == 1:
                reader = next(tool for tool in request.tools if tool.name == READ_TOOL_NAME)
                assert reader.parameters['properties']['limit']['maximum'] == 8192
                self.responses[0] = ('', tuple(ModelToolCall('page-'+str(i), READ_TOOL_NAME,
                    {'result': i, 'offset': 0, 'limit': 8192}) for i in range(1, batch+1)))
            return super().execute(request, **kwargs)

    provider = Reader(environment.binding.route, [
        ('', tuple(_call(i) for i in range(1, batch+1))), None, ('Evidence read.', ()),
    ])
    provider.context_tokens = context_tokens
    runner, _ = _turn_runner(environment, provider, registry)
    request = _request('larger-exact-pages')
    outcome = runner.run(request)
    pages = [json.loads(message.content)['result'] for message in provider.requests[-1].messages
             if message.role == 'tool' and message.tool_call_id.startswith('page-')]
    assert len(pages) == batch
    for page in pages:
        assert 0 < len(page['text']) <= 8192
        assert page['offset'] == 0
        assert page['next_offset'] == len(page['text'])
        assert not page['complete']
        # Verify against the independently receipted original archive bytes.
        checkpoints = [e for e in runner._events(request.request_id)
                       if e.event_type == 'mediated_model_turn.context_rollover']
        from agent_rocko.mediated_context_rollover import validate_projection, read_artifact
        permitted = {}
        for checkpoint in checkpoints:
            permitted.update(validate_projection(environment.artifact_store, checkpoint.payload, version=version))
        ref, _row = permitted[page['result']]
        archived = json.loads(read_artifact(environment.artifact_store, ref, version=version))['content']
        assert page['text'] == archived[:len(page['text'])]
    if not unicode_text:
        assert len(pages[0]['text']) == 8192  # No hidden fixed2K clipping.
    else:
        assert all(len(page['text']) < 8192 for page in pages)  # Shared encoded capacity, not char estimates.
    assert all(len(encoded(turn.as_dict())) < context_tokens*3 for turn in provider.requests)
    assert all(receipt.status == 'succeeded' for receipt in outcome.tool_receipts)
    assert outcome.tool_call_count == 2*batch
    assert runner.run(request).replayed
    assert len(provider.requests) == 3  # Completed replay makes no new calls.


def test_old_run_still_rejects_an_eight_k_page(tmp_path, monkeypatch):
    import agent_rocko.mediated_model_tools as tools
    monkeypatch.setattr(tools, 'CURRENT_CONTEXT_VERSION', 17)
    environment = _environment(tmp_path)

    class Reader(_ScriptedProvider):
        def execute(self, request, **kwargs):
            if len(self.requests) == 1:
                reader = next(tool for tool in request.tools if tool.name == READ_TOOL_NAME)
                assert reader.parameters['properties']['limit']['maximum'] == 2048
            return super().execute(request, **kwargs)

    provider = Reader(environment.binding.route, [
        ('', (_call(1),)), ('', (ModelToolCall('old-page', READ_TOOL_NAME,
            {'result': 1, 'offset': 0, 'limit': 8192}),)), ('Older limit preserved.', ()),
    ])
    provider.context_tokens = 16384
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {'text': 'x'*60000}))
    result = runner.run(_request('old-page-bound'))
    assert result.tool_receipts[-1].status == 'failed'
    assert result.tool_receipts[-1].error_code == 'invalid_arguments'
