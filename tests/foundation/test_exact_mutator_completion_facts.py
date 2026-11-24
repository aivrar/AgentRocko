"""Only context17 retains new mutators' exact, non-authorizing completion facts."""
import json

import pytest

from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_context_completion_observations import _project, _receipts
from .test_mediated_context_compact import _message


@pytest.mark.parametrize('name',['create_file','replace_text','append_text'])
def test_new_mutator_hash_survives_rollover_only_on_new_context(tmp_path,name):
    call=ModelToolCall('edit','application_workspaces_'+name,{})
    newest=ModelToolCall('read','application_workspaces_file',{})
    facts=dict(experiment_id='copy',path='code.py',sha256='c'*64,source_modified=False)
    messages=[ModelMessage('system','Exact user constraints '+ 'x'*4000),ModelMessage('user','Edit only this copy.'),
        ModelMessage('assistant','',(call,)),
        _message(call,dict(ok=True,status=200,capability_id='workspaces.manage',result={**facts,'large':'x'*45000})),
        ModelMessage('assistant','',(newest,)),_message(newest,{'content':'newest exact source'})]
    _,_,new=_project(tmp_path,messages,8500,version=17)
    receipt=_receipts(new)[0]
    assert receipt['observed_completion']==facts
    assert 'approved' not in json.dumps(receipt['observed_completion'])
    _,_,old=_project(tmp_path,messages,8500,version=16)
    assert all('observed_completion' not in r for r in _receipts(old))
    assert new[-2:]==messages[-2:]
