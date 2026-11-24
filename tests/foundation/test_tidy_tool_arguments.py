"""Slips in a call's shape are fixed before anything is saved. Nothing unclear is guessed at."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.model_provider import _provider_tool_calls
from agent_rocko.model_tool_contracts import ModelToolDefinition, tidy_arguments
from agent_rocko.native_cli_provider import _normalized_native_tool_response

PROPERTIES = {'path': {'type': 'string'}, 'start_line': {'type': 'integer'}, 'ratio': {'type': 'number'},
              'whole': {'type': 'boolean'}, 'tags': {'type': 'array', 'items': {'type': 'string'}}}


def tool(properties=None):
    return ModelToolDefinition('read_file', 'Read part of a file', {'type': 'object', 'additionalProperties': False,
                                                                    'required': [], 'properties': properties or PROPERTIES})


@pytest.mark.parametrize('sent,kept', [
    ({'start_line': '140'}, {'start_line': 140}), ({'start_line': '-1'}, {'start_line': -1}),
    ({'ratio': '1.5'}, {'ratio': 1.5}), ({'ratio': '2'}, {'ratio': 2}), ({'whole': 'true'}, {'whole': True}),
    ({'whole': 'false'}, {'whole': False}), ({'arguments': '{}'}, {}), ({'arguments': {}}, {})])
def test_a_plain_slip_is_fixed(sent, kept):
    assert tidy_arguments(tool(), {'path': 'a.py', **sent}) == {'path': 'a.py', **kept}


@pytest.mark.parametrize('sent', [
    {'start_line': 'abc'}, {'start_line': '1.5'}, {'start_line': ' 1'}, {'start_line': '١٢'}, {'start_line': '9' * 16},
    {'ratio': 'NaN'}, {'ratio': '1e9'}, {'whole': 'yes'}, {'whole': 'True'}, {'path': '140'}, {'arguments': '{"path": "b"}'},
    {'other': '{}'}, {'tags': '[]'}, {'start_line': 1}])
def test_anything_unclear_is_left_for_validation(sent):
    arguments = {'path': 'a.py', **sent}
    assert tidy_arguments(tool(), arguments) == arguments


def test_a_tool_with_its_own_arguments_field_keeps_it():
    assert tidy_arguments(tool({'arguments': {'type': 'string'}}), {'arguments': '{}'}) == {'arguments': '{}'}


def test_a_call_that_is_not_an_object_still_fails_later():
    assert tidy_arguments(tool(), 'text') == 'text'


def test_a_cli_call_is_tidied_where_it_enters():
    content = {'type': 'tool_calls', 'calls': [{'call_id': 'c', 'name': 'read_file',
                                                'arguments': {'path': 'a.py', 'start_line': '140', 'arguments': '{}'}}]}
    parsed = SimpleNamespace(content=json.dumps(content), finish_reason='stop')
    _, _, calls = _normalized_native_tool_response(parsed, SimpleNamespace(tools=(tool(),), request_id='r', require_json_object=False))
    assert calls[0].as_dict()['arguments'] == {'path': 'a.py', 'start_line': 140}


def test_a_hosted_call_is_tidied_where_it_enters_and_keeps_its_signature(monkeypatch):
    monkeypatch.setattr('agent_rocko.model_provider._google_thought_signature', lambda _item: 'signature')
    item = {'id': 'c', 'type': 'function',
            'function': {'name': 'read_file', 'arguments': json.dumps({'path': 'a.py', 'start_line': '140'})}}
    call, = _provider_tool_calls([item], request=SimpleNamespace(tools=(tool(),)), allow_google_metadata=True)
    assert call.as_dict()['arguments'] == {'path': 'a.py', 'start_line': 140} and call.thought_signature == 'signature'
