"""Programmatic JSON detachment must never merge keys or accept invalid ones."""
from types import MappingProxyType

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall, ModelToolDefinition


@pytest.mark.parametrize('nested', [
    {1: 'first', '1': 'second'},
    {'1': 'first', 1: 'second'},
    {(1, 2): 'tuple'},
    {object(): 'object'},
    {1: 'number'},
    {None: 'null'},
])
@pytest.mark.parametrize('kind', ['arguments', 'schema'])
def test_non_string_keys_refuse_instead_of_silently_coercing(kind, nested):
    with pytest.raises(ValueError, match='string keys'):
        if kind == 'arguments':
            ModelToolCall('call-1', 'lookup', {'items': (MappingProxyType(nested),)})
        else:
            ModelToolDefinition('lookup', 'A lookup.', {
                'type': 'object', 'additionalProperties': False, 'required': [],
                'properties': {'item': {'type': 'object', 'properties': MappingProxyType(nested)}},
            })


def test_valid_immutable_json_remains_exact_and_detached():
    source={'1': ['value', {'null': None}]}
    call=ModelToolCall('call-1', 'lookup', MappingProxyType({'items': (MappingProxyType(source),)}))
    source['1'][1]['null']='changed'
    assert call.as_dict()['arguments']=={'items':[{'1':['value',{'null':None}]}]}
    exported=call.as_dict()
    exported['arguments']['items'][0]['1'].append('changed')
    assert call.as_dict()['arguments']=={'items':[{'1':['value',{'null':None}]}]}
