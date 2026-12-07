"""SDK tool blocks are unexecuted proposals only for the exact AR wire catalog."""
import asyncio
import json
from types import SimpleNamespace
import pytest
from agent_rocko.claude_sdk_worker import run
from .test_claude_sdk_provider import Assistant,Result,System,Tool,Stream,messages,worker

NAME='application_workspaces_file'
def schema():
    return json.dumps({'type':'object','anyOf':[{'properties':{'type':{'const':'tool_calls'},
      'calls':{'type':'array','minItems':1,'maxItems':32,'items':{'type':'object','properties':{
        'name':{'type':'string','enum':[NAME]},'call_id':{'type':'string'},'arguments':{'type':'object'}}}}}}]})

def event(value):
    return Stream(parent_tool_use_id=None,event=value)

def rows(block=None):
    result=messages()[:2]
    result[0].data['tools']=['StructuredOutput']
    result[1].content=[block or Tool(name=NAME,id='toolu_exact',input={'payload':{'path':'README.md'}})]
    result[1].stop_reason=None
    tool=result[1].content[0]
    return [result[0],event({'type':'message_start','message':{'id':result[1].message_id}}),
      event({'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':getattr(tool,'id','bad'),'name':tool.name}}),
      result[1],event({'type':'message_delta','delta':{'stop_reason':'tool_use'}})]

def test_exact_host_proposal_closes_sdk_before_any_native_execution():
    seen=[]
    async def query(**_kwargs):
        try:
            for message in rows():yield message
            seen.append('would_execute_or_continue')
        finally:seen.append('closed')
    sdk=SimpleNamespace(ClaudeAgentOptions=SimpleNamespace,query=query,AssistantMessage=Assistant,
        SystemMessage=System,ResultMessage=Result,ToolUseBlock=Tool,StreamEvent=Stream)
    value=asyncio.run(run('AR envelope',model='sonnet',effort='medium',max_output_tokens=1024,
        timeout_seconds=30,response_schema=schema(),sdk=sdk))
    assert json.loads(value['content'])=={'type':'tool_calls','calls':[{
      'name':NAME,'call_id':'toolu_exact','arguments':{'payload':{'path':'README.md'}}}]}
    assert value['usage'] is None and value['model']=='claude-sonnet-qualified'
    assert value['sdk_terminal_received'] is False and value['sdk_stop_reason']=='tool_use'
    assert seen==['closed']

@pytest.mark.parametrize('block',[
    Tool(name='Bash',id='toolu_bad',input={'command':'write something'}),
    Tool(name=NAME,id='',input={}),Tool(name=NAME,id='toolu_bad',input='wrong'),
    Tool(name=NAME,id='toolu_bad',input={'x':float('nan')}),
    Tool(name=NAME,id='toolu_bad',input={1:'keys must not be coerced'}),
])
def test_unknown_or_malformed_proposal_never_crosses_host_boundary(block):
    with pytest.raises(ValueError):worker(rows(block),response_schema=schema())

def test_mixed_formatter_and_host_call_is_not_accepted():
    result=rows();result[3].content.append(Tool(name='StructuredOutput',id='other',input={}))
    with pytest.raises(ValueError):worker(result,response_schema=schema())

def test_truncated_proposal_remains_a_failure():
    result=rows();result[-1].event['delta']['stop_reason']='max_tokens'
    with pytest.raises(ValueError):worker(result,response_schema=schema())


def test_parallel_blocks_of_one_response_are_preserved():
    result=rows();first=result[3]
    second=Assistant(**{**vars(first),'content':[Tool(name=NAME,id='toolu_second',input={'x':2})]})
    result.insert(3,event({'type':'content_block_start','index':1,'content_block':{'type':'tool_use','id':'toolu_second','name':NAME}}))
    result.insert(-1,second)
    value,_=worker(result,response_schema=schema())
    assert [c['call_id'] for c in json.loads(value['content'])['calls']]==['toolu_exact','toolu_second']


def test_second_response_before_completed_proposal_is_rejected():
    result=rows();result.insert(-1,event({'type':'message_start','message':{'id':'msg_other'}}))
    with pytest.raises(ValueError):worker(result,response_schema=schema())


class User:
    pass


def with_refusal(rows_with_refusal):
    async def query(**_kwargs):
        for message in rows_with_refusal:
            yield message
    return SimpleNamespace(ClaudeAgentOptions=SimpleNamespace, query=query, AssistantMessage=Assistant, UserMessage=User,
        SystemMessage=System, ResultMessage=Result, ToolUseBlock=Tool, StreamEvent=Stream)


def run_with_refusal(rows_with_refusal):
    return asyncio.run(run('AR envelope', model='sonnet', effort='medium', max_output_tokens=1024, timeout_seconds=30,
        response_schema=schema(), sdk=with_refusal(rows_with_refusal)))


def test_the_clis_refusal_before_the_stop_keeps_the_proposal():
    result = rows()
    result.insert(-1, User())  # CLI 2.1.316 order: assistant block, user refusal, message_delta.
    value = run_with_refusal(result)
    assert json.loads(value['content'])['calls'][0]['name'] == NAME
    assert value['sdk_stop_reason'] == 'tool_use' and value['sdk_terminal_received'] is False


