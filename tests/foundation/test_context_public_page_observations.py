"""Archived public pages stay findable without claiming a fresh network read."""
import hashlib
import json

import pytest

from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.mediated_context_rollover import (
    CURRENT_CONTEXT_VERSION, create_projection, digest, encoded, media_type,
    read_artifact, validate_projection,
)
from agent_rocko.model_provider import ModelMessage
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_compact import _message


def source(*, name='web_read_page', status='succeeded', override=None):
    call=ModelToolCall('page-a',name,{'url':'https://docs.example.org/reference','start_char':800})
    text='Known source Ω. '*450
    body=dict(url='https://docs.example.org/reference',requested_url='https://docs.example.org/reference',
        text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest(),source_text_sha256='a'*64,
        start_char=800,next_start_char=800+len(text),extracted_chars=24000,truncated=True,
        html_truncated=False,untrusted_external_content=True,http_status=200)
    body.update(override or {})
    latest=ModelToolCall('later','fixture_operation',{'value':1})
    return [ModelMessage('system','Exact instructions '+'r'*2500),ModelMessage('user','Compare sources.'),
        ModelMessage('assistant','',(call,)),_message(call,wrapped(body),status=status),
        ModelMessage('assistant','',(latest,)),_message(latest,{'text':'latest full answer'})]


def wrapped(body):
    return dict(schema_version='1.0.0',tool_id='web.read_page',result=body,
        host_injected_backend=True,provider_defined_backend=False,ambient_discovery_used=False,generic_shell_used=False,
        backend=dict(backend_family='web',backend_id='backend.web.read-page',backend_version='1.0.0'))


def project(tmp_path, messages, *, budget=7000, version=None):
    version=version or CURRENT_CONTEXT_VERSION
    store=ImmutableHarnessArtifactStore(tmp_path)
    saved=create_projection(store,messages,2,budget,version=version)
    rows=validate_projection(store,saved,messages=messages,base_count=2,version=version)
    return store,saved,rows


def receipt(rows):
    return json.loads(rows[2].content)['archived_tool_exchange'][0]


def test_page_identity_survives_and_exact_recall_is_unchanged(tmp_path):
    messages=source();store,saved,rows=project(tmp_path,messages)
    old=receipt(project(tmp_path/'old',messages,version=29)[2])
    page=receipt(rows);original=json.loads(messages[3].content)
    assert 'observed_public_page' not in old
    assert page['observed_public_page']=={key:original['result']['result'][key] for key in
        ('url','start_char','next_start_char','extracted_chars','text_sha256','source_text_sha256','truncated','html_truncated')}
    assert page['result'] is None and page['receipt']==original['receipt']
    assert page['archived_result']['result']==1 and 'text' not in page['observed_public_page']
    assert rows[:2]==messages[:2] and rows[-2:]==messages[-2:]
    assert len(encoded([r.as_dict() for r in rows]))<=7000
    reference,bundle=validate_projection(store,saved,version=CURRENT_CONTEXT_VERSION)[1]
    assert json.loads(read_artifact(store,reference,version=CURRENT_CONTEXT_VERSION))==bundle
    assert json.loads(bundle['content'])['tool_result']==messages[3].as_dict()


def test_small_budget_and_protected_recall_have_priority(tmp_path):
    messages=source()
    recall=ModelToolCall('recall','context_read_tool_result',{'result':1,'offset':0,'limit':8192})
    messages[-2:]=[ModelMessage('assistant','',(recall,)),_message(recall,{'text':'saved exact text'*20})]
    old=project(tmp_path/'old',messages,version=29)[2]
    budget=len(encoded([r.as_dict() for r in old]))
    _,_,current=project(tmp_path/'new',messages,budget=budget)
    assert current==old and current[-2:]==messages[-2:]


@pytest.mark.parametrize('name,status,override',[
    ('fixture_operation','succeeded',{}),('web_read_page','failed',{}),
    ('web_read_page','succeeded',{'text_sha256':'f'*64}),
    ('web_read_page','succeeded',{'start_char':True}),
    ('web_read_page','succeeded',{'next_start_char':2}),
    ('web_read_page','succeeded',{'url':'x'*2049}),
    ('web_read_page','succeeded',{'truncated':False}),
])
def test_bad_failed_or_unrelated_result_is_never_promoted(tmp_path,name,status,override):
    _,_,rows=project(tmp_path,source(name=name,status=status,override=override))
    assert 'observed_public_page' not in receipt(rows)


def test_rehashed_forged_page_identity_is_refused(tmp_path):
    messages=source();store,saved,_=project(tmp_path,messages)
    rows=json.loads(read_artifact(store,saved['projection_artifact'],version=CURRENT_CONTEXT_VERSION))
    payload=json.loads(rows[2]['content'])
    payload['archived_tool_exchange'][0]['observed_public_page']['url']='https://other.example/'
    rows[2]['content']=encoded(payload).decode()
    tampered={**saved,'projection_artifact':store.put_bytes(encoded(rows),media_type=media_type(CURRENT_CONTEXT_VERSION)).as_dict(),
              'projection_sha256':digest(rows)}
    with pytest.raises(ValueError,match='exact allowed replacements'):
        validate_projection(store,tampered,messages=messages,version=CURRENT_CONTEXT_VERSION)


def test_source_change_remains_two_distinct_saved_pages(tmp_path):
    messages=source();original=messages[2:4]
    call=ModelToolCall('page-b','web_read_page',{'url':'https://docs.example.org/reference','start_char':800})
    body={**json.loads(original[1].content)['result']['result'],'source_text_sha256':'b'*64}
    messages[4:4]=[ModelMessage('assistant','',(call,)),_message(call,wrapped(body))]
    _,_,rows=project(tmp_path,messages,budget=8500)
    facts=[p['observed_public_page'] for row in rows if row.role=='assistant' and not row.tool_calls
        for p in json.loads(row.content).get('archived_tool_exchange',[])]
    assert [f['source_text_sha256'] for f in facts]==['a'*64,'b'*64]


def test_reader_contract_labels_saved_not_fresh():
    from agent_rocko.mediated_context_tools import context_read_definitions
    defs=context_read_definitions();current=defs[30]  # This assertion pins the v30 extension of v29.
    assert 'observed_public_page' in current.description and 'fresh' in current.description
    assert current.argument_schema==defs[29].argument_schema


@pytest.mark.parametrize('defect',['unwrapped','wrong_tool','provider_result'])
def test_only_host_page_backend_results_are_observed(tmp_path,defect):
    from dataclasses import replace
    messages=source();payload=json.loads(messages[3].content)
    if defect=='unwrapped':payload['result']=payload['result']['result']
    elif defect=='wrong_tool':payload['result']['tool_id']='web.search'
    else:payload['result']['host_injected_backend']=False
    messages[3]=replace(messages[3],content=encoded(payload).decode())
    assert 'observed_public_page' not in receipt(project(tmp_path,messages)[2])
