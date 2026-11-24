"""CLI response-local labels must not collide across mediated exchanges."""
import hashlib
import json
import sys
from dataclasses import replace

import pytest

from agent_rocko import native_cli_provider as native
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_tool_contracts import ModelToolDefinition
from .test_native_cli_provider import _captured


@pytest.mark.parametrize('adapter_type', [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
def test_corrected_call_reuses_local_label_across_requests_without_losing_identity(tmp_path, monkeypatch, adapter_type):
    current = {'query': 'curation|Media Library'}
    observed_raw = []
    def run(*args, **kwargs):
        content = json.dumps({'type': 'tool_calls', 'calls': [
            {'call_id': 'donor_vme', 'name': 'repository_search', 'arguments': dict(current)}]})
        if adapter_type is native.GrokCliModelAdapter:
            content = json.dumps({**json.loads(content), 'content': ''})
        observed_raw.append(content)
        if adapter_type is native.CodexCliModelAdapter:
            stdout = json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': content}}) + '\n{"type":"turn.completed"}\n'
        else:
            stdout = json.dumps({'content': content, 'stopReason': 'stop'})
        return _captured(stdout.encode())
    monkeypatch.setattr(native, '_run_bounded_process', run)
    tool = ModelToolDefinition('repository_search', 'Search source.', {
        'type': 'object', 'properties': {'query': {'type': 'string'}},
        'required': ['query'], 'additionalProperties': False})
    request = ModelRequest('first-exchange', (ModelMessage('user', 'Read the donor source.'),), tools=(tool,))
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    first = adapter.execute(request)
    current['query'] = 'Media Library'
    next_request = replace(request, request_id='second-exchange')
    second = adapter.execute(next_request)
    replay = adapter.execute(next_request)
    assert first.tool_calls[0].call_id != second.tool_calls[0].call_id
    assert second.tool_calls == replay.tool_calls
    assert first.tool_calls[0].arguments == {'query': 'curation|Media Library'}
    assert second.tool_calls[0].arguments == {'query': 'Media Library'}
    assert first.tool_calls[0].name == second.tool_calls[0].name == 'repository_search'
    assert first.response_sha256 == hashlib.sha256(observed_raw[0].encode()).hexdigest()
    assert second.response_sha256 == hashlib.sha256(observed_raw[1].encode()).hexdigest()


@pytest.mark.parametrize('arguments,call_id,detail', [
    ('{"content":"private-source', 'write', 'arguments contain invalid JSON'),
    ('{"private-key":1,"private-key":2}', 'write', 'arguments contain ambiguous JSON'),
    ('[]', 'write', 'arguments must be a JSON object'),
    ('{"x":NaN}', 'write', 'arguments must be finite JSON'),
    ('{}', 'private invalid ID', 'call ID is invalid'),
    (json.dumps({'content':'x'*65536}), 'write', 'arguments exceed their byte limit'),
])
def test_rejected_cli_call_reports_safe_cause_without_arguments(arguments, call_id, detail):
    tool = ModelToolDefinition('write_file', 'Write an authorized file.', {
        'type':'object','properties':{'content':{'type':'string'}},
        'required':['content'],'additionalProperties':False})
    request = ModelRequest('invalid-call', (ModelMessage('user','Create the file.'),), tools=(tool,))
    parsed = native._ParsedCliResult(json.dumps({'type':'tool_calls','calls':[
        {'call_id':call_id,'name':'write_file','arguments':arguments}]}),
        'configured-default','stop',None,1)
    with pytest.raises(ModelProviderError) as caught:
        native._normalized_native_tool_response(parsed,request,encoded_tool_arguments=True)
    assert caught.value.code == 'invalid_tool_protocol'
    assert str(caught.value) == 'native CLI tool call is invalid: '+detail
    assert 'private' not in str(caught.value)


def test_large_encoded_source_preserves_both_json_layers():
    tool = ModelToolDefinition('write_file','Write an authorized file.',{
        'type':'object','properties':{'content':{'type':'string'}},
        'required':['content'],'additionalProperties':False})
    request = ModelRequest('valid-source',(ModelMessage('user','Create the file.'),),tools=(tool,))
    source = ('<button title="Pause">Pause</button>\nconst pattern = /\\d+/;\n'*300)
    args = {'content':source}
    parsed = native._ParsedCliResult(json.dumps({'type':'tool_calls','calls':[
        {'call_id':'write','name':'write_file','arguments':json.dumps(args)}]}),
        'configured-default','stop',None,1)
    _, finish, calls = native._normalized_native_tool_response(parsed,request,encoded_tool_arguments=True)
    assert finish == 'tool_calls' and len(calls)==1
    assert calls[0].arguments['content'] == source


def test_duplicate_labels_in_one_response_still_fail_before_dispatch():
    tool = ModelToolDefinition('repository_search', 'Search source.', {
        'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False})
    request = ModelRequest('same-exchange', (ModelMessage('user', 'Read source.'),), tools=(tool,))
    call = {'call_id': 'duplicate', 'name': 'repository_search', 'arguments': {}}
    parsed = native._ParsedCliResult(json.dumps({'type': 'tool_calls', 'calls': [call, call]}),
        'configured-default', 'stop', None, 1)
    with pytest.raises(ModelProviderError, match='identifiers must be unique') as caught:
        native._normalized_native_tool_response(parsed, request)
    assert caught.value.code == 'invalid_tool_protocol'


@pytest.mark.parametrize('adapter_type', [native.CodexCliModelAdapter, native.GrokCliModelAdapter])
def test_scoped_calls_preserve_nested_workflow_arguments(tmp_path, monkeypatch, adapter_type):
    arguments = {
        'workflow_id': 'nested-plan',
        'policy': {'max_workers': 2, 'task_list_requested': True},
        'assignments': [{'capsule_id': 'author', 'requires': [],
                         'output_schema': {'type': 'object', 'properties': {
                             'candidate_id': {'type': 'string'}}}}],
        'optional': None,
    }
    response = json.dumps({'type': 'tool_calls', 'calls': [{
        'call_id': 'create', 'name': 'create_workflow', 'arguments': arguments}]})
    if adapter_type is native.GrokCliModelAdapter:
        response = json.dumps({**json.loads(response), 'content': ''})
    if adapter_type is native.CodexCliModelAdapter:
        stdout = json.dumps({'type': 'item.completed', 'item': {
            'type': 'agent_message', 'text': response}}) + '\n{"type":"turn.completed"}\n'
    else:
        stdout = json.dumps({'content': response, 'stopReason': 'stop'})
    monkeypatch.setattr(native, '_run_bounded_process', lambda *a, **kw: _captured(stdout.encode()))
    tool = ModelToolDefinition('create_workflow', 'Create a workflow.', {
        'type': 'object', 'properties': {
            'workflow_id': {'type': 'string'}, 'policy': {'type': 'object'},
            'assignments': {'type': 'array'}, 'optional': {'type': 'null'}},
        'required': ['workflow_id', 'policy', 'assignments'], 'additionalProperties': False})
    request = ModelRequest('nested-exchange', (ModelMessage('user', 'Create the requested plan.'),), tools=(tool,))
    adapter = adapter_type(executable=sys.executable, workspace_root=tmp_path, scratch_root=tmp_path)
    result = adapter.execute(request)
    call = result.tool_calls[0]
    assert call.as_dict()['arguments'] == arguments
    assert json.loads(call.as_provider_dict()['function']['arguments']) == arguments
    with pytest.raises(TypeError):
        call.arguments['policy']['max_workers'] = 99
    snapshot = call.as_dict()
    snapshot['arguments']['assignments'][0]['output_schema']['properties']['candidate_id']['type'] = 'integer'
    assert call.as_dict()['arguments'] == arguments
    assert result.response_sha256 == hashlib.sha256(response.encode()).hexdigest()