def test_a_refusal_does_not_drop_a_parallel_block_still_arriving():
    result = rows()
    first = result[3]
    second = Assistant(**{**vars(first), 'content': [Tool(name=NAME, id='toolu_second', input={'x': 2})]})
    result[-1:-1] = [User(),
        event({'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'tool_use', 'id': 'toolu_second', 'name': NAME}}),
        second]
    value = run_with_refusal(result)
    assert [c['call_id'] for c in json.loads(value['content'])['calls']] == ['toolu_exact', 'toolu_second']


def test_a_second_response_after_the_refusal_still_ends_the_attempt():
    result = rows()
    result[-1:-1] = [User(), event({'type': 'message_start', 'message': {'id': 'msg_other'}})]
    with pytest.raises(ValueError, match='continued before its host proposal') as caught:
        run_with_refusal(result)
    assert caught.value.state['host_tool_blocks'] == 1


def test_a_refusal_with_no_stop_cannot_drop_unseen_parallel_calls():
    result = rows()[:-1]
    result.append(User())
    with pytest.raises(ValueError):
        run_with_refusal(result)


def test_final_answer_only_has_no_host_proposal_allowance():
    with pytest.raises(ValueError):worker(rows(),response_schema='{"type":"object"}')


def test_missing_response_stop_cannot_drop_unseen_parallel_calls():
    with pytest.raises(ValueError):worker(rows()[:-1],response_schema=schema())


def test_parent_preserves_unknown_terminal_and_usage_in_correlated_log(tmp_path, monkeypatch):
    import sys
    import agent_rocko.native_cli_provider as provider
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.operation_debug_log import OperationDebugLog
    from .test_native_cli_provider import _captured, _request
    value,_=worker(rows(),response_schema=schema())
    monkeypatch.setattr(provider,'_run_bounded_process',lambda *a,**kw:_captured(json.dumps(value).encode()))
    observed=[]
    log=OperationDebugLog(tmp_path/'logs')
    monkeypatch.setattr(log,'emit',lambda **kw:observed.append(kw))
    adapter=ClaudeSdkModelAdapter(executable=sys.executable,workspace_root=tmp_path,
                                  scratch_root=tmp_path,operation_log=log)
    # Parsing/observation preserves facts independently of host dispatch validation.
    parsed=adapter._parse(_captured(json.dumps(value).encode()))
    assert parsed.usage is None
    assert parsed.provider_observation=={'sdk_terminal_received':False,
        'sdk_stop_reason':'tool_use','discarded_text_bytes':0}
    # A normal terminal result produces the same log path with measured terminal facts.
    value=worker(messages())[0]
    result=adapter.execute(_request(stream=False))
    event=next(row for row in observed if row['event_type']=='native_cli.response_observation')
    assert event['correlation']['request_id']==result.request_id
    assert event['details']['provider_observation']['sdk_terminal_received'] is True


def test_worker_proposal_matches_formatter_through_actual_parent_parser(tmp_path, monkeypatch):
    import sys
    from dataclasses import replace
    import agent_rocko.native_cli_provider as provider
    from agent_rocko.claude_sdk_provider import ClaudeSdkModelAdapter
    from agent_rocko.model_tool_contracts import ModelToolDefinition
    from .test_native_cli_provider import _captured,_request
    value,_=worker(rows(),response_schema=schema())
    monkeypatch.setattr(provider,'_run_bounded_process',lambda *a,**kw:_captured(json.dumps(value).encode()))
    adapter=ClaudeSdkModelAdapter(executable=sys.executable,workspace_root=tmp_path,scratch_root=tmp_path)
    request=replace(_request(stream=False),tools=(ModelToolDefinition(NAME,'Read owned file',
      {'type':'object','additionalProperties':False,
       'properties':{'payload':{'type':'object'}},'required':['payload']}),))
    proposed=adapter.execute(request)
    assert len(proposed.tool_calls)==1
    import hashlib
    scoped='cli-call-'+hashlib.sha256(json.dumps([request.request_id,'toolu_exact'],
      separators=(',',':')).encode()).hexdigest()
    assert proposed.tool_calls[0].call_id==scoped
    assert proposed.tool_calls[0].name==NAME
    assert dict(proposed.tool_calls[0].arguments)=={'payload':{'path':'README.md'}}
    formatted=messages()
    formatted[-1].structured_output={'response':json.loads(value['content'])}
    value=worker(formatted,response_schema=schema())[0]
    assert adapter.execute(request).tool_calls==proposed.tool_calls


def test_split_formatter_and_host_blocks_fail_before_cli_continuation():
    result=rows();first=result[3]
    formatter=Assistant(**{**vars(first),'content':[Tool(name='StructuredOutput',id='format',input={})]})
    result.insert(3,event({'type':'content_block_start','index':1,'content_block':{
      'type':'tool_use','id':'format','name':'StructuredOutput'}}))
    result.insert(-1,formatter)
    with pytest.raises(ValueError,match='ambiguous host tool proposal') as caught:
        worker(result,response_schema=schema())
    assert caught.value.state=={'host_tool_blocks':1,'formatter_blocks':1,
        'text_bytes':0,'response_ids_seen':1}
