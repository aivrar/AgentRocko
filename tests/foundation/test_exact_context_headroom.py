"""An exact small exchange must not fail solely on optional reader overhead."""
from dataclasses import replace
import hashlib
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT, ContextRolloverCapacityError, create_projection
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelMessage, ModelProviderError
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_tool_contracts import _canonical_json
from .test_workspace_optional_schema_budget import setup

OPTIONS={'preferred_tool_ids':('application.workspaces.file','application.workspaces.replace_text','application.workspaces.files'),
    'fit_leading_tool_schema':3,'schema_lookup_choices':True}


def boundary(tmp_path, monkeypatch):
    # These tests exercise the version-35 boundary, so the run records version 35 as its policy too.
    monkeypatch.setattr('agent_rocko.mediated_model_tools.CURRENT_CONTEXT_VERSION', 35)
    runner,provider,request,_=setup(tmp_path,monkeypatch)
    runner.context_tokens=provider.context_tokens=8192
    runner.required_tool_ids=('application.workspaces.file','application.workspaces.replace_text')
    for padding in range(2000,20000,256):
        base=replace(request,max_output_tokens=1500,messages=(ModelMessage('system','x'*padding),request.messages[0]))
        messages=[*base.messages,ModelMessage('assistant','',tool_calls=(ModelToolCall('listing',
            'application_workspaces_files',{'experiment_id':'copy'}),)),ModelMessage('tool',
            json.dumps({'status':'succeeded','receipt':{'receipt_id':'a'*64},'result':{'files':[],'has_more':False}},
                separators=(',',':')),tool_call_id='listing')]
        try:
            tools,_,_=runner._turn_catalog(base,messages,set(),context_version=35,**OPTIONS)
            budget=runner._context_message_budget(base,messages,set(),context_version=35)
        except ModelProviderError:
            continue
        try:
            create_projection(runner.tool_executor.operation_graph.artifact_store,messages,len(base.messages),budget,version=35)
        except ContextRolloverCapacityError:
            return runner,provider,base,messages,tools
    pytest.fail('Expected the retained legacy optional-reader boundary')


def test_new_recorded_policy_retains_exact_fitting_exchange_and_legacy_remains_exact(tmp_path,monkeypatch):
    runner,provider,base,messages,tools=boundary(tmp_path,monkeypatch)
    digest=hashlib.sha256(_canonical_json(base.as_dict(),name='base')).hexdigest()
    runner._initialize_context_policy(base.request_id,digest)
    before=runner._events(base.request_id)
    assert before[0].payload['exact_context_first']==1
    projected,reader=runner._context_messages(base,messages,digest,2,set(),context_version=35,
        exact_catalog_options=OPTIONS)
    assert projected==messages and reader is False
    assert runner._events(base.request_id)==before and provider.requests==[]
    raw=encode_http_model_request(provider.route,replace(base,messages=tuple(projected),tools=tools))
    assert estimate_http_context_tokens(raw,1500)<=8192
    # An old saved policy does not acquire the new fitting choice on resume.
    old=replace(base,request_id='old-exact-boundary')
    old_hash=hashlib.sha256(_canonical_json(old.as_dict(),name='base')).hexdigest()
    append=runner._append
    def save_old(*args,**kwargs):
        if kwargs.get('event_type')==POLICY_EVENT:
            kwargs['payload'].pop('exact_context_first',None)
        return append(*args,**kwargs)
    monkeypatch.setattr(runner,'_append',save_old)
    runner._initialize_context_policy(old.request_id,old_hash)
    saved=runner._events(old.request_id)
    with pytest.raises(ModelProviderError,match='required instructions'):
        runner._context_messages(old,messages,old_hash,2,set(),context_version=35)
    assert runner._events(old.request_id)==saved
    runner._initialize_context_policy(old.request_id,old_hash)
    assert runner._events(old.request_id)==saved


def test_new_exact_fit_cannot_bypass_actual_context_limit(tmp_path,monkeypatch):
    runner,provider,base,messages,_=boundary(tmp_path,monkeypatch)
    base=replace(base,messages=(ModelMessage('system','x'*30000),base.messages[1]))
    messages=[*base.messages,*messages[2:]]
    digest=hashlib.sha256(_canonical_json(base.as_dict(),name='base')).hexdigest()
    runner._initialize_context_policy(base.request_id,digest)
    with pytest.raises(ModelProviderError,match='context'):
        runner._context_messages(base,messages,digest,2,set(),context_version=35,exact_catalog_options=OPTIONS)
    assert provider.requests==[]


def test_saved_exact_fit_flag_is_strict_not_truthy(tmp_path,monkeypatch):
    runner,provider,base,_,_=boundary(tmp_path,monkeypatch)
    append=runner._append
    def malformed(*args,**kwargs):
        if kwargs.get('event_type')==POLICY_EVENT:kwargs['payload']['exact_context_first']=True
        return append(*args,**kwargs)
    monkeypatch.setattr(runner,'_append',malformed)
    runner._initialize_context_policy(base.request_id,'a'*64)
    with pytest.raises(MediatedModelToolTurnIndeterminate,match='exact-context'):
        runner._context_policy_version(runner._events(base.request_id),'a'*64)
