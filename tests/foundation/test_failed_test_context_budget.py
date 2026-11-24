"""A failed check remains actionable after reading the files needed to repair it."""
import hashlib
import json

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_tool_execution import MediatedToolDefinition, MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_fresh_result_reply_budget import assert_bounded
from .test_mediated_tool_execution import _turn_runner
from .test_workspace_read_window_budget import setup as read_setup


def visible(request):
    from agent_rocko.mediated_context_rollover import workspace_file_observation
    result = {}
    for message in request.messages:
        try: value = json.loads(message.content)
        except ValueError: continue
        bodies = [value.get('result')] if message.role == 'tool' else []
        bodies.extend(r.get('exact_tool_result') for r in value.get('archived_tool_exchange', []))
        for body in bodies:
            observed = workspace_file_observation(body)
            if observed: result[observed[1]['path']] = body['result']['content']
    return result


def setup(tmp_path, *, legacy=False, huge=False, passed=False, old_read=True):
    env, old, provider, _, request, effects, texts = read_setup(tmp_path, oversized=True)
    registry = MediatedToolRegistry()
    entry = old.resolve('application.workspaces.file', '1.0.0')
    registry.register(entry.definition, entry.handler)
    log = 'FAIL: expected 4, got 3; inspect the exact boundary below.\n' * (900 if huge else 50)
    receipts = []
    def result(_context, args):
        run = args['run_id']; receipts.append(run)
        output = 'OK\n' if run == 'pass' else log
        return {'ok': True, 'status': 200, 'capability_id': 'workspaces.read', 'result': {
            'experiment_id': 'owned-copy', 'run_id': run, 'outcome': 'completed',
            'state': 'completed' if run == 'pass' else 'failed',
            'returncode': 0 if run == 'pass' else 1, 'record_sha256': 'a' * 64,
            'source_sha256': 'b' * 64, 'log_sha256': hashlib.sha256(output.encode()).hexdigest(),
            'log_bytes': len(output.encode()), 'log_tail': output,
            'command': {'runner': 'python', 'arguments': ['-m','unittest'], 'working_directory': '.'}}}
    registry.register(MediatedToolDefinition(tool_id='application.workspaces.test_result',version='1.0.0',
        description='Read an exact saved test result.',category='workspace',effect='read_only',
        required_authorities=('tool.invoke',),required_skill_ids=(),approval_required=False,
        max_result_bytes=65536,argument_schema={'type':'object','properties':{'run_id':{'type':'string'}},
            'required':['run_id'],'additionalProperties':False}),result)
    registry.seal()
    calls = ([ModelToolCall('old-read','application_workspaces_file',{'path':'src/0.py'})] if old_read else [])
    calls.append(ModelToolCall('failed-check','application_workspaces_test_result',{'run_id':'fail'}))
    if passed:
        calls.append(ModelToolCall('passing-check','application_workspaces_test_result',{'run_id':'pass'}))
    calls.extend(ModelToolCall('read-'+str(i),'application_workspaces_file',{'path':f'src/{i}.py'}) for i in (1,2))
    provider.responses=[('',(c,)) for c in calls]+[('Diagnosed from the exact saved check and current files.',())]
    runner,_=_turn_runner(env,provider,registry)
    runner.required_tool_ids=('application.workspaces.file','application.workspaces.test_result')
    if legacy:
        append=runner._append
        def old_policy(*args,**kwargs):
            if kwargs.get('event_type')==POLICY_EVENT: kwargs['payload']['fresh_result_reply_budget']=5
            return append(*args,**kwargs)
        runner._append=old_policy
    return env,registry,provider,runner,request,effects,texts,log,receipts


@pytest.mark.parametrize('old_read', [True, False])
def test_full_failed_check_and_repair_sources_fit_without_new_execution(tmp_path,old_read):
    _,_,provider,runner,request,effects,texts,log,receipts=setup(tmp_path,old_read=old_read)
    runner.run(request)
    sent=provider.requests[-1]
    assert any(log in m.content.replace('\\n','\n') for m in sent.messages)
    full=[json.loads(m.content)['result']['result'] for m in sent.messages
          if m.role=='tool' and m.tool_call_id=='failed-check']
    assert len(full)==1 and full[0]['log_tail']==log
    assert full[0]['command']=={'runner':'python','arguments':['-m','unittest'],'working_directory':'.'}
    assert full[0]['source_sha256']=='b'*64 and full[0]['record_sha256']=='a'*64
    assert visible(sent)=={p:texts[p] for p in ('src/1.py','src/2.py')}
    assert effects==(['src/0.py'] if old_read else [])+['src/1.py','src/2.py'] and receipts==['fail']
    assert sent.max_output_tokens>=2048
    assert_bounded(provider,request.max_output_tokens)


def test_saved_policy_five_preserves_its_previous_allocation(tmp_path):
    _,_,provider,runner,request,_,_,log,_=setup(tmp_path,legacy=True)
    runner.run(request)
    assert not any(log in m.content.replace('\\n','\n') for m in provider.requests[-1].messages)
    assert_bounded(provider,request.max_output_tokens)


@pytest.mark.parametrize('variant',['huge','passed'])
def test_oversized_or_superseded_failure_does_not_displace_fitting_sources(tmp_path,variant):
    _,_,provider,runner,request,_,texts,log,_=setup(tmp_path,**{variant:True})
    runner.run(request)
    sent=provider.requests[-1]
    assert not any(log in m.content.replace('\\n','\n') for m in sent.messages)
    assert visible(sent)=={p:texts[p] for p in ('src/1.py','src/2.py')}
    assert_bounded(provider,request.max_output_tokens)


def test_resume_uses_exact_saved_failure_window_without_repeating_any_call(tmp_path):
    env,registry,provider,runner,request,effects,_,log,receipts=setup(tmp_path)
    observe=runner._observed_turn
    class Crash(BaseException): pass
    def crash(*args,**kwargs):
        result=observe(*args,**kwargs)
        if kwargs['turn']==5: raise Crash()
        return result
    runner._observed_turn=crash
    with pytest.raises(Crash): runner.run(request)
    sent=provider.requests[-1]
    assert any(log in m.content.replace('\\n','\n') for m in sent.messages)
    resumed,_=_turn_runner(env,provider,registry)
    resumed.required_tool_ids=runner.required_tool_ids
    assert resumed.run(request).final_result.content=='Diagnosed from the exact saved check and current files.'
    assert provider.requests[-1]==sent and len(provider.requests)==5
    assert len(effects)==3 and receipts==['fail']
