"""Project both JSON layers through real CLI adapters without relaxing either."""
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
from agent_rocko.claude_sdk_runtime import ClaudeSdkRuntimeStore
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition
from .test_native_cli_provider import _captured


@pytest.mark.parametrize('provider', ['codex', 'grok', 'claude', 'claude_managed'])
@pytest.mark.parametrize('response_kind', ['verdict', 'tool_call', 'bare_verdict', 'array_content', 'invalid_content'])
def test_json_review_projects_inner_format_and_enforces_both_layers(
    monkeypatch, tmp_path, provider, response_kind,
):
    verdict = {'verdict': 'rejected', 'summary': 'The source does not support the claim.'}
    definition = ModelToolDefinition('read_evidence', 'Read exact source evidence.', {
        'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False,
    })
    request = ModelRequest('nested-review', (ModelMessage('user', 'Review the evidence.'),),
                           tools=(definition,), require_json_object=True, stream=False)
    fixed = provider == 'grok'
    sdk = provider.startswith('claude')
    adapter_type = {'codex': native.CodexCliModelAdapter,
                    'grok': native.GrokCliModelAdapter}.get(provider, ClaudeSdkModelAdapter)
    calls = []
    lifecycle = []

    @contextmanager
    def managed_execution(_store):
        lifecycle.append('enter')
        try:
            yield Path(sys.executable), tmp_path / 'managed-cli'
        finally:
            lifecycle.append('exit')

    monkeypatch.setattr(ClaudeSdkRuntimeStore, 'execution', managed_execution)

    def run(command, **kwargs):
        if fixed:
            wrapper = json.loads(Path(command[command.index('--prompt-file') + 1]).read_bytes())
            prompt = json.loads(wrapper['content'][0]['text'])
        elif sdk:  # Source239: Claude gets the header block, then one block per message.
            assert '--prompt-blocks' in command
            header, *rows = kwargs['stdin_bytes'].split(b'\x1e')
            prompt = {**json.loads(header), 'messages': [json.loads(row) for row in rows]}
        else:
            prompt = json.loads(kwargs['stdin_bytes'])
        calls.append(prompt)
        # This application requirement must survive the real transport boundary,
        # even when the user/role messages don't repeat the wire protocol.
        assert prompt['assistant_content_format'] == 'json_object'
        assert prompt['response_contract'] == (
            'assistant_or_tool_calls_json_arguments_v1' if provider == 'codex' else
            'assistant_or_tool_calls_fixed_fields_v1' if fixed else 'assistant_or_tool_calls_v1')
        assert prompt['messages'] == [m.as_dict() for m in request.messages]
        assert prompt['tools'] == [definition.as_dict()]
        if sdk:
            schema = json.loads(command[command.index('--response-schema') + 1])
            answer, tool_call = schema['anyOf']
            assert answer['properties']['content']['type'] == 'string'
            assert answer['required'] == ['type', 'content']
            assert tool_call['required'] == ['type', 'calls']
            assert kwargs['environment']['CLAUDE_CONFIG_DIR'] == str(tmp_path / 'claude-home' / '.claude')
            if provider == 'claude_managed':
                assert command[command.index('--cli-path') + 1] == str(tmp_path / 'managed-cli')
        if response_kind == 'bare_verdict':
            response = verdict
        elif response_kind == 'tool_call':
            response = {'type': 'tool_calls', 'calls': [
                {'call_id': 'read-once', 'name': 'read_evidence', 'arguments': {}},
            ]}
            if fixed:
                response['content'] = ''
        else:
            content = {'verdict': json.dumps(verdict), 'array_content': '[]', 'invalid_content': 'not JSON'}[response_kind]
            response = {'type': 'assistant', 'content': content}
            if fixed:
                response['calls'] = []
        text = json.dumps(response)
        if sdk:
            output = json.dumps({'schema_version': 1, 'content': text,
                                 'model': 'claude-test', 'finish_reason': 'stop', 'usage': None}).encode()
        elif fixed:
            output = json.dumps({'content': text, 'stopReason': 'end_turn'}).encode()
        else:
            output = (json.dumps({'type': 'item.completed', 'item': {
                'type': 'agent_message', 'text': text,
            }}) + '\n{"type":"turn.completed"}\n').encode()
        return _captured(output)

    monkeypatch.setattr(native, '_run_bounded_process', run)
    options = {'managed_sdk_state_root': tmp_path / 'sdk-state'} if provider == 'claude_managed' else {}
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path, **options)
    if response_kind in ('bare_verdict', 'array_content', 'invalid_content'):
        with pytest.raises(ModelProviderError) as caught:
            adapter.execute(request)
        assert caught.value.code == ('invalid_tool_protocol' if response_kind == 'bare_verdict' else 'invalid_json_output')
    else:
        result = adapter.execute(request)
        if response_kind == 'verdict':
            assert json.loads(result.content) == verdict
            assert result.finish_reason == 'stop' and result.tool_calls == ()
        else:
            assert result.finish_reason == 'tool_calls' and result.content == ''
            assert len(result.tool_calls) == 1 and result.tool_calls[0].name == 'read_evidence'
    assert len(calls) == 1
    assert lifecycle == (['enter', 'exit'] if provider == 'claude_managed' else [])
    assert not list(tmp_path.glob('agent-rocko-grok-*.json'))
