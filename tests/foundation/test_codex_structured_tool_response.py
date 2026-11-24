"""Constrain the CLI wire envelope without weakening AR's tool boundary."""
import hashlib
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelExecutionCancelled, ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition
from .test_native_cli_provider import _captured


def request():
    return ModelRequest('codex-schema', (ModelMessage('user', 'Read the selected file.'),), tools=(
        ModelToolDefinition('read_file', 'Read one file.', {'type': 'object',
            'properties': {'path': {'type': 'string'}}, 'required': ['path'], 'additionalProperties': False}),))


def adapter(tmp_path):
    return native.CodexCliModelAdapter(executable=sys.executable,
        workspace_root=tmp_path, scratch_root=tmp_path)


def response(value):
    raw = json.dumps(value)
    events = [{'type': 'item.completed', 'item': {'type': 'agent_message', 'text': raw}},
              {'type': 'turn.completed', 'usage': {'input_tokens': 10, 'output_tokens': 5}}]
    return raw, _captured(('\n'.join(json.dumps(e) for e in events) + '\n').encode())


def call(arguments='{"path":"notes.txt"}', name='read_file'):
    return {'type': 'tool_calls', 'content': '', 'calls': [
        {'call_id': 'read-1', 'name': name, 'arguments': arguments}]}


def test_schema_is_supplied_to_real_dispatch_and_decoded_without_changing_raw_evidence(tmp_path, monkeypatch):
    value = call()
    raw, captured = response(value)
    observed = {}

    def run(command, **kwargs):
        path = Path(command[command.index('--output-schema') + 1])
        observed['path'] = path
        schema = json.loads(path.read_bytes())
        Draft202012Validator(schema).validate(value)
        assert not Draft202012Validator(schema).is_valid(call(name='not_disclosed'))
        assert not Draft202012Validator(schema).is_valid(call(arguments={'path': 'notes.txt'}))
        assert command[-1] == '-'
        prompt = json.loads(kwargs['stdin_bytes'])
        assert prompt['response_contract'] == 'assistant_or_tool_calls_json_arguments_v1'
        assert prompt['tools'] == [request().tools[0].as_dict()]
        assert 'JSON string encoding the argument object' in prompt['instructions']
        return captured

    monkeypatch.setattr(native, '_run_bounded_process', run)
    result = adapter(tmp_path).execute(request())
    assert result.tool_calls[0].arguments == {'path': 'notes.txt'}
    assert result.response_sha256 == hashlib.sha256(raw.encode()).hexdigest()
    assert not observed['path'].exists()


@pytest.mark.parametrize('value,code', [
    (call(arguments='not JSON'), 'invalid_tool_protocol'),
    (call(arguments='[]'), 'invalid_tool_protocol'),
    (call(arguments='{"path":"a","path":"b"}'), 'invalid_tool_protocol'),
    (call(name='not_disclosed'), 'unauthorized_tool_call'),
    ({**call(), 'content': 'I already did this'}, 'invalid_tool_protocol'),
    ({'type': 'assistant', 'content': 'Done', 'calls': call()['calls']}, 'invalid_tool_protocol'),
])
def test_constrained_transport_still_refuses_invalid_or_contradictory_work(tmp_path, monkeypatch, value, code):
    _, captured = response(value)
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **kw: captured)
    with pytest.raises(ModelProviderError) as error:
        adapter(tmp_path).execute(request())
    assert error.value.code == code
    assert not list(tmp_path.glob('agent-rocko-codex-schema-*'))


@pytest.mark.parametrize('failure', [ModelExecutionCancelled(), ModelProviderError('timeout', 'bounded test')])
def test_schema_file_is_removed_on_failed_or_cancelled_process(tmp_path, monkeypatch, failure):
    def run(command, **kwargs):
        assert Path(command[command.index('--output-schema') + 1]).is_file()
        raise failure
    monkeypatch.setattr(native, '_run_bounded_process', run)
    with pytest.raises(type(failure)):
        adapter(tmp_path).execute(request())
    assert not list(tmp_path.glob('agent-rocko-codex-schema-*'))


def test_schema_file_is_removed_if_native_path_translation_fails(tmp_path, monkeypatch):
    def translate(executable, path):
        assert path.is_file()
        raise ModelProviderError('cli_path_translation_failed', 'bounded test')
    monkeypatch.setattr(native, '_native_cli_path_argument', translate)
    with pytest.raises(ModelProviderError, match='bounded test'):
        adapter(tmp_path).execute(request())
    assert not list(tmp_path.glob('agent-rocko-codex-schema-*'))


def test_schema_path_uses_the_existing_native_platform_translation(tmp_path, monkeypatch):
    translated = []
    def translate(executable, path):
        assert path.is_file()
        translated.append(path)
        return 'X:/portable runtime/schema.json'
    _, captured = response({'type': 'assistant', 'content': 'Done', 'calls': []})
    def run(command, **kwargs):
        assert command[command.index('--output-schema') + 1] == 'X:/portable runtime/schema.json'
        return captured
    monkeypatch.setattr(native, '_native_cli_path_argument', translate)
    monkeypatch.setattr(native, '_run_bounded_process', run)
    assert adapter(tmp_path).execute(request()).content == 'Done'
    assert len(translated) == 1 and not translated[0].exists()


def test_concurrent_calls_use_separate_schema_files(tmp_path, monkeypatch):
    barrier = threading.Barrier(2)
    paths = []
    _, captured = response({'type': 'assistant', 'content': 'Done', 'calls': []})
    def run(command, **kwargs):
        path = Path(command[command.index('--output-schema') + 1])
        paths.append(path)
        barrier.wait(timeout=5)
        assert path.is_file()
        return captured
    monkeypatch.setattr(native, '_run_bounded_process', run)
    shared = adapter(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda i: shared.execute(replace(request(), request_id=f'request-{i}')), range(2)))
    assert all(result.content == 'Done' for result in results)
    assert len(set(paths)) == 2 and all(not path.exists() for path in paths)


def test_native_text_call_keeps_existing_command_and_unwrapped_answer(tmp_path, monkeypatch):
    text = _captured(b'{"type":"item.completed","item":{"type":"agent_message","text":"Hello"}}\n'
                     b'{"type":"turn.completed"}\n')
    def run(command, **kwargs):
        assert '--output-schema' not in command
        return text
    monkeypatch.setattr(native, '_run_bounded_process', run)
    assert adapter(tmp_path).execute(replace(request(), tools=())).content == 'Hello'
