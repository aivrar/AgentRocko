"""Large coding fields stay host-bounded without invalid local generation grammar."""
import json

import pytest

from agent_rocko.mediated_self_build import (
    mediated_self_build_definition, mediated_self_build_plan_definition,
)
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.model_request_context import encode_http_model_request
from agent_rocko.model_tool_contracts import ModelToolDefinition


def _wire(definition, provider, privacy='local_only'):
    tool=ModelToolDefinition('candidate', 'Prepare bounded code', definition.as_dict()['argument_schema'])
    before=tool.as_dict()
    request=ModelRequest('grammar-fixture',(ModelMessage('user','Inspect this contract.'),),
        max_output_tokens=32,tools=(tool,))
    route=ModelRoute(provider,'http://127.0.0.1:18501','fixture',privacy=privacy)
    wire=json.loads(encode_http_model_request(route,request))['tools'][0]['function']['parameters']
    assert tool.as_dict()==before, 'Wire compatibility must never mutate the authoritative contract'
    return wire


@pytest.mark.parametrize('provider',['agent-rocko-local','lmstudio'])
def test_nested_real_coding_schema_omits_only_large_generation_lengths(provider):
    definition=mediated_self_build_plan_definition()
    wire=_wire(definition,provider)
    change=wire['properties']['changes']['items']['properties']
    assert 'maxLength' not in change['after_content']
    assert '32768' in change['after_content']['description']
    assert change['path']['minLength']==1 and 'maxLength' not in change['path']
    assert change['expected_before_sha256']['minLength']==64
    assert change['expected_before_sha256']['maxLength']==64
    edits=change['edits']['items']
    assert set(edits['required'])=={'old','new'} and edits['additionalProperties'] is False
    assert change['edits']['maxItems']==8
    assert edits['properties']['old']['minLength']==1
    assert 'maxLength' not in edits['properties']['old']
    assert 'maxLength' not in edits['properties']['new']


def test_host_still_rejects_oversized_code_after_wire_projection():
    definition=mediated_self_build_definition()
    _wire(definition,'agent-rocko-local')
    args=dict(path='code.py',action='add',expected_base_tree_sha256='a'*64,after_content='x'*32768)
    definition.validate_arguments(args)
    with pytest.raises(ValueError):definition.validate_arguments(dict(args,after_content='x'*32769))


@pytest.mark.parametrize('provider,privacy',[
    ('openrouter','remote_allowed'),('fixture.http','local_only'),('agent-rocko-local','remote_allowed'),
])
def test_other_provider_wire_contracts_are_unchanged(provider,privacy):
    definition=mediated_self_build_plan_definition()
    assert _wire(definition,provider,privacy)==definition.as_dict()['argument_schema']
